"""参考实现：全部接口的一份可运行实现。

用途：
1. 证明契约测试本身是对的（参考实现必须 100% 通过）；
2. 队友的模块还没写完时，用参考实现顶上，让整个程序先跑起来（python run.py 默认就用它）；
3. 遇到“这个接口到底该怎么表现”的疑问时，可以读这里的代码。

技术栈和正式实现一致：数据存进 SQLite，表结构共用 drink/model/schema.sql，重启不丢。
所以“先检查再更新”“重开数据库数据还在”这类行为，在参考实现上就能真正测到，
而不是只在内存字典里成立。

正式实现不要 import 这个文件。正式实现和这里的区别是各人自己的写法和取舍
（例如 D 可以调整表结构和索引、拆表），以及机器模拟器更像真机、支付可接支付宝沙箱。
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
import threading
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from drink.maintenance.interfaces import InventoryService, MachineDriver, StatsService
from drink.model import (ComboCount, DrinkError, ErrorCode, FaultCode, ItemKind, JobState,
                         JobStatus, MachineState, Material, Menu, MenuEntry, MenuItem, Order,
                         OrderLine, OrderStatus, PaymentInfo, PaymentStatus, Quote, Recipe,
                         RestockRecord, SalesSummary, Size, StockLevel, Sugar, Temperature)
from drink.model.serialize import to_jsonable
from drink.model import seed
from drink.model.repository import Repository
from drink.sales.interfaces import IngredientService, OrderService


def _check_operator(operator):
    """校验补货/退款的操作人字段，返回 strip 后的字符串。"""
    if not isinstance(operator, str) or not operator.strip():
        raise DrinkError(ErrorCode.INVALID_ARGUMENT, "请填写操作人")
    if len(operator.strip()) > seed.MAX_OPERATOR_LEN:
        raise DrinkError(ErrorCode.INVALID_ARGUMENT,
                         f"操作人最多 {seed.MAX_OPERATOR_LEN} 个字符")
    return operator.strip()


# ====================================================================== 数据结构（D）

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "model" / "schema.sql"


def _dump(obj):
    return json.dumps(to_jsonable(obj), ensure_ascii=False)


def _material(row):
    return Material(row["id"], row["name"], row["unit"], row["capacity"], row["warn_threshold"])


def _menu_item(row):
    return MenuItem(row["id"], row["name"], ItemKind(row["kind"]), row["price_fen"],
                    row["description"], row["color"], json.loads(row["consumption"]),
                    bool(row["hot_allowed"]), bool(row["iced_allowed"]))


def _order(row):
    r = json.loads(row["recipe"])
    recipe = Recipe(r["base_id"], tuple(r["addon_ids"]), Size(r["size"]),
                    Temperature(r["temperature"]), Sugar(r["sugar"]))
    lines = tuple(OrderLine(x["label"], x["price_fen"]) for x in json.loads(row["lines"]))
    p = json.loads(row["payment"]) if row["payment"] else None
    payment = PaymentInfo(p["method"], p["qr_content"], PaymentStatus(p["status"])) if p else None
    return Order(row["order_id"], row["machine_id"], recipe, lines, row["total_fen"],
                 OrderStatus(row["status"]), row["created_at"], row["updated_at"],
                 row["expires_at"], payment, row["failure_reason"])


class RefSqliteRepository(Repository):
    """参考仓储：SQLite，表结构与正式实现共用 drink/model/schema.sql。

    - db_path 为文件路径时数据落盘，程序重启后订单、库存、补货记录都还在（run.py 用 data/drink.db）；
      为 ":memory:" 时库只存在于本进程（测试默认）。
    - 整个进程共用一个连接，所有读写在同一把锁内完成（Flask 多线程）。
    - 嵌套字段（consumption、recipe、lines、payment）存 JSON 字符串，读回时还原成 tuple 和枚举。
    """

    def __init__(self, db_path):
        self.db_path = db_path
        self._lock = threading.RLock()
        # isolation_level=None：自己用 BEGIN IMMEDIATE 管事务，写操作一开始就拿到写锁，
        # 即使另一个进程同时打开同一个库，“先检查再更新”之间也不会被插队
        self._db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA busy_timeout = 5000")

    @contextmanager
    def _write(self):
        """一个写事务：全部成功才提交，任何异常都整体回滚。"""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self._db.execute("COMMIT")
            except BaseException:
                # COMMIT 等锁超时时事务仍开着，回滚后连接才能继续使用
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def close(self):
        with self._lock:
            self._db.close()

    def initialize(self, materials, menu_items, initial_stock):
        materials, menu_items = list(materials), list(menu_items)
        with self._lock:
            try:
                self._db.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
                self._db.execute("PRAGMA foreign_keys = ON")
                if self._db.execute("SELECT COUNT(*) FROM materials").fetchone()[0]:
                    self._check_stock_rows()      # 已有数据：不覆盖，但坏数据要明确报错
                    return
                with self._write():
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
                          _dump(x.consumption), int(x.hot_allowed), int(x.iced_allowed), i)
                         for i, x in enumerate(menu_items)])
                    self._db.executemany(
                        "INSERT INTO stock (material_id, quantity) VALUES (?, ?)",
                        [(m.id, int(initial_stock.get(m.id, 0))) for m in materials])
            except sqlite3.DatabaseError as e:
                raise DrinkError(ErrorCode.INVALID_STATE,
                                 f"数据库 {self.db_path} 无法使用：{e}") from None

    def _check_stock_rows(self):
        bad = [r[0] for r in self._db.execute(
            "SELECT m.id FROM materials m LEFT JOIN stock s ON s.material_id = m.id"
            " WHERE s.quantity IS NULL OR s.quantity < 0 ORDER BY m.id")]
        if bad:
            raise DrinkError(ErrorCode.INVALID_STATE,
                             f"数据库 {self.db_path} 的库存数据缺失或为负：{', '.join(bad)}。"
                             "请从备份恢复，不要直接删除数据库")

    def list_materials(self):
        with self._lock:
            return [_material(r) for r in self._db.execute(
                "SELECT * FROM materials ORDER BY sort_order")]

    def list_menu_items(self):
        with self._lock:
            return [_menu_item(r) for r in self._db.execute(
                "SELECT * FROM menu_items ORDER BY sort_order")]

    def get_menu_item(self, item_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM menu_items WHERE id = ?", (item_id,)).fetchone()
        return _menu_item(row) if row else None

    def list_stock(self):
        with self._lock:
            return [StockLevel(_material(r), r["quantity"]) for r in self._db.execute(
                "SELECT m.*, s.quantity FROM materials m JOIN stock s ON s.material_id = m.id"
                " ORDER BY m.sort_order")]

    def get_stock(self, material_id):
        with self._lock:
            row = self._db.execute(
                "SELECT m.*, s.quantity FROM materials m JOIN stock s ON s.material_id = m.id"
                " WHERE m.id = ?", (material_id,)).fetchone()
        if row is None:
            raise DrinkError(ErrorCode.NOT_FOUND, f"没有原料 {material_id}")
        return StockLevel(_material(row), row["quantity"])

    def apply_stock_changes(self, deltas):
        if not deltas:
            return
        ids = list(deltas)
        with self._write():      # 一个事务：先全部检查，再全部更新；出错整体回滚
            current = {r["material_id"]: r["quantity"] for r in self._db.execute(
                f"SELECT material_id, quantity FROM stock WHERE material_id IN"
                f" ({','.join('?' * len(ids))})", ids)}
            unknown = sorted(k for k in ids if k not in current)
            if unknown:
                raise DrinkError(ErrorCode.NOT_FOUND, f"没有原料 {', '.join(unknown)}")
            missing = sorted(k for k, d in deltas.items() if current[k] + d < 0)
            if missing:
                raise DrinkError(ErrorCode.OUT_OF_STOCK, "库存不足", missing=missing)
            self._db.executemany("UPDATE stock SET quantity = quantity + ? WHERE material_id = ?",
                                 [(d, k) for k, d in deltas.items()])

    def save_order(self, order):
        row = (order.order_id, order.machine_id, _dump(order.recipe), _dump(order.lines),
               order.total_fen, order.status.value, order.created_at, order.updated_at,
               order.expires_at, _dump(order.payment) if order.payment else None,
               order.failure_reason)
        with self._write():
            # 用 UPSERT 而不是 INSERT OR REPLACE：保留原来的 rowid，同一毫秒内的排序不会变
            self._db.execute(
                "INSERT INTO orders (order_id, machine_id, recipe, lines, total_fen, status,"
                " created_at, updated_at, expires_at, payment, failure_reason)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(order_id) DO UPDATE SET machine_id = excluded.machine_id,"
                " recipe = excluded.recipe, lines = excluded.lines, total_fen = excluded.total_fen,"
                " status = excluded.status, created_at = excluded.created_at,"
                " updated_at = excluded.updated_at, expires_at = excluded.expires_at,"
                " payment = excluded.payment, failure_reason = excluded.failure_reason", row)

    def get_order(self, order_id):
        with self._lock:
            row = self._db.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        return _order(row) if row else None

    def list_orders(self, *, machine_id=None, statuses=None, since_ms=None, until_ms=None,
                    limit=None):
        sql, args = ["SELECT * FROM orders WHERE 1 = 1"], []
        if machine_id is not None:
            sql.append("AND machine_id = ?")
            args.append(machine_id)
        if statuses is not None:
            values = [OrderStatus(s).value for s in statuses]
            if not values:
                return []
            sql.append(f"AND status IN ({','.join('?' * len(values))})")
            args += values
        if since_ms is not None:
            sql.append("AND created_at >= ?")
            args.append(since_ms)
        if until_ms is not None:
            sql.append("AND created_at < ?")
            args.append(until_ms)
        sql.append("ORDER BY created_at DESC, rowid ASC")
        if limit is not None:
            sql.append("LIMIT ?")
            args.append(limit)
        with self._lock:
            return [_order(r) for r in self._db.execute(" ".join(sql), args)]

    def add_restock(self, material_id, quantity, operator, created_at):
        with self._write():
            cur = self._db.execute(
                "INSERT INTO restocks (material_id, quantity, operator, created_at)"
                " VALUES (?, ?, ?, ?)", (material_id, quantity, operator, created_at))
            return RestockRecord(cur.lastrowid, material_id, quantity, operator, created_at)

    def list_restocks(self, limit=50):
        with self._lock:
            return [RestockRecord(r["record_id"], r["material_id"], r["quantity"], r["operator"],
                                  r["created_at"]) for r in self._db.execute(
                "SELECT * FROM restocks ORDER BY created_at DESC, record_id DESC LIMIT ?",
                (limit,))]


# ====================================================================== 数据维护（C）

class RefInventoryService(InventoryService):

    def __init__(self, repo, clock):
        self.repo = repo
        self.clock = clock
        self._lock = threading.Lock()

    def list_stock(self):
        return self.repo.list_stock()

    def check(self, consumption):
        stock = {s.material.id: s.quantity for s in self.repo.list_stock()}
        return sorted(k for k, need in consumption.items() if stock.get(k, 0) < need)

    def consume(self, consumption, order_id):
        # 只接受正数用量；负数会增加库存，属于调用方错误（正常配方流程不会产生）
        bad = sorted(k for k, v in consumption.items() if not isinstance(v, int) or v < 0)
        if bad:
            raise DrinkError(ErrorCode.INVALID_ARGUMENT,
                             f"消费用量必须为非负整数：{', '.join(bad)}")
        self.repo.apply_stock_changes({k: -v for k, v in consumption.items() if v})

    def restock(self, material_id, quantity, operator):
        if not isinstance(material_id, str) or not material_id:
            raise DrinkError(ErrorCode.INVALID_ARGUMENT, "请选择要补货的原料")
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            raise DrinkError(ErrorCode.INVALID_ARGUMENT, "补货数量必须是正整数")
        operator = _check_operator(operator)
        # 读库存、检查容量、写入必须作为一个整体，否则两个补货请求可能同时读到旧库存后都通过
        with self._lock:
            current = self.repo.get_stock(material_id)
            if current.quantity + quantity > current.material.capacity:
                room = current.material.capacity - current.quantity
                raise DrinkError(ErrorCode.INVALID_ARGUMENT,
                                 f"超过料仓容量，最多还能补 {room}{current.material.unit}")
            self.repo.apply_stock_changes({material_id: quantity})
            self.repo.add_restock(material_id, quantity, operator, self.clock.now_ms())
            return self.repo.get_stock(material_id)

    def list_restocks(self, limit=50):
        return self.repo.list_restocks(limit)


class RefStatsService(StatsService):

    def __init__(self, repo, clock):
        self.repo = repo
        self.clock = clock

    def _combos(self, orders):
        names = {i.id: i.name for i in self.repo.list_menu_items()}
        counter = Counter((o.recipe.base_id, tuple(sorted(o.recipe.addon_ids))) for o in orders)
        combos = []
        for (base, addons), n in counter.items():
            label = " + ".join([names.get(base, base)] + [names.get(a, a) for a in addons])
            combos.append(ComboCount(label, Recipe(base, addons), n))
        combos.sort(key=lambda c: (-c.count, c.label))
        return combos

    def summary(self, machine_id=None, since_ms=None, until_ms=None):
        orders = self.repo.list_orders(machine_id=machine_id,
                                       statuses=[OrderStatus.COMPLETED],
                                       since_ms=since_ms, until_ms=until_ms)
        tz = timezone(timedelta(hours=seed.TZ_OFFSET_HOURS))
        by_hour = Counter(datetime.fromtimestamp(o.created_at / 1000, tz).hour for o in orders)
        by_sugar = Counter(o.recipe.sugar.value for o in orders)
        return SalesSummary(
            machine_id=machine_id,
            since_ms=since_ms if since_ms is not None else 0,
            until_ms=until_ms if until_ms is not None else self.clock.now_ms(),
            order_count=len(orders),
            revenue_fen=sum(o.total_fen for o in orders),
            top_combos=tuple(self._combos(orders)[:5]),
            by_hour=dict(sorted(by_hour.items())),
            by_sugar=dict(sorted(by_sugar.items())),
        )

    def top_recipes(self, limit=3):
        orders = self.repo.list_orders(statuses=[OrderStatus.COMPLETED])
        return self._combos(orders)[:limit]


# ====================================================================== 机器维护（C）

class RefMachine(MachineDriver):
    """最简单的模拟器：一个步骤，按时间线性推进。"""

    def __init__(self, machine_id, clock, job_ms=3000):
        self._machine_id = machine_id
        self.clock = clock
        self.job_ms = job_ms
        self._lock = threading.Lock()
        self._jobs = {}          # order_id -> {"start": ms, "state": JobState, "fault": ...}
        self._faults = []

    @property
    def machine_id(self):
        return self._machine_id

    def _refresh(self):
        now = self.clock.now_ms()
        for job in self._jobs.values():
            if job["state"] == JobState.RUNNING and now - job["start"] >= self.job_ms:
                job["state"] = JobState.DONE

    def _running(self):
        return [j for j in self._jobs.values() if j["state"] == JobState.RUNNING]

    def status(self):
        with self._lock:
            self._refresh()
            return MachineState(self._machine_id, not self._faults, bool(self._running()),
                                tuple(self._faults))

    def start_job(self, order_id, consumption):
        with self._lock:
            self._refresh()
            if order_id in self._jobs:
                return
            if self._faults:
                raise DrinkError(ErrorCode.MACHINE_UNAVAILABLE, "机器故障，暂停服务")
            if self._running():
                raise DrinkError(ErrorCode.MACHINE_UNAVAILABLE, "机器正在制作上一杯")
            self._jobs[order_id] = {"start": self.clock.now_ms(), "state": JobState.RUNNING,
                                    "fault": None}

    def job_status(self, order_id):
        with self._lock:
            self._refresh()
            job = self._jobs.get(order_id)
            if job is None:
                raise DrinkError(ErrorCode.NOT_FOUND, f"没有订单 {order_id} 的制作任务")
            if job["state"] == JobState.DONE:
                return JobStatus(order_id, JobState.DONE, 100, "已完成")
            if job["state"] == JobState.FAILED:
                return JobStatus(order_id, JobState.FAILED, job["progress"], "故障停止",
                                 job["fault"])
            elapsed = self.clock.now_ms() - job["start"]
            progress = min(99, elapsed * 100 // self.job_ms)
            return JobStatus(order_id, JobState.RUNNING, progress, "制作中")

    def clear_fault(self, code=None):
        with self._lock:
            self._faults = [] if code is None else [f for f in self._faults if f != code]
        return self.status()

    def inject_fault(self, code: FaultCode) -> None:
        with self._lock:
            self._refresh()
            if code not in self._faults:
                self._faults.append(code)
            now = self.clock.now_ms()
            for job in self._running():
                job["state"] = JobState.FAILED
                job["fault"] = code
                job["progress"] = min(99, (now - job["start"]) * 100 // self.job_ms)


# ====================================================================== 食材端（B）

class RefIngredientService(IngredientService):

    def __init__(self, repo, inventory, stats):
        self.repo = repo
        self.inventory = inventory
        self.stats = stats

    def _item(self, item_id, kind):
        item = self.repo.get_menu_item(item_id)
        if item is None or item.kind != kind:
            what = "基底" if kind == ItemKind.BASE else "加料"
            raise DrinkError(ErrorCode.INVALID_RECIPE, f"没有这种{what}：{item_id}")
        return item

    def validate(self, recipe):
        base = self._item(recipe.base_id, ItemKind.BASE)
        if len(set(recipe.addon_ids)) != len(recipe.addon_ids):
            raise DrinkError(ErrorCode.INVALID_RECIPE, "同一种加料不能重复选择")
        if len(recipe.addon_ids) > seed.MAX_ADDONS:
            raise DrinkError(ErrorCode.INVALID_RECIPE, f"加料最多 {seed.MAX_ADDONS} 种")
        for a in recipe.addon_ids:
            self._item(a, ItemKind.ADDON)
        if recipe.temperature == Temperature.HOT and not base.hot_allowed:
            raise DrinkError(ErrorCode.INVALID_RECIPE, f"{base.name}不能做热饮")
        if recipe.temperature == Temperature.ICED and not base.iced_allowed:
            raise DrinkError(ErrorCode.INVALID_RECIPE, f"{base.name}不能加冰")

    def quote(self, recipe):
        self.validate(recipe)
        base = self.repo.get_menu_item(recipe.base_id)
        lines = [OrderLine(base.name, base.price_fen)]
        for a in recipe.addon_ids:
            item = self.repo.get_menu_item(a)
            lines.append(OrderLine(item.name, item.price_fen))
        extra = seed.SIZE_EXTRA_FEN[recipe.size]
        if extra:
            lines.append(OrderLine("大杯", extra))
        return Quote(tuple(lines), sum(line.price_fen for line in lines))

    def consumption_of(self, recipe):
        self.validate(recipe)
        factor = seed.SIZE_FACTOR[recipe.size]
        result = Counter()
        for k, v in self.repo.get_menu_item(recipe.base_id).consumption.items():
            result[k] += round(v * factor)
        result["syrup"] += round(seed.SUGAR_SYRUP_ML[recipe.sugar] * factor)
        result["ice"] += round(seed.ICE_G[recipe.temperature] * factor)
        for a in recipe.addon_ids:
            for k, v in self.repo.get_menu_item(a).consumption.items():
                result[k] += v
        result["cup"] += 1
        return {k: v for k, v in result.items() if v > 0}

    def get_menu(self):
        bases, addons = [], []
        for item in self.repo.list_menu_items():
            if item.kind == ItemKind.BASE:
                need = {k: round(v * seed.SIZE_FACTOR[Size.L]) for k, v in item.consumption.items()}
                need["cup"] = need.get("cup", 0) + 1
                bases.append(MenuEntry(item, not self.inventory.check(need)))
            else:
                addons.append(MenuEntry(item, not self.inventory.check(dict(item.consumption))))
        return Menu(tuple(bases), tuple(addons), tuple(Size), tuple(Temperature), tuple(Sugar),
                    {s.value: f for s, f in seed.SIZE_EXTRA_FEN.items()}, seed.DEFAULT_RECIPE)

    def _usable(self, recipe):
        try:
            return not self.inventory.check(self.consumption_of(recipe))
        except DrinkError:
            return False

    def recommend(self, limit=3):
        candidates = [c.recipe for c in self.stats.top_recipes(limit * 2)]
        candidates += list(seed.PRESET_RECOMMENDATIONS)
        result, seen = [], set()
        for r in candidates:
            key = (r.base_id, frozenset(r.addon_ids))
            if key in seen or not self._usable(r):
                continue
            seen.add(key)
            result.append(r)
            if len(result) == limit:
                break
        return result


# ====================================================================== 销售端（B）

class RefOrderService(OrderService):

    def __init__(self, machine_id, repo, ingredient, inventory, machine, payment, clock):
        self.machine_id = machine_id
        self.repo = repo
        self.ingredient = ingredient
        self.inventory = inventory
        self.machine = machine
        self.payment = payment
        self.clock = clock
        self._lock = threading.RLock()
        self._seq = 0

    def _new_id(self):
        # 序号只在本进程内递增；程序重启后可能和旧单撞号，所以到仓库查重（03 §4.4）
        while True:
            self._seq += 1
            order_id = f"{self.machine_id}-{self.clock.now_ms()}-{self._seq}"
            if self.repo.get_order(order_id) is None:
                return order_id

    def _close_unpaid(self, order, status):
        """关闭 AWAITING_PAYMENT 订单的支付，记成 status（CANCELLED / EXPIRED）。
        关单时发现顾客刚好付了款，就改记 PAID 并继续推进，钱不能落在已关闭的订单上。"""
        ps = self.payment.close(order.order_id)
        if ps == PaymentStatus.SUCCESS:
            return self._advance(self._save(order, status=OrderStatus.PAID,
                                            payment=self._with_payment_status(order, ps)))
        if ps == PaymentStatus.CLOSED:
            return self._save(order, status=status,
                              payment=self._with_payment_status(order, PaymentStatus.CLOSED))
        # 其他返回值（如 WAITING：渠道没关掉、顾客仍可能付款）都不能记成取消/超时。
        # 订单保持 AWAITING_PAYMENT，下次查询或取消时再关一次。
        raise DrinkError(ErrorCode.PAYMENT_ERROR, f"支付渠道未能关闭交易（当前状态 {ps}），请稍后重试")

    def _save(self, order, **changes):
        updated = dataclasses.replace(order, updated_at=self.clock.now_ms(), **changes)
        self.repo.save_order(updated)
        return updated

    def _with_payment_status(self, order, status):
        return dataclasses.replace(order.payment, status=status) if order.payment else None

    def create_order(self, recipe):
        with self._lock:
            self.ingredient.validate(recipe)
            state = self.machine.status()
            if not state.online:
                raise DrinkError(ErrorCode.MACHINE_UNAVAILABLE, "机器故障，暂停服务")
            active = self.repo.list_orders(
                machine_id=self.machine_id,
                statuses=[s for s in OrderStatus if s.is_active])
            for old in active:
                old = self._advance(old)
                if old.status == OrderStatus.AWAITING_PAYMENT:
                    old = self._close_unpaid(old, OrderStatus.CANCELLED)
                if old.status in (OrderStatus.PAID, OrderStatus.MAKING):
                    raise DrinkError(ErrorCode.MACHINE_UNAVAILABLE, "上一杯还在制作，请稍候")
            missing = self.inventory.check(self.ingredient.consumption_of(recipe))
            if missing:
                raise DrinkError(ErrorCode.OUT_OF_STOCK, "部分原料不足，请换一种配方",
                                 missing=missing)
            quote = self.ingredient.quote(recipe)
            order_id = self._new_id()
            subject = quote.lines[0].label
            payment = self.payment.create(order_id, quote.total_fen, subject)
            now = self.clock.now_ms()
            order = Order(order_id, self.machine_id, recipe, quote.lines, quote.total_fen,
                          OrderStatus.AWAITING_PAYMENT, now, now,
                          now + seed.PAYMENT_TIMEOUT_MS, payment)
            self.repo.save_order(order)
            return order

    def _advance(self, order):
        if order.status == OrderStatus.AWAITING_PAYMENT:
            ps = self.payment.query(order.order_id)
            if ps == PaymentStatus.SUCCESS:
                order = self._save(order, status=OrderStatus.PAID,
                                   payment=self._with_payment_status(order, ps))
            elif ps == PaymentStatus.CLOSED:
                return self._save(order, status=OrderStatus.CANCELLED,
                                  payment=self._with_payment_status(order, ps))
            elif self.clock.now_ms() >= order.expires_at:
                return self._close_unpaid(order, OrderStatus.EXPIRED)
            else:
                return order
        if order.status == OrderStatus.PAID:
            consumption = self.ingredient.consumption_of(order.recipe)
            try:
                missing = self.inventory.check(consumption)
                if missing:
                    raise DrinkError(ErrorCode.OUT_OF_STOCK, "原料不足：" + "、".join(missing))
                self.machine.start_job(order.order_id, consumption)
                self.inventory.consume(consumption, order.order_id)
            except DrinkError as e:
                return self._save(order, status=OrderStatus.PRODUCTION_FAILED,
                                  failure_reason=e.message)
            order = self._save(order, status=OrderStatus.MAKING)
        if order.status == OrderStatus.MAKING:
            try:
                job = self.machine.job_status(order.order_id)
            except DrinkError as e:
                if e.code != ErrorCode.NOT_FOUND:
                    raise
                return self._save(order, status=OrderStatus.PRODUCTION_FAILED,
                                  failure_reason="机器已重启，制作状态丢失")
            if job.state == JobState.DONE:
                return self._save(order, status=OrderStatus.COMPLETED)
            if job.state == JobState.FAILED:
                reason = f"制作故障：{job.fault.value}" if job.fault else "制作故障"
                return self._save(order, status=OrderStatus.PRODUCTION_FAILED,
                                  failure_reason=reason)
        return order

    def _load(self, order_id):
        order = self.repo.get_order(order_id)
        if order is None:
            raise DrinkError(ErrorCode.NOT_FOUND, f"没有订单 {order_id}")
        return order

    def get_order(self, order_id):
        with self._lock:
            return self._advance(self._load(order_id))

    def cancel_order(self, order_id):
        with self._lock:
            order = self._advance(self._load(order_id))
            if order.status == OrderStatus.AWAITING_PAYMENT:
                order = self._close_unpaid(order, OrderStatus.CANCELLED)
                if order.status == OrderStatus.CANCELLED:
                    return order
            raise DrinkError(ErrorCode.INVALID_STATE, "订单已付款或已结束，不能取消")

    def list_orders(self, status=None, limit=50):
        with self._lock:
            for order in self.repo.list_orders(machine_id=self.machine_id,
                                               statuses=[s for s in OrderStatus if s.is_active]):
                self._advance(order)
        statuses = [status] if status is not None else None
        return self.repo.list_orders(machine_id=self.machine_id, statuses=statuses, limit=limit)

    def refund_order(self, order_id, operator):
        with self._lock:
            order = self._load(order_id)
            if order.status != OrderStatus.PRODUCTION_FAILED:
                raise DrinkError(ErrorCode.INVALID_STATE, "只有制作失败的订单可以退款")
            operator = _check_operator(operator)
            self.payment.refund(order_id, order.total_fen)
            return self._save(order, status=OrderStatus.REFUNDED,
                              payment=self._with_payment_status(order, PaymentStatus.REFUNDED))
