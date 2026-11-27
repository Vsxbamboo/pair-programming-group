import base64
import json
import pytest
pytest.importorskip('cryptography')
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from contract.test_alipay import APP_PRIVATE_PEM, ALI_PUBLIC_B64, ALI_KEY, FakeAlipay
from drink.sales.payment_alipay import AlipaySandboxPayment
from drink.model import DrinkError, ErrorCode, PaymentStatus as P

ALL_REAL=True
OWNER='B 支付离线'

def payment(transport):return AlipaySandboxPayment('test',APP_PRIVATE_PEM,ALI_PUBLIC_B64,transport=transport)

def signed(body,method='query'):
    content=json.dumps(body)
    sig=base64.b64encode(ALI_KEY.sign(content.encode(),padding.PKCS1v15(),hashes.SHA256())).decode()
    return json.dumps({'alipay_trade_'+method+'_response':body,'sign':sig})

@pytest.mark.parametrize('status,expected',[('WAIT_BUYER_PAY',P.WAITING),('TRADE_SUCCESS',P.SUCCESS),('TRADE_FINISHED',P.SUCCESS),('TRADE_CLOSED',P.CLOSED)])
def test_query_known_states(impl,status,expected):
    p=payment(lambda *_:signed({'code':'10000','trade_status':status}))
    assert p.query('O')==expected

@pytest.mark.parametrize('status',['UNKNOWN',None])
def test_query_unknown_or_missing_state_not_waiting(impl,status):
    p=payment(lambda *_:signed({'code':'10000','trade_status':status}))
    with pytest.raises(DrinkError) as e:p.query('O')
    assert e.value.code==ErrorCode.PAYMENT_ERROR

@pytest.mark.parametrize('method',['query','close'])
@pytest.mark.parametrize('payload',['not json','{"alipay_trade_METHOD_response":'])
def test_malformed_gateway_is_payment_error(impl,method,payload):
    text=payload.replace('METHOD',method);p=payment(lambda *_:text)
    with pytest.raises(DrinkError) as e:getattr(p,method)('O')
    assert e.value.code==ErrorCode.PAYMENT_ERROR

@pytest.mark.parametrize('method',['query','close'])
def test_gateway_timeout(impl,method):
    def timeout(*_):raise TimeoutError('injected offline timeout')
    with pytest.raises(DrinkError) as e:getattr(payment(timeout),method)('O')
    assert e.value.code==ErrorCode.PAYMENT_ERROR

@pytest.mark.parametrize('method',['query','close'])
def test_trade_not_exist(impl,method):
    p=payment(lambda *_:signed({'code':'40004','sub_code':'ACQ.TRADE_NOT_EXIST'},method))
    # 交易不存在：查询按“等待付款”；关单视为已关闭（close 约定返回关闭后的实际状态）
    assert getattr(p,method)('O')==(P.WAITING if method=='query' else P.CLOSED)

@pytest.mark.parametrize('status',['WAIT_BUYER_PAY','TRADE_SUCCESS','TRADE_FINISHED','TRADE_CLOSED','UNKNOWN'])
def test_close_gateway_states(impl,status):
    gw=FakeAlipay();p=payment(gw);p.create('O',1200,'tea');gw.trades['O']['status']=status
    p.close('O')
    if status=='TRADE_SUCCESS':assert gw.trades['O']['status']==status
    # Other transitions here are responses of the offline fake, not a real-gateway claim.

def test_local_refund_then_query(impl):
    gw=FakeAlipay();p=payment(gw);p.create('O',1200,'tea');gw.scan_and_pay('O');p.refund('O',1200)
    calls=len(gw.calls);assert p.query('O')==P.REFUNDED and len(gw.calls)==calls
