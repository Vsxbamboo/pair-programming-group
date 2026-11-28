"""Full-budget stateful audit; collect findings so one defect cannot abort the campaign."""
import json
import os
from pathlib import Path
from collections import Counter
import pytest
hypothesis=pytest.importorskip('hypothesis')
from hypothesis import settings, strategies as st, HealthCheck
from hypothesis.stateful import RuleBasedStateMachine, rule, invariant, run_state_machine_as_test
from drink.wiring import build
from drink.model import FakeClock, Recipe, DrinkError, FaultCode, OrderStatus as O, PaymentStatus as P
from drink.model.serialize import to_jsonable

ALL_REAL=True
OWNER='性质测试'
DEST=Path('docs/测试/2026-11-26-深入测试')

class Audit(RuleBasedStateMachine):
    def __init__(self,real,report):
        super().__init__();self.report=report;self.trace=[];self.previous=[{},{}];self.debits=[Counter(),Counter()]
        self.systems=[build(clock=FakeClock(),machine_job_ms=5000),build(real,clock=FakeClock(),machine_job_ms=5000)]
        for n,s in enumerate(self.systems):
            original=s.inventory.consume
            def consume(c,oid,n=n,original=original):
                original(c,oid);self.debits[n][oid]+=1
            s.inventory.consume=consume

    def note(self,key,detail):
        self.report['violations'][key]=self.report['violations'].get(key,0)+1
        self.report['examples'].setdefault(key,{'trace':list(self.trace),'detail':str(detail)[:1200]})

    def act(self,kind,value):
        self.trace.append([kind,value]);self.report['operations']+=1;results=[]
        for s in self.systems:
            orders=s.repo.list_orders();oid=orders[value%len(orders)].order_id if orders else 'missing'
            try:
                if kind=='create':result=s.orders.create_order(Recipe(['jasmine','milk_tea','unknown'][value%3]))
                elif kind=='query':result=s.orders.get_order(oid)
                elif kind=='cancel':result=s.orders.cancel_order(oid)
                elif kind=='pay':result=s.payment.simulate_success(oid)
                elif kind=='close':result=s.payment.simulate_close(oid)
                elif kind=='advance':result=s.clock.advance(value)
                elif kind=='fault':result=s.machine.inject_fault(list(FaultCode)[value%4])
                elif kind=='clear':result=s.machine.clear_fault()
                elif kind=='restock':result=s.inventory.restock('milk',value,'tester')
                elif kind=='refund':result=s.orders.refund_order(oid,'tester' if value%2 else '')
                elif kind=='restart':
                    s.machine=type(s.machine)(s.machine.machine_id,s.clock,job_ms=5000)
                    s.orders=type(s.orders)(s.machine.machine_id,s.repo,s.ingredient,s.inventory,s.machine,s.payment,s.clock);result=None
                results.append(to_jsonable(result))
            except DrinkError as e:results.append({'error':e.code.value})
            except Exception as e:results.append({'exception':type(e).__name__});self.note('exception',repr(e))
        if results[0]!=results[1]:self.note('differential-return',results)

    @rule(kind=st.sampled_from(['create','query','cancel','pay','close','advance','fault','clear','restock','refund','restart']),value=st.integers(0,200000))
    def operation(self,kind,value):self.act(kind,value)

    @invariant()
    def checks(self):
        snapshots=[]
        for index,s in enumerate(self.systems):
            orders=s.repo.list_orders();levels=s.repo.list_stock();prev=self.previous[index]
            if sum(o.status.is_active for o in orders)>1:self.note('I1','multiple active')
            for o in orders:
                old=prev.get(o.order_id)
                if old in (O.COMPLETED,O.CANCELLED,O.EXPIRED,O.REFUNDED) and old!=o.status:self.note('I2',[old,o.status])
                if old==O.PRODUCTION_FAILED and o.status not in (old,O.REFUNDED):self.note('I2','failed escaped')
                payment=s.payment.query(o.order_id)
                if o.status in (O.PAID,O.MAKING,O.COMPLETED) and payment!=P.SUCCESS:self.note('I3','active paid state inconsistent')
                if o.status in (O.CANCELLED,O.EXPIRED) and payment not in (P.CLOSED,P.WAITING):self.note('I3','closed order with money')
                if o.status==O.REFUNDED and payment!=P.REFUNDED:self.note('I3','refund mismatch')
                if o.status==O.REFUNDED and old not in (O.PRODUCTION_FAILED,O.REFUNDED):self.note('I4','illegal refund origin')
                if o.status==O.CANCELLED and payment==P.SUCCESS:self.note('I5','paid then cancelled')
                if self.debits[index][o.order_id]>1:self.note('I6','duplicate debit / reused order id')
                if self.debits[index][o.order_id] and o.status not in (O.MAKING,O.COMPLETED,O.PRODUCTION_FAILED,O.REFUNDED):self.note('I6','debit with no making history')
                if payment==P.SUCCESS and o.status in (O.CANCELLED,O.EXPIRED,O.REFUNDED):self.note('I9','stranded successful payment')
                prev[o.order_id]=o.status
            if any(not 0<=x.quantity<=x.material.capacity for x in levels):self.note('I7','stock bounds')
            completed=[o for o in orders if o.status==O.COMPLETED];stats=s.stats.summary()
            if stats.order_count!=len(completed) or stats.revenue_fen!=sum(o.total_fen for o in completed):self.note('I8','accounting')
            snapshots.append({'orders':to_jsonable(orders),'stock':to_jsonable(levels),'stats':to_jsonable(stats)})
        if snapshots[0]!=snapshots[1]:self.note('differential-state','orders/stock/stats differ')

    def teardown(self):
        self.report['examples_run']+=1
        for s in self.systems:s.close()      # 关掉本例的 SQLite 连接，2000 个例子才不会耗尽句柄

