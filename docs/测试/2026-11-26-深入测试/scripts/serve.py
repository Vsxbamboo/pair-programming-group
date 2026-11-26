"""Isolated browser server; seed override stays inside this process."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[4]))
from drink.model import seed
from drink.wiring import build, COMPONENTS
from drink.web.api import create_app
p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=3101);p.add_argument('--low-milk',action='store_true');p.add_argument('--no-demo',action='store_true');p.add_argument('--real',default='inventory,stats,machine');p.add_argument('--db');args=p.parse_args()
if args.low_milk:seed.INITIAL_STOCK['milk']=100
real=set(COMPONENTS) if args.real=='all' else set(filter(None,args.real.split(',')))
db=Path(args.db) if args.db else Path('data')/f'deep-browser-{args.port}.db'
db.parent.mkdir(parents=True,exist_ok=True)
app=create_app(build(real,db_path=str(db)),demo=not args.no_demo)
app.run(host='127.0.0.1',port=args.port,threaded=True)
