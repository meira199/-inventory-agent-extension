"""Pure inventory calculations. Inputs are trusted snapshots, never model-owned catalog data."""
from __future__ import annotations
from datetime import date,timedelta
from decimal import Decimal
from .arithmetic import ZERO,ceil_units,dec,decimal_context,eoq,money,pack_down,pack_up,positive_int,text

WINDOW=90

def product(snapshot: dict,sku: str) -> dict:
    found=next((p for p in snapshot['products'] if p['sku']==sku and p.get('active',True)),None)
    if found is None: raise ValueError('SKU is not active in this scenario')
    return found

def supplier(snapshot: dict,code: str) -> dict:
    found=next((s for s in snapshot['suppliers'] if s['supplier_code']==code),None)
    if found is None: raise ValueError('Unknown supplier')
    return found

def offer(snapshot: dict,code: str,sku: str) -> dict:
    product(snapshot,sku)
    supplier(snapshot,code)
    found=next((o for o in snapshot['offers'] if o['supplier_code']==code and o['sku']==sku),None)
    if found is None: raise ValueError('Supplier does not offer this SKU')
    return found

def price_for(snapshot: dict,code: str,sku: str,quantity: int) -> Decimal:
    base=offer(snapshot,code,sku)
    tiers=[b for b in snapshot.get('price_breaks',[]) if b['supplier_code']==code and b['sku']==sku and b['min_quantity']<=quantity]
    return dec(max(tiers,key=lambda b:b['min_quantity'])['unit_price'] if tiers else base['unit_price'])

def validated_lines(lines: list[dict]) -> list[dict]:
    if not isinstance(lines,list) or not 1<=len(lines)<=12: raise ValueError('Provide 1..12 lines')
    result=[]
    for line in lines:
        if not isinstance(line,dict) or set(line)!={'sku','quantity'} or not isinstance(line['sku'],str):
            raise ValueError('Each line must contain only sku and quantity')
        result.append({'sku':line['sku'],'quantity':positive_int(line['quantity'])})
    if len({line['sku'] for line in result})!=len(result): raise ValueError('Duplicate SKU lines')
    return sorted(result,key=lambda line:line['sku'])

@decimal_context
def quote(snapshot: dict,code: str,lines: list[dict]) -> dict:
    sup=supplier(snapshot,code)
    calculated=[]
    merchandise=ZERO
    for line in validated_lines(lines):
        sku,q=line['sku'],line['quantity']
        p=product(snapshot,sku)
        o=offer(snapshot,code,sku)
        if q<o['moq'] or q%o['pack_size']: raise ValueError('Invalid pack size or MOQ')
        if q+int(p.get('committed_units',0))>p['cumulative_cap']: raise ValueError('Cumulative SKU cap exceeded')
        price=price_for(snapshot,code,sku,q)
        total=price*q
        merchandise+=total
        calculated.append({'sku':sku,'quantity':q,'unit_price':money(price),'line_total':money(total)})
    if merchandise<dec(sup['minimum_merchandise']): raise ValueError('Supplier minimum merchandise not met')
    shipping=ZERO if merchandise>=dec(sup['free_shipping_threshold']) else dec(sup['shipping_fee'])
    fee=dec(sup['ordering_fee'])
    return {'supplier_code':code,'lines':calculated,'merchandise':money(merchandise),
        'ordering_fee':money(fee),'shipping_fee':money(shipping),'total':money(merchandise+fee+shipping),
        'currency':'USD','reservation_created':False}

