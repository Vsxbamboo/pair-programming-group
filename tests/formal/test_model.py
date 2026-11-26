import json,time
from pathlib import Path
import pytest
from formal.model import State,step,explore,path_to
from drink.wiring import build
from drink.model import FakeClock,Recipe,DrinkError,FaultCode

ALL_REAL=True
OWNER='形式化测试'
DEST=Path('docs/测试/2026-11-26-深入测试')

def replay(real,path):
    s=build(real,clock=FakeClock(),machine_job_ms=5000);s.repo.apply_stock_changes({'cup':3-s.repo.get_stock('cup').quantity})
    ids=[];model=State()
    names={'AWAITING_PAYMENT':'W','PAID':'P','MAKING':'M','COMPLETED':'C','CANCELLED':'X','EXPIRED':'E','PRODUCTION_FAILED':'F','REFUNDED':'R'}
    for a in path:
        kind,i=a;model=step(model,a)
        try:
            if kind=='new':ids.append(s.orders.create_order(Recipe('jasmine')).order_id)
            elif kind=='tick':s.clock.advance(120000)
            elif kind=='fault':s.machine.inject_fault(FaultCode.CUP_JAM)
            elif kind=='clear':s.machine.clear_fault()
            elif kind=='restart':
                s.machine=type(s.machine)(s.machine.machine_id,s.clock,job_ms=5000)
                s.orders=type(s.orders)(s.machine.machine_id,s.repo,s.ingredient,s.inventory,s.machine,s.payment,s.clock)
            elif kind=='restock':
                if s.repo.get_stock('cup').quantity<3:s.inventory.restock('cup',1,'tester')
            elif kind=='pay':s.payment.simulate_success(ids[i])
            elif kind=='close':s.payment.simulate_close(ids[i])
            elif kind=='get':s.orders.get_order(ids[i])
            elif kind=='cancel':s.orders.cancel_order(ids[i])
            elif kind=='refund':s.orders.refund_order(ids[i],'tester')
        except DrinkError:pass
        actual=[names[s.repo.get_order(oid).status.value] for oid in ids]
        expected=[o[0] for o in model.orders]
        if actual!=expected or len(set(ids))!=len(ids) or s.repo.get_stock('cup').quantity!=model.stock:
            return {'path':path,'at':a,'expected':expected,'actual':actual,'unique_ids':len(set(ids)),'orders':len(ids)}
    return None

@pytest.mark.slow
def test_bounded_model_and_replay(system,impl):
    start=time.perf_counter();parents,edges,bad=explore();states=list(parents)
    # All shortest paths of <= 4 actions, plus deterministic evenly spread states.
    chosen=[s for s in states if len(path_to(parents,s))<=4]
    chosen+=states[::max(1,len(states)//500)]
    recovery_failures=[]
    for state in states:
        for i,o in enumerate(state.orders):
            if o[1]!='S':continue
            recovered=state
            for a in [('clear',0),('get',i),('tick',0),('get',i),('refund',i)]:recovered=step(recovered,a)
            if recovered.orders[i][0] not in {'C','R'}:recovery_failures.append([path_to(parents,state),i])
    mismatches=[]
    for state in chosen:
        r=replay(system.real,path_to(parents,state))
        if r:mismatches.append(r)
    report={'states':len(parents),'edges':edges,'seconds':time.perf_counter()-start,'invariant_failures':list(bad),'replays':len(chosen),'mismatch_count':len(mismatches),'shortest_mismatch':min(mismatches,key=lambda x:len(x['path'])) if mismatches else None,'real':sorted(system.real),'limits':{'orders':3,'stock':3,'time':'120s tick; per-order expired flag'},'I8':'derived accounting only; checked independently against implementation in property test','I9':'safety only; no unconditional liveness claim without fair polling/working machine'}
    report['recoverability_failures']=len(recovery_failures)
    report['recoverability_scope']='For every successful-payment state, clear/get/tick/get/refund reaches completed or refunded; existential recovery, not universal liveness.'
    DEST.mkdir(parents=True,exist_ok=True);(DEST/f'formal-{impl}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    assert not bad
    assert not recovery_failures
    assert not mismatches,report['shortest_mismatch']
