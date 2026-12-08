"""Offline acceptance checks for the PURE demand/coverage/services; no model or database calls.

This diagnostic intentionally loads only the arithmetic and service source under a
standalone module namespace, so the local checker can run without paid/model deps.
The full pytest suite requires the pinned dependencies and a disposable Postgres DB.
"""
from pathlib import Path
import importlib.util,sys,types
from datetime import date
ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'src/inventory_agent'
pkg=types.ModuleType('inventory_agent');pkg.__path__=[str(SRC)];sys.modules['inventory_agent']=pkg

def load(name,filename):
    spec=importlib.util.spec_from_file_location(name,str(filename))
    module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module
    spec.loader.exec_module(module)
    return module
arith=load('inventory_agent.arithmetic',SRC/'arithmetic.py')
engine=load('inventory_agent.engine',SRC/'engine.py')
client=types.ModuleType('inventory_agent.client')
class InventoryError(RuntimeError): pass
client.InventoryError=InventoryError
client.InventoryClient=type('InventoryClient',(),{})
sys.modules['inventory_agent.client']=client
service=load('inventory_agent.service',SRC/'service.py')
support=load('support',ROOT/'tests/support.py')

def check():
    g=support.FakeGateway('disruption')
    svc=service.InventoryService(g)
    default=svc.plan_orders()
    print('BASELINE disruption plan:',[(x['supplier_code'],[l['quantity'] for l in x['lines']],x['total']) for x in default['orders']])
    paper=g.snapshot['products'][0]
    paper.update(on_hand=80,on_order=200)
    g.snapshot['orders']=[dict(status='sent',due_on='2026-03-12',lines=[dict(sku='PAPER-A4',quantity=200)])]
    r=svc.reorder_point('PAPER-A4','WEST')
    assert r['reorder_needed'] and r['inventory_position']==80 and r['late_sent_units_excluded']==200,r
    print('LATE RECEIPT: OK',r['comparison_due_on'],r['inventory_position'])
    paper['on_hand']=160
    g.snapshot['state']['spent']='19700'
    plan=svc.plan_orders()
    print('LATE RECEIPT + $300 PLAN:',plan['orders'],plan['unplanned'],plan['decisions'])
    assert plan['decisions'] or plan['unplanned']
    if plan['decisions']:
        assert any(d['uncovered_target_units']>0 for d in plan['decisions'])
    paper['on_hand']=160
    g.snapshot['state']['spent']='0'
    g.snapshot['orders'][0]['due_on']='2026-03-20'
    plan2=svc.plan_orders()
    assert plan2['decisions'][0]['required_units']>=180
    print('BEYOND DEADLINE:',plan2['decisions'][0]['required_units'])
    return True
if __name__=='__main__':
    print('OFFLINE EXTENSION CHECKS:', 'PASS' if check() else 'FAIL')
