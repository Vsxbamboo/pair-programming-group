import json
from pathlib import Path
import pytest
pytest.importorskip('hypothesis')
from hypothesis import find,settings,strategies as st
from hypothesis.errors import NoSuchExample
from drink.wiring import build
from drink.model import FakeClock,Recipe,DrinkError

ALL_REAL=True
OWNER='性质反例'

@pytest.mark.slow
def test_shrink_duplicate_id(system,impl):
    def collision(sequence):
        s=build(system.real,clock=FakeClock(),machine_job_ms=5000);ids=[]
        for action in sequence:
            try:
                if action=='new':
                    oid=s.orders.create_order(Recipe('jasmine')).order_id
                    if oid in ids:return True
                    ids.append(oid)
                elif action=='cancel' and ids:s.orders.cancel_order(ids[-1])
                elif action=='restart':
                    s.machine=type(s.machine)(s.machine.machine_id,s.clock,job_ms=5000)
                    s.orders=type(s.orders)(s.machine.machine_id,s.repo,s.ingredient,s.inventory,s.machine,s.payment,s.clock)
            except DrinkError:pass
        return False
    try:
        shortest=find(st.lists(st.sampled_from(['new','cancel','restart']),min_size=1,max_size=8),collision,settings=settings(max_examples=2000,deadline=None,database=None,derandomize=True))
    except NoSuchExample:
        return      # 2000 个序列内找不到撞号反例（BUG-05 修复后的预期）；不改写原有反例证据
    Path(f'docs/测试/2026-11-26-深入测试/minimized-{impl}.json').write_text(json.dumps({'counterexample':shortest,'note':'Hypothesis find shrunk result; clock held constant across simulated restart'},indent=2),encoding='utf8')
    assert not collision(shortest),shortest