@pytest.mark.slow
def test_2000_sequences_50_steps(system,impl):
    report={'examples_run':0,'operations':0,'violations':{},'examples':{},'real':sorted(system.real)}
    config=settings(max_examples=2000,stateful_step_count=50,deadline=None,database=None,derandomize=True,suppress_health_check=[HealthCheck.too_slow])
    run_state_machine_as_test(lambda:Audit(system.real,report),settings=config)
    DEST.mkdir(parents=True,exist_ok=True)
    (DEST/f'property-{impl}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    assert report['examples_run']>=2000
    assert not report['violations'],report['examples']

@pytest.mark.slow
def test_recipes_2000(system):
    from hypothesis import given
    from drink.model import Size, Sugar, Temperature
    from drink.model import seed
    @settings(max_examples=2000,deadline=None,database=None,derandomize=True)
    @given(st.sampled_from(['jasmine','milk_tea','latte','lemon_soda','unknown']),st.lists(st.sampled_from(['pearl','pudding','coconut','unknown']),max_size=4),st.sampled_from(list(Size)),st.sampled_from(list(Temperature)),st.sampled_from(list(Sugar)))
    def check(base,addons,size,temp,sugar):
        r=Recipe(base,tuple(addons),size,temp,sugar)
        valid=(base!='unknown' and len(set(addons))==len(addons) and len(addons)<=3 and 'unknown' not in addons and not(base=='lemon_soda' and temp==Temperature.HOT))
        if not valid:
            with pytest.raises(DrinkError):system.ingredient.quote(r)
            return
        q=system.ingredient.quote(r);assert q.total_fen==sum(x.price_fen for x in q.lines)
        assert type(q.total_fen) is int
        expected=Counter();factor=seed.SIZE_FACTOR[size]
        for k,v in system.repo.get_menu_item(base).consumption.items():expected[k]+=round(v*factor)
        expected['syrup']+=round(seed.SUGAR_SYRUP_ML[sugar]*factor);expected['ice']+=round(seed.ICE_G[temp]*factor);expected['cup']+=1
        for a in addons:expected.update(system.repo.get_menu_item(a).consumption)
        assert system.ingredient.consumption_of(r)=={k:v for k,v in expected.items() if v>0}
    check()
