"""Finite bounded abstract model; no imports from production implementation."""
from collections import deque
from dataclasses import dataclass,replace

ACTIVE={'W','P','M'};TERMINAL={'C','X','E','R'}
@dataclass(frozen=True)
class State:
    orders:tuple=() # status, payment, expired, debited
    stock:int=3
    fault:bool=False
    job:int=-1
    jobstate:str=''

def edit(s,i,**kw):
    keys=['status','payment','expired','debited'];d=dict(zip(keys,s.orders[i]));d.update(kw)
    orders=list(s.orders);orders[i]=tuple(d[k] for k in keys);return replace(s,orders=tuple(orders))

def advance(s,i):
    status,pay,exp,debit=s.orders[i]
    if status=='W':
        if pay=='S':s=edit(s,i,status='P');status='P'
        elif pay=='C':return edit(s,i,status='X')
        elif exp:return edit(s,i,status='E',payment='C')
        else:return s
    if status=='P':
        if s.stock==0 or s.fault or (s.job>=0 and s.jobstate=='run'):return edit(s,i,status='F')
        s=edit(s,i,status='M',debited=True);s=replace(s,stock=s.stock-1,job=i,jobstate='run');status='M'
    if status=='M':
        if s.job!=i:return edit(s,i,status='F')
        if s.jobstate=='done':return edit(s,i,status='C')
        if s.jobstate=='fail':return edit(s,i,status='F')
    return s

def step(s,action):
    kind,i=action
    if kind=='new':
        if len(s.orders)>=3 or s.fault:return s
        for n in range(len(s.orders)):
            if s.orders[n][0] not in ACTIVE:continue
            s=advance(s,n)
            if s.orders[n][0] in {'P','M'}:return s
            if s.orders[n][0]=='W':s=edit(s,n,status='X',payment='C')
        if s.stock==0:return s
        return replace(s,orders=s.orders+(('W','W',False,False),))
    if kind=='tick':
        return replace(s,orders=tuple((a,b,True,d) for a,b,c,d in s.orders),jobstate='done' if s.jobstate=='run' else s.jobstate)
    if kind=='fault':return replace(s,fault=True,jobstate='fail' if s.jobstate=='run' else s.jobstate)
    if kind=='clear':return replace(s,fault=False)
    if kind=='restart':return replace(s,fault=False,job=-1,jobstate='')
    if kind=='restock':return replace(s,stock=min(3,s.stock+1))
    status,pay,exp,debit=s.orders[i]
    if kind=='pay' and pay=='W':return edit(s,i,payment='S')
    if kind=='close' and pay=='W':return edit(s,i,payment='C')
    if kind=='get':return advance(s,i)
    if kind=='cancel':
        s=advance(s,i)
        return edit(s,i,status='X',payment='C') if s.orders[i][0]=='W' else s
    if kind=='refund' and status=='F':return edit(s,i,status='R',payment='R')
    return s

def violations(old,new,action):
    result=[]
    if sum(o[0] in ACTIVE for o in new.orders)>1:result.append('I1')
    for i,(st,pay,exp,debit) in enumerate(new.orders):
        if i<len(old.orders):
            before=old.orders[i]
            if before[0] in TERMINAL and st!=before[0]:result.append('I2')
            if before[0]=='F' and st not in {'F','R'}:result.append('I2')
            if st=='R' and before[0] not in {'F','R'}:result.append('I4')
            if before[3] and not debit:result.append('I6')
        if st in {'P','M','C'} and pay!='S':result.append('I3')
        if st in {'X','E'} and pay not in {'W','C'}:result.append('I3')
        if st=='R' and pay!='R':result.append('I3')
        if st=='X' and pay=='S':result.append('I5')
        if debit and st not in {'M','C','F','R'}:result.append('I6')
        if pay=='S' and st in {'X','E','R'}:result.append('I9-safety')
    if not 0<=new.stock<=3:result.append('I7')
    # I8 bookkeeping is derived from completed orders, not an independent ledger.
    return result

def explore():
    initial=State();parents={initial:None};q=deque([initial]);edges=0;bad={}
    while q:
        s=q.popleft()
        actions=[(a,0) for a in ['new','tick','fault','clear','restart','restock']]+[(a,i) for i in range(len(s.orders)) for a in ['pay','close','get','cancel','refund']]
        for action in actions:
            nxt=step(s,action);edges+=1
            for inv in violations(s,nxt,action):bad.setdefault(inv,(s,action,nxt))
            if nxt not in parents:parents[nxt]=(s,action);q.append(nxt)
    return parents,edges,bad

def path_to(parents,s):
    path=[]
    while parents[s] is not None:s,a=parents[s];path.append(a)
    return list(reversed(path))
