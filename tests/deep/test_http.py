import json
import re
from pathlib import Path
import pytest
from drink.web.api import create_app
from drink.model import Recipe, FaultCode

ALL_REAL=True
OWNER='深入测试 HTTP'

@pytest.fixture
def client(system):
    return create_app(system).test_client()

def check_error(response):
    assert 400<=response.status_code<500, (response.status_code,response.get_data(as_text=True)[:150])
    data=response.get_json();assert isinstance(data,dict) and isinstance(data.get('error'),dict)
    assert {'code','message'} <= data['error'].keys()

@pytest.mark.parametrize('path',['/api/quotes','/api/orders','/api/admin/restock','/api/admin/orders/missing/refund','/api/dev/machine/faults','/api/admin/machine/clear-fault'])
@pytest.mark.parametrize('raw',['not-json','','null','[]','[1]','"text"','42'])
def test_F1_malformed_bodies(client,path,raw):
    check_error(client.post(path,data=raw,content_type='application/json'))

@pytest.mark.parametrize('quantity',[0,-1,True,1.5,'1','1e3',float('nan'),10**30,None])
def test_F2_F6_quantity(client,system,quantity):
    before=system.repo.list_stock();records=system.repo.list_restocks()
    check_error(client.post('/api/admin/restock',json={'material_id':'coconut','quantity':quantity,'operator':'tester'}))
    assert before==system.repo.list_stock() and records==system.repo.list_restocks()

@pytest.mark.parametrize('operator',['','   ',1,True,[],{},['a'],'x'*10000])
def test_F2_F6_operator(client,system,operator):
    before=system.repo.get_stock('coconut').quantity
    check_error(client.post('/api/admin/restock',json={'material_id':'coconut','quantity':1,'operator':operator}))
    assert system.repo.get_stock('coconut').quantity==before

@pytest.mark.parametrize('material',['unknown',[],{},True])
def test_F2_unknown_material(client,material):
    check_error(client.post('/api/admin/restock',json={'material_id':material,'quantity':1,'operator':'tester'}))

@pytest.mark.parametrize('field,value',[('size','XL'),('size','m'),('size',''),('size',1.5),('temperature','wrong'),('sugar',True),('addon_ids',['pearl','pearl']),('addon_ids',['unknown']),('base_id','unknown')])
def test_F3_recipe_validation(client,field,value):
    response=client.post('/api/quotes',json={'base_id':'milk_tea',field:value});check_error(response)
    assert response.json['error']['code'] in {'INVALID_ARGUMENT','INVALID_RECIPE'}

@pytest.mark.parametrize('oid',['missing','中文'])
def test_F4_unknown_order(client,oid):
    for suffix in ['', '/progress','/cancel']:
        method=client.post if suffix=='/cancel' else client.get
        check_error(method('/api/orders/'+oid+suffix))

def test_F5_every_route_wrong_method(system):
    app=create_app(system);client=app.test_client()
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith('/api/'):continue
        path=re.sub(r'<[^>]+>','missing',rule.rule)
        response=client.open(path,method='DELETE');assert response.status_code==405
        assert response.json['error']['code']=='INVALID_ARGUMENT'

@pytest.mark.parametrize('path',['/api/recommendations','/api/admin/restocks','/api/admin/orders'])
@pytest.mark.parametrize('limit',['-1','0','abc','1000000000000000000000000000000'])
def test_F7_limits_no_500(client,path,limit):
    response=client.get(path,query_string={'limit':limit})
    assert response.status_code<500
    if response.status_code==200:assert isinstance(response.json,list) and len(response.json)<=100
    else:check_error(response)

def test_F1_defaults_and_extra_fields(client):
    # Contract explicitly permits omitted option fields; extra fields are currently ignored.
    assert client.post('/api/quotes',json={'base_id':'milk_tea'}).status_code==200
    assert client.post('/api/quotes',json={'base_id':'milk_tea','extra':123}).status_code==200

def test_D1_integer_prices(client):
    r=client.post('/api/quotes',json={'base_id':'milk_tea','addon_ids':['pearl'],'size':'L'}).json
    assert r['total_fen']==1700==sum(x['price_fen'] for x in r['lines'])
    assert all(type(x['price_fen']) is int for x in r['lines'])

@pytest.mark.parametrize('payload',['<img src=x onerror=alert(1)>','<script>alert(1)</script>','"><b>x</b>'])
@pytest.mark.security
def test_D2_qr_no_markup(client,payload):
    response=client.get('/api/qr.svg',query_string={'text':payload})
    assert response.status_code==200
    text=response.get_data(as_text=True)
    assert '<script' not in text and '<img' not in text and '<b>' not in text

@pytest.mark.security
def test_D3_no_html_sinks(system):
    root=Path(__file__).resolve().parents[2]/'drink/web/static'
    findings=[]
    for path in root.rglob('*.js'):
        if re.search(r'innerHTML|insertAdjacentHTML|outerHTML|document\.write',path.read_text('utf8')):findings.append(path.name)
    assert not findings

def test_D10_no_demo(system):
    client=create_app(system,demo=False).test_client()
    assert client.get('/api/config').json['demo'] is False
    for path in ['/api/dev/payments/x/succeed','/api/dev/payments/x/close','/api/dev/machine/faults']:
        assert client.post(path,json={'code':'CUP_JAM'}).status_code==404

@pytest.mark.security
def test_D11_admin_has_no_auth(system):
    client=create_app(system).test_client()
    assert client.get('/admin').status_code==200
    assert client.get('/api/admin/stock').status_code==200
    # Observational test, not an assertion that LAN exposure is safe.

def test_F2_refund_operator_type(client,system):
    o=system.orders.create_order(Recipe('milk_tea'));system.payment.simulate_success(o.order_id)
    system.orders.get_order(o.order_id);system.machine.inject_fault(FaultCode.CUP_JAM);system.orders.get_order(o.order_id)
    check_error(client.post(f'/api/admin/orders/{o.order_id}/refund',json={'operator':123}))
