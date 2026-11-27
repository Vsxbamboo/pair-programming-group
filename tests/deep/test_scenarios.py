"""S/T/D cases: same tests run reference, all-real or selected real components."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, BrokenBarrierError
import pytest
from drink.model import DrinkError, ErrorCode, Recipe, OrderStatus as O, PaymentStatus as P, FaultCode
from drink.model import seed
from helpers import make_order

ALL_REAL = True
OWNER = '深入测试'

def error(code, fn, *args):
    with pytest.raises(DrinkError) as e:
        fn(*args)
    assert e.value.code == code

def stock(s):
    return {x.material.id: x.quantity for x in s.repo.list_stock()}

def refill(s):
    s.repo.apply_stock_changes({x.material.id:x.material.capacity-x.quantity for x in s.repo.list_stock()})

def paid(s):
    o=s.orders.create_order(Recipe('milk_tea'));s.payment.simulate_success(o.order_id)
    return s.orders.get_order(o.order_id)

def restart(s):
    s.machine=type(s.machine)(s.machine.machine_id,s.clock,job_ms=5000)
    s.orders=type(s.orders)(s.machine.machine_id,s.repo,s.ingredient,s.inventory,s.machine,s.payment,s.clock)

def test_S1_replace_unpaid(system):
    a=system.orders.create_order(Recipe('milk_tea'));b=system.orders.create_order(Recipe('jasmine'))
    assert system.orders.get_order(a.order_id).status == O.CANCELLED
    assert system.payment.query(a.order_id)==P.CLOSED
    assert b.status==O.AWAITING_PAYMENT

def test_S2_paid_blocks_new(system):
    a=paid(system)
    error(ErrorCode.MACHINE_UNAVAILABLE,system.orders.create_order,Recipe('jasmine'))
    assert system.orders.get_order(a.order_id).status==O.MAKING

@pytest.mark.slow
def test_S3_payment_cancel_200_rounds(system):
    s=system
    for _ in range(200):
        refill(s);s.clock.advance(5001)
        for o in s.repo.list_orders():s.orders.get_order(o.order_id)
        o=s.orders.create_order(Recipe('milk_tea'));bar=Barrier(2)
        def run(fn):
            bar.wait(timeout=5)
            try:return fn(o.order_id)
            except DrinkError as e:return e.code
        with ThreadPoolExecutor(2) as pool:
            a=pool.submit(run,s.orders.cancel_order);b=pool.submit(run,s.payment.simulate_success)
            cancel,pay=a.result(),b.result()
        final=s.orders.get_order(o.order_id);payment=s.payment.query(o.order_id)
        assert ((final.status==O.CANCELLED and payment==P.CLOSED) or
                (final.status==O.MAKING and payment==P.SUCCESS and cancel==ErrorCode.INVALID_STATE))

def test_S3_forced_payment_between_check_and_close(system,monkeypatch):
    s=system;o=s.orders.create_order(Recipe('milk_tea'));close=s.payment.close
    def raced(oid):
        # 支付接口约定 close 返回关闭后的实际状态，包装时要原样传回
        s.payment.simulate_success(oid);return close(oid)
    monkeypatch.setattr(s.payment,'close',raced)
    try:s.orders.cancel_order(o.order_id)
    except DrinkError as e:assert e.code==ErrorCode.INVALID_STATE
    final=s.orders.get_order(o.order_id)
    assert not (final.status==O.CANCELLED and s.payment.query(o.order_id)==P.SUCCESS), 'paid money stranded in CANCELLED'

def test_S4_cancel_concurrently(system):
    s=system;o=s.orders.create_order(Recipe('milk_tea'));bar=Barrier(20)
    def cancel(_):
        bar.wait(timeout=10)
        try:return s.orders.cancel_order(o.order_id).status
        except DrinkError as e:return e.code
    with ThreadPoolExecutor(20) as pool:r=list(pool.map(cancel,range(20)))
    assert r.count(O.CANCELLED)==1 and r.count(ErrorCode.INVALID_STATE)==19

def test_S5_create_concurrently(system):
    bar=Barrier(20)
    def create(_):bar.wait(timeout=10);return system.orders.create_order(Recipe('jasmine'))
    with ThreadPoolExecutor(20) as pool:orders=list(pool.map(create,range(20)))
    assert len({o.order_id for o in orders})==20
    assert sum(o.status.is_active for o in system.repo.list_orders())==1

@pytest.mark.parametrize('state',[O.COMPLETED,O.CANCELLED,O.EXPIRED,O.REFUNDED])
def test_S6_S7_terminal_operations(system,state):
    o=make_order(status=state);system.repo.save_order(o)
    error(ErrorCode.INVALID_STATE,system.orders.cancel_order,o.order_id)
    error(ErrorCode.INVALID_STATE,system.orders.refund_order,o.order_id,'tester')
    assert system.repo.get_order(o.order_id)==o

def test_S7_blank_refund_operator(system):
    o=make_order(status=O.PRODUCTION_FAILED);system.repo.save_order(o)
    error(ErrorCode.INVALID_ARGUMENT,system.orders.refund_order,o.order_id,'   ')

def test_S8_stock_lost_after_payment(system):
    s=system;o=s.orders.create_order(Recipe('milk_tea'));s.payment.simulate_success(o.order_id)
    s.repo.apply_stock_changes({'milk':-s.repo.get_stock('milk').quantity});before=stock(s)
    assert s.orders.get_order(o.order_id).status==O.PRODUCTION_FAILED
    assert stock(s)==before

def test_S9_restart_machine(system):
    s=system;o=paid(s);restart(s);o=s.orders.get_order(o.order_id)
    assert o.status==O.PRODUCTION_FAILED and '机器已重启' in o.failure_reason
    assert s.orders.refund_order(o.order_id,'tester').status==O.REFUNDED

@pytest.mark.parametrize('fault',list(FaultCode))
def test_S10_faults(system,fault):
    s=system;o=paid(s);s.machine.inject_fault(fault)
    o=s.orders.get_order(o.order_id)
    assert o.status==O.PRODUCTION_FAILED and fault.value in o.failure_reason
    assert not s.machine.status().online
    s.machine.clear_fault();assert s.orders.create_order(Recipe('jasmine')).status==O.AWAITING_PAYMENT

def test_S11_offline_queries_cancel_refund(system):
    s=system;o=s.orders.create_order(Recipe('jasmine'));s.machine.inject_fault(FaultCode.CUP_JAM)
    error(ErrorCode.MACHINE_UNAVAILABLE,s.orders.create_order,Recipe('jasmine'))
    assert s.orders.get_order(o.order_id).status==O.AWAITING_PAYMENT
    assert s.orders.cancel_order(o.order_id).status==O.CANCELLED
    s.machine.clear_fault();o=paid(s);s.machine.inject_fault(FaultCode.PUMP_ERROR)
    assert s.orders.get_order(o.order_id).status==O.PRODUCTION_FAILED
    assert s.orders.refund_order(o.order_id,'tester').status==O.REFUNDED

def test_T1_exact_timeout(system):
    s=system;o=s.orders.create_order(Recipe('jasmine'));s.clock.advance(119999)
    assert s.orders.get_order(o.order_id).status==O.AWAITING_PAYMENT
    s.clock.advance(1);assert s.orders.get_order(o.order_id).status==O.EXPIRED
    assert s.payment.query(o.order_id)==P.CLOSED

def test_T2_late_mock_payment_rejected(system):
    s=system;o=s.orders.create_order(Recipe('jasmine'));s.clock.advance(120001);s.orders.get_order(o.order_id)
    error(ErrorCode.INVALID_STATE,s.payment.simulate_success,o.order_id)
    assert s.payment.query(o.order_id)==P.CLOSED

def test_T3_no_poll_then_new_order(system):
    s=system;o=s.orders.create_order(Recipe('jasmine'));s.clock.advance(120001)
    s.orders.create_order(Recipe('jasmine'));assert s.repo.get_order(o.order_id).status==O.EXPIRED
    assert s.payment.query(o.order_id)==P.CLOSED

@pytest.mark.parametrize('delta',[{'milk':-999999,'cup':-1},{'unknown':-1,'cup':-1}])
def test_D5_atomic_consumption(system,delta):
    before=stock(system)
    with pytest.raises(DrinkError):system.repo.apply_stock_changes(delta)
    assert stock(system)==before

def test_D6_D7_single_debit_and_stats(system):
    s=system;before=stock(s);o=paid(s);after=stock(s)
    for _ in range(5):s.orders.get_order(o.order_id)
    assert stock(s)==after
    needs=s.ingredient.consumption_of(o.recipe)
    assert all(before[k]-after[k]==needs.get(k,0) for k in before)
    s.clock.advance(5001);assert s.orders.get_order(o.order_id).status==O.COMPLETED
    c=s.orders.create_order(Recipe('jasmine'));s.orders.cancel_order(c.order_id)
    e=s.orders.create_order(Recipe('jasmine'));s.clock.advance(120000);s.orders.get_order(e.order_id)
    f=paid(s);s.machine.inject_fault(FaultCode.CUP_JAM);s.orders.get_order(f.order_id)
    s.orders.refund_order(f.order_id,'tester')
    stats=s.stats.summary();assert stats.order_count==1 and stats.revenue_fen==o.total_fen
    assert stats.top_combos[0].count==1

def test_D4_restock_capacity_race(system,monkeypatch):
    s=system;s.repo.apply_stock_changes({'milk':-100});original=s.repo.get_stock;bar=Barrier(2)
    def synchronized(mid):
        result=original(mid)
        if result.quantity==4900:
            # 没有加锁时两个线程会在这里会合、都读到 4900；加锁后第二个线程进不来，
            # 等待超时即说明补货已被串行化，继续执行即可
            try:bar.wait(timeout=2)
            except BrokenBarrierError:pass
        return result
    monkeypatch.setattr(s.repo,'get_stock',synchronized)
    def add(_):
        try:s.inventory.restock('milk',100,'tester')
        except DrinkError:pass
    with ThreadPoolExecutor(2) as pool:list(pool.map(add,range(2)))
    assert original('milk').quantity<=5000

def test_D4_consume_negative_does_not_increase_inventory(system):
    before=stock(system)
    try:system.inventory.consume({'milk':-1},'invalid')
    except DrinkError:pass
    assert stock(system)==before

def test_B4_low_milk(system):
    system.repo.apply_stock_changes({'milk':100-system.repo.get_stock('milk').quantity})
    availability={x.item.id:x.available for x in system.ingredient.get_menu().bases}
    assert availability=={'milk_tea':False,'jasmine':True,'latte':False,'lemon_soda':True}
    for base in ['milk_tea','latte']:error(ErrorCode.OUT_OF_STOCK,system.orders.create_order,Recipe(base))

def test_machine_clear_returns_fresh_busy_state(system):
    o=paid(system);system.clock.advance(5001)
    assert not system.machine.clear_fault().busy

def test_T2_success_during_expiry_close(system,monkeypatch):
    s=system;o=s.orders.create_order(Recipe('jasmine'));s.clock.advance(120000);close=s.payment.close
    def racing_close(oid):s.payment.simulate_success(oid);return close(oid)
    monkeypatch.setattr(s.payment,'close',racing_close)
    final=s.orders.get_order(o.order_id)
    assert not(final.status==O.EXPIRED and s.payment.query(o.order_id)==P.SUCCESS)
