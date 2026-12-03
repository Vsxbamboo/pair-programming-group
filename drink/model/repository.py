"""数据访问接口。负责人：D（数据结构）。

其他模块不直接写 SQL，只通过 Repository 读写数据。
Repository 只负责“存取”，不做业务判断（例如补货是否超过容量由库存模块判断）。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path

from .entities import (Consumption, Material, MenuItem, Order, OrderLine, PaymentInfo,
                       Recipe, RestockRecord, StockLevel)
from .enums import ItemKind, OrderStatus, PaymentStatus, Size, Sugar, Temperature
from .errors import DrinkError, ErrorCode
from .serialize import to_jsonable


# ---------- 模块级辅助：JSON 序列化 与 “数据库行 → 实体” 还原 ----------

def _encode(value) -> str:
    """实体 → JSON 字符串（枚举取 value，dataclass 转 dict），用于落库。"""
    return json.dumps(to_jsonable(value), ensure_ascii=False)


def _material_from_row(row) -> Material:
    return Material(row["id"], row["name"], row["unit"], row["capacity"], row["warn_threshold"])


def _menu_item_from_row(row) -> MenuItem:
    return MenuItem(row["id"], row["name"], ItemKind(row["kind"]), row["price_fen"],
                    row["description"], row["color"], json.loads(row["consumption"]),
                    bool(row["hot_allowed"]), bool(row["iced_allowed"]))


def _order_from_row(row) -> Order:
    """把 orders 表里的一行还原成 Order：嵌套字段（recipe/lines/payment）从 JSON 还原。"""
    recipe_data = json.loads(row["recipe"])
    recipe = Recipe(recipe_data["base_id"], tuple(recipe_data["addon_ids"]),
                    Size(recipe_data["size"]), Temperature(recipe_data["temperature"]),
                    Sugar(recipe_data["sugar"]))
    lines = tuple(OrderLine(x["label"], x["price_fen"]) for x in json.loads(row["lines"]))
    payment_data = json.loads(row["payment"]) if row["payment"] else None
    payment = (PaymentInfo(payment_data["method"], payment_data["qr_content"],
                           PaymentStatus(payment_data["status"]))
               if payment_data else None)
    return Order(row["order_id"], row["machine_id"], recipe, lines, row["total_fen"],
                 OrderStatus(row["status"]), row["created_at"], row["updated_at"],
                 row["expires_at"], payment, row["failure_reason"])


class Repository(ABC):

    # ----- 初始化 -----
    @abstractmethod
    def initialize(self, materials: Iterable[Material], menu_items: Iterable[MenuItem],
                   initial_stock: dict[str, int]) -> None:
        """建表；若还没有任何原料数据，则写入给定的初始数据。可重复调用（幂等）。"""

    # ----- 原料与菜单 -----
    @abstractmethod
    def list_materials(self) -> list[Material]:
        """按初始化时的顺序返回。"""

    @abstractmethod
    def list_menu_items(self) -> list[MenuItem]:
        """按初始化时的顺序返回。"""

    @abstractmethod
    def get_menu_item(self, item_id: str) -> MenuItem | None: ...

    # ----- 库存 -----
    @abstractmethod
    def list_stock(self) -> list[StockLevel]:
        """按原料初始化顺序返回。"""

    @abstractmethod
    def get_stock(self, material_id: str) -> StockLevel:
        """原料不存在 → DrinkError(NOT_FOUND)。"""

    @abstractmethod
    def apply_stock_changes(self, deltas: Consumption) -> None:
        """原子地修改库存，delta 为正表示增加、为负表示扣减。

        - 任一原料不存在 → NOT_FOUND，且不修改任何库存；
        - 任一原料结果 < 0 → OUT_OF_STOCK（details["missing"] 为这些原料 ID，按 ID 排序），
          且不修改任何库存。
        """

    # ----- 订单 -----
    @abstractmethod
    def save_order(self, order: Order) -> None:
        """按 order_id 插入或覆盖。"""

    @abstractmethod
    def get_order(self, order_id: str) -> Order | None: ...

    @abstractmethod
    def list_orders(self, *, machine_id: str | None = None,
                    statuses: Iterable[OrderStatus] | None = None,
                    since_ms: int | None = None, until_ms: int | None = None,
                    limit: int | None = None) -> list[Order]:
        """按 created_at 降序（最新在前）。since_ms 含、until_ms 不含。None 表示不过滤。"""

    # ----- 补货记录 -----
    @abstractmethod
    def add_restock(self, material_id: str, quantity: int, operator: str,
                    created_at: int) -> RestockRecord:
        """只记录，不修改库存。record_id 从 1 开始自增。"""

    @abstractmethod
    def list_restocks(self, limit: int = 50) -> list[RestockRecord]:
        """按 created_at 降序；时间相同按 record_id 降序。"""


class SqliteRepository(Repository):
    """正式实现：SQLite。负责人：D。建表语句见 schema.sql。

    实现要点：
    - 整个进程共用一个连接，check_same_thread=False 以支持 Flask 多线程；
    - 所有读写都由一把 RLock 串行化，写操作再包一层事务，保证“先检查、再更新”
      之间不会被其他线程插队；
    - 嵌套字段（consumption/recipe/lines/payment）以 JSON 字符串落库，读回时还原成
      元组和枚举，对外永远是实体对象。
    """

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.RLock()
        # isolation_level=None：事务由我们自己用 BEGIN IMMEDIATE 控制，
        # 写操作一开始就拿到写锁，避免并发下的“读旧值再更新”。
        self._db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA busy_timeout = 5000")

    # ---------- 底层工具 ----------

    def _schema_sql(self) -> str:
        """schema.sql 与当前文件同目录，直接读取建表脚本。"""
        return Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")

    @contextmanager
    def _transaction(self):
        """一个写事务：要么全部提交，要么整体回滚。"""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                # COMMIT 本身也可能失败（等锁超时）。失败时事务仍开着，必须回滚，
                # 否则这个连接之后的写入都会报“事务中不能开启新事务”。
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def close(self) -> None:
        """关闭数据库连接（测试里反复 build() 时由 System.close 调用）。"""
        with self._lock:
            self._db.close()

    # ---------- 初始化 ----------

    def initialize(self, materials, menu_items, initial_stock):
        materials, menu_items = list(materials), list(menu_items)
        with self._lock:
            try:
                self._db.executescript(self._schema_sql())
                self._db.execute("PRAGMA foreign_keys = ON")
                # 幂等：表里已经有数据就只做健康检查，绝不覆盖（程序重启后会再调一次）。
                if self._db.execute("SELECT COUNT(*) FROM materials").fetchone()[0]:
                    self._check_stock_rows()
                    return
                with self._transaction():
                    self._db.executemany(
                        "INSERT INTO materials (id, name, unit, capacity, warn_threshold, sort_order)"
                        " VALUES (?, ?, ?, ?, ?, ?)",
                        [(m.id, m.name, m.unit, m.capacity, m.warn_threshold, i)
                         for i, m in enumerate(materials)])
                    self._db.executemany(
                        "INSERT INTO menu_items (id, name, kind, price_fen, description, color,"
                        " consumption, hot_allowed, iced_allowed, sort_order)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [(x.id, x.name, x.kind.value, x.price_fen, x.description, x.color,
                          _encode(x.consumption), int(x.hot_allowed), int(x.iced_allowed), i)
                         for i, x in enumerate(menu_items)])
                    self._db.executemany(
                        "INSERT INTO stock (material_id, quantity) VALUES (?, ?)",
                        [(m.id, int(initial_stock.get(m.id, 0))) for m in materials])
            except sqlite3.DatabaseError as e:
                raise DrinkError(ErrorCode.INVALID_STATE,
                                 f"数据库 {self.db_path} 无法使用：{e}") from None

    def _check_stock_rows(self):
        """已有数据时：库存行必须齐全且非负，否则明确报错（不要静默吞掉坏数据）。"""
        broken = [r[0] for r in self._db.execute(
            "SELECT m.id FROM materials m LEFT JOIN stock s ON s.material_id = m.id"
            " WHERE s.quantity IS NULL OR s.quantity < 0 ORDER BY m.id")]
        if broken:
            raise DrinkError(ErrorCode.INVALID_STATE,
                             f"数据库 {self.db_path} 的库存数据缺失或为负：{', '.join(broken)}。"
                             "请从备份恢复，不要直接删除数据库")

    # ---------- 原料与菜单 ----------

    def list_materials(self):
        with self._lock:
            rows = self._db.execute("SELECT * FROM materials ORDER BY sort_order").fetchall()
        return [_material_from_row(r) for r in rows]

    def list_menu_items(self):
        with self._lock:
            rows = self._db.execute("SELECT * FROM menu_items ORDER BY sort_order").fetchall()
        return [_menu_item_from_row(r) for r in rows]

    def get_menu_item(self, item_id):
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM menu_items WHERE id = ?", (item_id,)).fetchone()
        return _menu_item_from_row(row) if row else None

    # ---------- 库存 ----------

    def list_stock(self):
        with self._lock:
            rows = self._db.execute(
                "SELECT m.*, s.quantity FROM materials m"
                " JOIN stock s ON s.material_id = m.id ORDER BY m.sort_order").fetchall()
        return [StockLevel(_material_from_row(r), r["quantity"]) for r in rows]

    def get_stock(self, material_id):
        with self._lock:
            row = self._db.execute(
                "SELECT m.*, s.quantity FROM materials m"
                " JOIN stock s ON s.material_id = m.id WHERE m.id = ?",
                (material_id,)).fetchone()
        if row is None:
            raise DrinkError(ErrorCode.NOT_FOUND, f"没有原料 {material_id}")
        return StockLevel(_material_from_row(row), row["quantity"])

    def apply_stock_changes(self, deltas):
        if not deltas:
            return
        ids = list(deltas)
        placeholders = ",".join("?" * len(ids))
        # 一个事务内“先全部检查、再全部更新”，任一出错整体回滚。
        with self._transaction():
            rows = self._db.execute(
                f"SELECT material_id, quantity FROM stock WHERE material_id IN ({placeholders})",
                ids).fetchall()
            current = {r["material_id"]: r["quantity"] for r in rows}
            unknown = sorted(k for k in ids if k not in current)
            if unknown:
                raise DrinkError(ErrorCode.NOT_FOUND, f"没有原料 {', '.join(unknown)}")
            shortage = sorted(k for k, d in deltas.items() if current[k] + d < 0)
            if shortage:
                raise DrinkError(ErrorCode.OUT_OF_STOCK, "库存不足", missing=shortage)
            self._db.executemany(
                "UPDATE stock SET quantity = quantity + ? WHERE material_id = ?",
                [(d, k) for k, d in deltas.items()])

    # ---------- 订单 ----------

    def save_order(self, order):
        values = (order.order_id, order.machine_id, _encode(order.recipe), _encode(order.lines),
                  order.total_fen, order.status.value, order.created_at, order.updated_at,
                  order.expires_at, _encode(order.payment) if order.payment else None,
                  order.failure_reason)
        with self._transaction():
            # UPSERT：保留原 rowid，让“同一毫秒内的排序”在覆盖后不变。
            self._db.execute(
                "INSERT INTO orders (order_id, machine_id, recipe, lines, total_fen, status,"
                " created_at, updated_at, expires_at, payment, failure_reason)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(order_id) DO UPDATE SET"
                " machine_id = excluded.machine_id, recipe = excluded.recipe,"
                " lines = excluded.lines, total_fen = excluded.total_fen,"
                " status = excluded.status, created_at = excluded.created_at,"
                " updated_at = excluded.updated_at, expires_at = excluded.expires_at,"
                " payment = excluded.payment, failure_reason = excluded.failure_reason", values)

    def get_order(self, order_id):
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        return _order_from_row(row) if row else None

    def list_orders(self, *, machine_id=None, statuses=None, since_ms=None, until_ms=None,
                    limit=None):
        clauses = ["1 = 1"]
        params = []
        if machine_id is not None:
            clauses.append("machine_id = ?")
            params.append(machine_id)
        if statuses is not None:
            values = [OrderStatus(s).value for s in statuses]
            if not values:
                return []
            clauses.append("status IN ({})".format(",".join("?" * len(values))))
            params += values
        if since_ms is not None:
            clauses.append("created_at >= ?")
            params.append(since_ms)
        if until_ms is not None:
            clauses.append("created_at < ?")
            params.append(until_ms)
        sql = "SELECT * FROM orders WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, rowid ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [_order_from_row(r) for r in rows]

    # ---------- 补货记录 ----------

    def add_restock(self, material_id, quantity, operator, created_at):
        with self._transaction():
            cur = self._db.execute(
                "INSERT INTO restocks (material_id, quantity, operator, created_at)"
                " VALUES (?, ?, ?, ?)", (material_id, quantity, operator, created_at))
            return RestockRecord(cur.lastrowid, material_id, quantity, operator, created_at)

    def list_restocks(self, limit=50):
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM restocks ORDER BY created_at DESC, record_id DESC LIMIT ?",
                (limit,)).fetchall()
        return [RestockRecord(r["record_id"], r["material_id"], r["quantity"], r["operator"],
                              r["created_at"]) for r in rows]
