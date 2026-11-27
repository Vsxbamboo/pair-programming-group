"""Isolated test server: payment timeout shortened inside this process only."""
import sys
sys.path.insert(0, r'C:\E\projects\pair-programming-group')
from drink.model import seed
seed.PAYMENT_TIMEOUT_MS = 10_000
from drink.wiring import build
from drink.web.api import create_app
app = create_app(build({'inventory', 'stats', 'machine'}), demo=True)
app.run(host='127.0.0.1', port=3105, threaded=True)