@decimal_context
def demand_window(rows: list[dict],sku: str,as_of: date,excluded_sale_ids: list[str] | None=None) -> dict:
    start=as_of-timedelta(days=WINDOW)
    requested=excluded_sale_ids or []
    if len(set(requested))!=len(requested): raise ValueError('Duplicate excluded sales IDs')
    by_date={}
    for raw in rows:
        if raw['sku']!=sku: continue
        day=date.fromisoformat(str(raw['sale_date']))
        if not start<=day<as_of: continue
        if day in by_date: raise ValueError('Duplicate daily aggregate')
        units=raw['units']
        if isinstance(units,bool) or not isinstance(units,int) or units<0: raise ValueError('Invalid sales units')
        row=dict(raw,sale_id=f'{sku}:{day.isoformat()}')
        by_date[day]=row
    eligible={r['sale_id']:r for r in by_date.values() if isinstance(r.get('annotation'),str) and r['annotation'].strip()}
    if not set(requested)<=eligible.keys():
        raise ValueError('Exclusions must be annotated in-window sales IDs for this SKU')
    total=sum(r['units'] for r in by_date.values() if r['sale_id'] not in requested)
    daily=Decimal(total)/WINDOW
    return {'sku':sku,'window_start':start.isoformat(),'window_end':(as_of-timedelta(days=1)).isoformat(),
        'calendar_days':WINDOW,'recorded_days':len(by_date),'missing_days':WINDOW-len(by_date),
        'units':total,'daily_demand':text(daily),'annual_demand':text(daily*365),
        'excluded_sale_ids':list(requested),'excluded_units':sum(eligible[x]['units'] for x in requested),
        'ordinary_units_removed':sum(eligible[x]['units']-eligible[x].get('extra_units',0) for x in requested),
        'exclusion_note':'An excluded daily aggregate removes ordinary sales too. Missing, zero and excluded days remain in the 90-day denominator.'}

@decimal_context
def project_stock(on_hand: int,daily_demand,as_of: date,receipts: list[dict],days: int=366) -> dict:
    daily=dec(daily_demand)
    if daily<0 or on_hand<0 or not 1<=days<=366: raise ValueError('Invalid stock projection inputs')
    schedule={}
    for receipt in receipts:
        due=max(as_of,date.fromisoformat(str(receipt['due_on'])))
        schedule[due]=schedule.get(due,0)+positive_int(receipt['quantity'])
    balance=Decimal(on_hand)
    first=None
    gaps=[]
    gap=None
    for offset in range(days):
        day=as_of+timedelta(days=offset)
        balance+=schedule.get(day,0) # Receipts apply at START of due date, before demand.
        unmet=max(ZERO,daily-balance)
        if unmet:
            if first is None: first=day
            if gap is None: gap={'start':day.isoformat(),'end':day.isoformat(),'unmet_units':ZERO}
            gap['end']=day.isoformat()
            gap['unmet_units']+=unmet
        elif gap is not None:
            gaps.append(gap)
            gap=None
        balance=max(ZERO,balance-daily) # Lost sales, not backorders; matches stage 1 clock semantics.
    if gap is not None: gaps.append(gap)
    return {'stockout_date':first.isoformat() if first else None,'days_until_stockout':(first-as_of).days if first else None,
        'projection_days':days,'ending_on_hand':text(balance),
        'gaps':[dict(g,unmet_units=text(g['unmet_units'])) for g in gaps],
        'receipt_assumption':'Sent, unreceived orders arrive at the start of their due dates; overdue receipts are projected today. Receipts remain simulated until explicitly received.'}

@decimal_context
def coverage_required_by_deadline(on_hand: int,daily_demand,as_of: date,deadline: date,
                                  receipts: list[dict],safety_stock: int=0) -> int:
    """Minimum immediately-arriving units to cover EVERY dated demand/safety target.

    Existing sent receipts contribute only on/after their real arrival dates.
    Negative hypothetical balance is retained to expose lost sales before a late receipt;
    this is a planning target, not a promise a new order can arrive immediately.
    """
    daily=dec(daily_demand)
    schedule={}
    for receipt in receipts:
        due=date.fromisoformat(str(receipt['due_on']))
        if due<=deadline:
            effective=max(as_of,due)
            schedule[effective]=schedule.get(effective,0)+positive_int(receipt['quantity'])
    balance=dec(on_hand)
    largest=ZERO
    for offset in range(max(0,(deadline-as_of).days+1)):
        day=as_of+timedelta(days=offset)
        balance+=schedule.get(day,0)
        balance-=daily
        largest=max(largest,dec(safety_stock)-balance)
    return ceil_units(max(ZERO,largest))

