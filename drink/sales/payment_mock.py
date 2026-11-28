"""模拟支付（已完成，可直接使用）。负责人：B。

二维码内容是 mock-pay://...，界面显示后，用维护页或 POST /api/dev/payments/<id>/succeed
模拟“顾客扫码付款成功”。

模拟的是一个外部支付渠道：支付记录存在渠道自己的 SQLite 文件里（不是饮料机的数据库），
所以饮料机程序重启后，渠道仍然记得每笔交易，和支付宝的行为一致。
db_path 为 ":memory:"（默认）时只存在于本进程，契约测试用这个。
"""
from __future__ import annotations

import sqlite3
import threading

from drink.model import DrinkError, ErrorCode, PaymentInfo, PaymentStatus

from .interfaces import PaymentGateway

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mock_payments (
    order_id    TEXT PRIMARY KEY,
    amount_fen  INTEGER NOT NULL CHECK (amount_fen > 0),
    subject     TEXT    NOT NULL,
    status      TEXT    NOT NULL
);
"""


class MockPayment(PaymentGateway):
    method = "mock"

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA busy_timeout = 5000")
        self._db.executescript(_SCHEMA)

    def _get(self, order_id: str) -> tuple[int, PaymentStatus]:
        row = self._db.execute("SELECT amount_fen, status FROM mock_payments WHERE order_id = ?",
                               (order_id,)).fetchone()
        if row is None:
            raise DrinkError(ErrorCode.NOT_FOUND, f"没有订单 {order_id} 的支付记录")
        return row[0], PaymentStatus(row[1])

    def _set(self, order_id: str, status: PaymentStatus) -> None:
        self._db.execute("UPDATE mock_payments SET status = ? WHERE order_id = ?",
                         (status.value, order_id))

    def create(self, order_id, amount_fen, subject):
        if amount_fen <= 0:
            raise DrinkError(ErrorCode.INVALID_ARGUMENT, "金额必须大于 0")
        with self._lock:
            # 幂等：同一订单再次预下单，返回原来那笔交易
            self._db.execute("INSERT OR IGNORE INTO mock_payments VALUES (?, ?, ?, ?)",
                             (order_id, amount_fen, subject, PaymentStatus.WAITING.value))
            amount, status = self._get(order_id)
            return PaymentInfo(self.method, f"mock-pay://{order_id}?amount_fen={amount}", status)

    def query(self, order_id):
        with self._lock:
            return self._get(order_id)[1]

    def close(self, order_id):
        with self._lock:
            _, status = self._get(order_id)
            if status == PaymentStatus.WAITING:
                self._set(order_id, PaymentStatus.CLOSED)
                return PaymentStatus.CLOSED
            return status

    def refund(self, order_id, amount_fen):
        with self._lock:
            amount, status = self._get(order_id)
            if status != PaymentStatus.SUCCESS:
                raise DrinkError(ErrorCode.INVALID_STATE, "只有已付款的订单可以退款")
            if amount_fen != amount:
                raise DrinkError(ErrorCode.INVALID_ARGUMENT, "只支持全额退款")
            self._set(order_id, PaymentStatus.REFUNDED)

    # ----- 仅模拟支付有：演示用 -----
    def simulate_success(self, order_id: str) -> None:
        with self._lock:
            if self._get(order_id)[1] != PaymentStatus.WAITING:
                raise DrinkError(ErrorCode.INVALID_STATE, "该支付不在等待付款状态")
            self._set(order_id, PaymentStatus.SUCCESS)

    def simulate_close(self, order_id: str) -> None:
        """模拟顾客支付失败 / 支付渠道关闭了交易。"""
        self.close(order_id)

    def close_db(self) -> None:
        """关闭渠道自己的数据库连接。长期运行的程序不用调用；
        测试里反复 build() 时必须调用，否则连接会越积越多。"""
        with self._lock:
            self._db.close()
