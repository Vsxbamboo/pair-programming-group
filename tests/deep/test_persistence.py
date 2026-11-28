"""D8/D9：重开数据库后数据不丢；数据库损坏时明确报错。参考仓储与正式仓储都是 SQLite，各跑一遍。"""
import os
import sqlite3
from pathlib import Path
import pytest
from drink.model import seed, DrinkError
from helpers import make_order

ALL_REAL=True
OWNER='D 数据结构'

def reopen(s):
    repo=type(s.repo)(s.repo.db_path)
    repo.initialize(seed.MATERIALS,seed.MENU_ITEMS,seed.INITIAL_STOCK)
    return repo

def test_D8_reopen_keeps_order_stock_log(system,impl):
    # 参考仓储和正式仓储都用 SQLite 文件，重开后数据必须都在
    r=system.repo;r.save_order(make_order());r.apply_stock_changes({'milk':-1})
    r.add_restock('coconut',1,'tester',system.clock.now_ms())
    fresh=reopen(system)
    assert fresh.get_order('O1')==make_order()
    assert fresh.get_stock('milk').quantity==4999
    assert fresh.list_restocks()==r.list_restocks()

@pytest.mark.parametrize('corruption',['drop_table','invalid_stock','bad_file','readonly'])
def test_D9_corruption_explicit_error_or_no_data_loss(system,impl,corruption):
    repo=system.repo;repo.save_order(make_order());path=Path(repo.db_path)
    if corruption=='drop_table':
        with sqlite3.connect(path) as db:db.execute('DROP TABLE stock')
    elif corruption=='invalid_stock':
        with sqlite3.connect(path) as db:
            db.execute('PRAGMA ignore_check_constraints=ON');db.execute("UPDATE stock SET quantity=-1 WHERE material_id='milk'")
    elif corruption=='bad_file':path.write_bytes(b'not a SQLite database')
    else:os.chmod(path,0o444)
    try:
        try:
            fresh=reopen(system)
            assert fresh.get_order('O1')==make_order(), 'must not silently reset existing orders'
            assert all(x.quantity>=0 for x in fresh.list_stock()), 'must reject invalid persisted stock'
        except NotImplementedError:raise
        except (sqlite3.DatabaseError,OSError,DrinkError) as e:assert str(e)
    finally:
        if path.exists():os.chmod(path,0o666)