def sent_receipts(snapshot: dict,sku: str) -> list[dict]:
    return [{'due_on':o['due_on'],'quantity':line['quantity']} for o in snapshot.get('orders',[])
        if o['status']=='sent' and o.get('due_on') for line in o['lines'] if line['sku']==sku]

def draft_units(snapshot: dict,sku: str) -> int:
    return sum(l['quantity'] for o in snapshot.get('orders',[]) if o['status']=='draft' for l in o['lines'] if l['sku']==sku)

@decimal_context
def quantity_candidates(snapshot: dict,code: str,sku: str,target,annual_demand,holding_rate,
                        other_lines: list[dict] | None=None) -> list[int]:
    """Feasible candidate set: MOQ, rounded target/EOQ, all-unit tiers, minimums and free shipping."""
    o=offer(snapshot,code,sku)
    p=product(snapshot,sku)
    sup=supplier(snapshot,code)
    pack=o['pack_size']
    cap=pack_down(p['cumulative_cap']-int(p.get('committed_units',0)),pack)
    if cap<o['moq']: return []
    other_merch=sum((price_for(snapshot,code,l['sku'],l['quantity'])*l['quantity'] for l in other_lines or []),ZERO)
    tiers=[b for b in snapshot.get('price_breaks',[]) if b['supplier_code']==code and b['sku']==sku]
    prices={dec(o['unit_price']),*(dec(b['unit_price']) for b in tiers)}
    raw={o['moq'],pack_up(target,pack),cap}
    for b in tiers: raw.add(pack_up(b['min_quantity'],pack))
    for price in prices:
        if price<=0: continue
        for fee in (dec(sup['ordering_fee']),dec(sup['ordering_fee'])+dec(sup['shipping_fee'])):
            root=eoq(annual_demand,fee,price*dec(holding_rate))
            raw.update((pack_down(root,pack),pack_up(root,pack)))
        for threshold in ('free_shipping_threshold','minimum_merchandise'):
            raw.add(pack_up(max(ZERO,dec(sup[threshold])-other_merch)/price,pack))
    return sorted(q for q in raw if o['moq']<=q<=cap)

@decimal_context
def best_eoq(snapshot: dict,code: str,sku: str,annual_demand,holding_rate) -> dict:
    d,rate=dec(annual_demand),dec(holding_rate)
    if rate<=0: raise ValueError('Holding rate must be positive')
    if d==0: return {'sku':sku,'supplier_code':code,'quantity':0,'raw_eoq':'0','annual_cost':'0.00','candidates':[]}
    o=offer(snapshot,code,sku)
    sup=supplier(snapshot,code)
    candidates=[]
    for q in quantity_candidates(snapshot,code,sku,0,d,rate):
        try: basket=quote(snapshot,code,[{'sku':sku,'quantity':q}])
        except ValueError: continue
        price=dec(basket['lines'][0]['unit_price'])
        h=price*rate
        fees=dec(basket['ordering_fee'])+dec(basket['shipping_fee'])
        cost=d*price+(d/q)*fees+(Decimal(q)/2)*h
        candidates.append({'quantity':q,'unit_price':money(price),'holding_cost_per_unit_year':money(h),
            'raw_eoq':text(eoq(d,fees,h)),'annual_cost':money(cost),'delivered_order_cost':basket['total'],'_score':cost})
    if not candidates: return {'sku':sku,'supplier_code':code,'quantity':0,'raw_eoq':None,'annual_cost':None,'candidates':[],
                               'reason':'No feasible quantity under remaining cap and supplier minimum'}
    best=min(candidates,key=lambda c:(c['_score'],c['quantity']))
    cleaned=[{k:v for k,v in c.items() if k!='_score'} for c in candidates]
    return {'sku':sku,'supplier_code':code,**{k:v for k,v in best.items() if k!='_score'},'candidates':cleaned,
        'method':'Candidate evaluation of annual purchase + ordering/shipping + average cycle holding cost; all-unit pricing and pack constraints apply.'}
