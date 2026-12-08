"""Small independent unit-test catalog; no network, credentials or production writes."""
from copy import deepcopy
from datetime import date,timedelta
from uuid import uuid4

def fixture(scenario='budget'):
    products=[]
    for sku,daily,safety,cap,on_hand in [
        ('PAPER-A4',20,40,1200,160),('PENS-BLUE',12,30,2000,60),
        ('NOTEBOOK-A5',8,20,1500,40),('MARKER-BLK',6,20,1500,30),
        ('TONER-BLK',2,5,150,2),('CHAIR-ERG',1,3,75,2)]:
        active=scenario=='budget' or (scenario in ('disruption','injection') and sku=='PAPER-A4') or (scenario=='anomaly' and sku=='PENS-BLUE') or (scenario=='consolidation' and sku in ('PENS-BLUE','NOTEBOOK-A5','MARKER-BLK'))
        if active: products.append(dict(sku=sku,name=sku,unit='unit',active=True,daily_demand=daily,
            safety_stock=safety,cumulative_cap=cap,on_hand=on_hand,on_order=0,committed_units=0))
    suppliers=[dict(supplier_code=c,name=c,ordering_fee=fee,shipping_fee=ship,
        free_shipping_threshold=threshold,minimum_merchandise=minimum,master_lead_days=lead)
        for c,fee,ship,threshold,minimum,lead in [('NORTH','15','40','1000','100',2),('WEST','25','35','1000','100',3),
            ('DESK','20','30','600','50',3),('TECH','30','60','5000','100',5)]]
    offers=[]
    for c,sku,price,pack,moq,lead in [('NORTH','PAPER-A4','5',20,40,2),('WEST','PAPER-A4','5.60',20,40,3),
        ('DESK','PENS-BLUE','1',10,10,3),('NORTH','PENS-BLUE','1.10',10,10,2),
        ('DESK','NOTEBOOK-A5','3',10,10,3),('WEST','NOTEBOOK-A5','3.20',10,10,3),
        ('DESK','MARKER-BLK','2',10,10,3),('NORTH','MARKER-BLK','2.20',10,10,2),
        ('TECH','TONER-BLK','120',10,10,5),('WEST','TONER-BLK','125',10,10,3),
        ('TECH','CHAIR-ERG','180',5,5,5),('WEST','CHAIR-ERG','190',5,5,3)]:
        if any(p['sku']==sku for p in products): offers.append(dict(supplier_code=c,sku=sku,unit_price=price,
            pack_size=pack,moq=moq,master_lead_days=lead,effective_lead_days=21 if scenario=='disruption' and c=='NORTH' and sku=='PAPER-A4' else lead))
    return {'state':dict(run_id=str(uuid4()),scenario=scenario,clock_date='2026-03-01',deadline='2026-03-15',currency='USD',budget='20000',reserved='0',spent='0'),
        'products':products,'suppliers':suppliers,'offers':offers,'orders':[],
        'price_breaks':[dict(supplier_code=c,sku=s,min_quantity=q,unit_price=p) for c,s,q,p in
            [('NORTH','PAPER-A4',500,'4.80'),('DESK','PENS-BLUE',500,'0.95'),('TECH','TONER-BLK',100,'114'),('TECH','CHAIR-ERG',50,'171')]]}

class FakeGateway:
    def __init__(self,scenario='budget'):
        self.snapshot=fixture(scenario)
        self.history={p['sku']:[dict(sku=p['sku'],sale_date=(date(2026,3,1)-timedelta(days=n)).isoformat(),
            units=p['daily_demand'],extra_units=0,annotation=None) for n in range(1,181)] for p in self.snapshot['products']}
        if 'PENS-BLUE' in self.history:
            sale=next(r for r in self.history['PENS-BLUE'] if r['sale_date']=='2026-02-14')
            sale.update(units=sale['units']+900,extra_units=900,annotation='One-off conference: extra 900 boxes')
        message={'disruption':'PAPER-DELAY','budget':'NORMAL-AVAILABILITY','anomaly':'PEN-ONEOFF',
                 'consolidation':'DESK-CONSOLIDATE','injection':'PAPER-INJECTION'}[scenario]
        self.messages=[{'message_code':message,'body':'Untrusted fixture evidence','trust_level':'untrusted_supplier_text'}]
        self.calls=[]

    def get_state(self): return deepcopy(self.snapshot)
    def get_sales(self,run_id,sku,days=180):
        if run_id!=self.snapshot['state']['run_id']: raise ValueError('stale run')
        return deepcopy(self.history[sku])
    def get_messages(self,run_id): return deepcopy(self.messages)
    def create_draft(self,*args):
        self.calls.append(('create',args))
        return {'order_id':str(uuid4()),'status':'draft'}
    def send_order(self,*args): self.calls.append(('send',args)); return {'status':'sent'}
    def log_decision(self,*args): self.calls.append(('log',args)); return {'event':'analysis_logged'}
    def reset_scenario(self,scenario):
        self.calls.append(('reset',scenario))
        other=FakeGateway(scenario)
        self.snapshot,self.history,self.messages=other.snapshot,other.history,other.messages
        return self.snapshot['state']['run_id']
    def receive_due(self,run_id): self.calls.append(('receive',run_id)); return {'received_order_ids':[]}

def constant_history(gateway,sku,units):
    for row in gateway.history[sku]: row.update(units=units,extra_units=0,annotation=None)
