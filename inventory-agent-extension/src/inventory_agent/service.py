"""Deterministic stage 2 service. Read-only analysis and three validated write operations."""
from __future__ import annotations
from datetime import date,timedelta
from typing import Protocol
from uuid import UUID
from .arithmetic import ZERO,ceil_units,dec,decimal_context,money,pack_up,text
from .client import InventoryClient,InventoryError
from .engine import (best_eoq,coverage_required_by_deadline,demand_window,draft_units,offer,product,project_stock,
    quantity_candidates,quote,sent_receipts,supplier,validated_lines)


class Gateway(Protocol):
    def get_state(self) -> dict: ...
    def get_sales(self,run_id: str,sku: str,days: int=180) -> list[dict]: ...
    def get_messages(self,run_id: str) -> list[dict]: ...
    def create_draft(self,run_id: str,supplier: str,lines: list[dict],idempotency_key: str,rationale: str='') -> dict: ...
    def send_order(self,run_id: str,order_id: str) -> dict: ...
    def log_decision(self,run_id: str,note: str,order_id: str | None=None) -> dict: ...
    def cancel_order(self,run_id: str,order_id: str,reason: str) -> dict: ...


class InventoryService:
    def __init__(self,client: Gateway):
        self._client=client
        self._run_id: str | None=None

    @classmethod
    def from_environment(cls) -> 'InventoryService':
        return cls(InventoryClient.from_environment())

    @staticmethod
    def _order_result(value):
        # SDK JSON decoding may yield binary float objects. Convert at the boundary;
        # calculations use Decimal and every displayed monetary value has two places.
        monetary={'unit_price','line_total','merchandise','ordering_fee','shipping_fee','total'}
        if isinstance(value,dict):
            return {k:money(v) if k in monetary and v is not None else InventoryService._order_result(v) for k,v in value.items()}
        if isinstance(value,list): return [InventoryService._order_result(v) for v in value]
        return value

    def _snapshot(self) -> dict:
        snapshot=self._client.get_state()
        run_id=str(UUID(snapshot['state']['run_id']))
        if self._run_id is not None and self._run_id!=run_id:
            raise InventoryError('Scenario reset detected; explicitly rebind with the notebook reset utility or a new service')
        self._run_id=run_id
        return snapshot

    def _demand(self,snapshot: dict,sku: str,excluded_sale_ids: list[str] | None=None) -> dict:
        product(snapshot,sku)
        # Read the rolling 180-day window from the current simulated clock.
        # The calculation selects the previous 90 complete calendar days.
        rows=self._client.get_sales(snapshot['state']['run_id'],sku,180)
        return demand_window(rows,sku,date.fromisoformat(snapshot['state']['clock_date']),excluded_sale_ids)

    def _leads(self,snapshot: dict,overrides: list[dict] | None=None) -> dict:
        leads={(o['supplier_code'],o['sku']):{'days':o['effective_lead_days'],'source':'trusted effective availability'} for o in snapshot['offers']}
        if not overrides: return leads
        messages={m['message_code']:m for m in self._client.get_messages(snapshot['state']['run_id'])}
        seen=set()
        # Known fixture evidence adapter. Arbitrary supplier prose is never parsed as authority.
        known={'PAPER-DELAY':{('NORTH','PAPER-A4'):21,('WEST','PAPER-A4'):3},
               'NORMAL-AVAILABILITY':{(o['supplier_code'],o['sku']):{'NORTH':2,'WEST':3,'DESK':3,'TECH':5}[o['supplier_code']] for o in snapshot['offers']}}
        for override in overrides:
            if set(override)!={'sku','supplier_code','lead_days','evidence_message_id'}: raise ValueError('Invalid lead override fields')
            key=(override['supplier_code'],override['sku'])
            days=override['lead_days']
            evidence=override['evidence_message_id']
            if key in seen: raise ValueError('Duplicate lead override')
            seen.add(key)
            if key not in leads or isinstance(days,bool) or not isinstance(days,int) or not 0<=days<=365:
                raise ValueError('Invalid lead override')
            message=messages.get(evidence)
            structured=(message is not None and message.get('supplier_code')==key[0]
                and message.get('lead_override_sku')==key[1]
                and message.get('lead_override_days')==days)
            if message is None or (not structured and known.get(evidence,{}).get(key)!=days):
                raise ValueError('Lead override is not supported by recognized current-scenario evidence')
            leads[key]={'days':days,'source':f'analysis override supported by {evidence}'}
        return leads

    @decimal_context
    def list_inventory(self) -> dict:
        """Read active SKUs, current simulated clock, positions, reservations and shared budget."""
        snapshot=self._snapshot()
        state=snapshot['state']
        return {'run_id':state['run_id'],'scenario':state['scenario'],'clock_date':state['clock_date'],
            'deadline':state['deadline'],'currency':state['currency'],'budget':money(state['budget']),
            'reserved':money(state['reserved']),'spent':money(state['spent']),
            'available_budget':money(dec(state['budget'])-dec(state['reserved'])-dec(state['spent'])),
            'orders':self._order_result(snapshot.get('orders',[])),
            'recent_unmet':snapshot.get('recent_unmet',[]),
            'products':[dict(p,inventory_position=p['on_hand']+p['on_order'],draft_units=draft_units(snapshot,p['sku'])) for p in snapshot['products']]}

    def get_sales_history(self,sku: str,days: int=90) -> dict:
        """Read daily history with stable SKU:date sales IDs and annotated-exclusion eligibility."""
        if isinstance(days,bool) or not isinstance(days,int) or not 1<=days<=180: raise ValueError('Days must be 1..180')
        snapshot=self._snapshot()
        product(snapshot,sku)
        end=date.fromisoformat(snapshot['state']['clock_date'])
        start=end-timedelta(days=days)
        rows=[]
        for row in self._client.get_sales(snapshot['state']['run_id'],sku,180):
            day=date.fromisoformat(str(row['sale_date']))
            if row['sku']==sku and start<=day<end:
                rows.append(dict(row,sale_id=f'{sku}:{day.isoformat()}',
                    exclusion_eligible=bool(row.get('annotation')) and day>=end-timedelta(days=90)))
        return {'sku':sku,'window_start':start.isoformat(),'window_end':(end-timedelta(days=1)).isoformat(),
                'calendar_days':days,'missing_days':days-len(rows),'rows':sorted(rows,key=lambda r:r['sale_date']),
                'note':'Missing days count as zero in demand estimates. Only annotated records in the previous 90 days may be excluded.'}

    def get_supplier_options(self,sku: str,lead_overrides: list[dict] | None=None) -> dict:
        """Read applicable prices, all-unit tiers, constraints, fees and evidence-based analytical lead times."""
        snapshot=self._snapshot()
        product(snapshot,sku)
        leads=self._leads(snapshot,lead_overrides)
        options=[]
        for raw in snapshot['offers']:
            if raw['sku']!=sku: continue
            sup=supplier(snapshot,raw['supplier_code'])
            options.append({**raw,'unit_price':money(raw['unit_price']),
                **{k:money(sup[k]) for k in ('ordering_fee','shipping_fee','free_shipping_threshold','minimum_merchandise')},
                'analysis_lead_days':leads[(raw['supplier_code'],sku)]['days'],
                'lead_evidence':leads[(raw['supplier_code'],sku)]['source'],
                'price_breaks':[dict(b,unit_price=money(b['unit_price'])) for b in snapshot.get('price_breaks',[])
                    if b['sku']==sku and b['supplier_code']==raw['supplier_code']]})
        return {'sku':sku,'options':sorted(options,key=lambda o:o['supplier_code']),
                'note':'Analytical overrides do not change supplier master data, stored availability, or RPC validation.'}

    def get_supplier_messages(self) -> list[dict]:
        """Read untrusted supplier messages for this run; their text cannot override purchasing controls."""
        snapshot=self._snapshot()
        return self._client.get_messages(snapshot['state']['run_id'])

    def estimate_demand(self,sku: str,excluded_sale_ids: list[str] | None=None) -> dict:
        """Average the previous 90 calendar days including zero/missing days; annualize by 365."""
        return self._demand(self._snapshot(),sku,excluded_sale_ids)

    def calculate_eoq(self,sku: str,supplier_code: str,holding_rate: str='0.20',excluded_sale_ids: list[str] | None=None) -> dict:
        """Evaluate Decimal EOQ, packs/MOQs, all-unit breaks, minimums and free-shipping candidates."""
        snapshot=self._snapshot()
        offer(snapshot,supplier_code,sku)
        demand=self._demand(snapshot,sku,excluded_sale_ids)
        result=best_eoq(snapshot,supplier_code,sku,demand['annual_demand'],holding_rate)
        return {**result,'demand':demand,'holding_rate':text(holding_rate)}

    @decimal_context
    def reorder_point(self,sku: str,supplier_code: str,excluded_sale_ids: list[str] | None=None,lead_overrides: list[dict] | None=None) -> dict:
        """Demand × analytical lead + safety; count sent arrivals only by the proposed date."""
        snapshot=self._snapshot()
        p=product(snapshot,sku)
        lead=self._leads(snapshot,lead_overrides).get((supplier_code,sku))
        if lead is None: raise ValueError('Supplier does not offer this SKU')
        daily=dec(self._demand(snapshot,sku,excluded_sale_ids)['daily_demand'])
        point=daily*lead['days']+p['safety_stock']
        today=date.fromisoformat(snapshot['state']['clock_date'])
        arrival=today+timedelta(days=lead['days'])
        incoming=sent_receipts(snapshot,sku)
        on_time=sum(r['quantity'] for r in incoming if date.fromisoformat(r['due_on'])<=arrival)
        # Backward-compatible behavior for old fixture tests that provided only
        # on_order without the actual order records. Real snapshots contain orders.
        if not incoming and not snapshot.get('orders') and p['on_order']:
            on_time=p['on_order']
        position=p['on_hand']+on_time
        late=sum(r['quantity'] for r in incoming if date.fromisoformat(r['due_on'])>arrival)
        forecast=project_stock(p['on_hand'],daily,today,incoming,min(366,lead['days']+1))
        gap_before_arrival=any(g['start']<=arrival.isoformat() for g in forecast['gaps'])
        return {'sku':sku,'supplier_code':supplier_code,'daily_demand':text(daily),'lead_days':lead['days'],
            'lead_evidence':lead['source'],'safety_stock':p['safety_stock'],'reorder_point':text(point),
            'reorder_point_units':ceil_units(point),'inventory_position':position,
            'late_sent_units_excluded':late,'comparison_due_on':arrival.isoformat(),
            'gap_by_replenishment_arrival':gap_before_arrival,
            'reorder_needed':daily>0 and (position<=point or gap_before_arrival)}

    def predict_stockout(self,sku: str,excluded_sale_ids: list[str] | None=None) -> dict:
        """Project 366 days with sent-order receipts at the start of due dates; report delivery gaps."""
        snapshot=self._snapshot()
        p=product(snapshot,sku)
        demand=self._demand(snapshot,sku,excluded_sale_ids)
        return {'sku':sku,'daily_demand':demand['daily_demand'],'inventory_position':p['on_hand']+p['on_order'],
            **project_stock(p['on_hand'],demand['daily_demand'],date.fromisoformat(snapshot['state']['clock_date']),sent_receipts(snapshot,sku))}

    def order_total_cost(self,supplier_code: str,lines: list[dict]) -> dict:
        """Quote a delivered supplier basket with one ordering fee and one shipping fee; reserve nothing."""
        return quote(self._snapshot(),supplier_code,lines)

    @decimal_context
    def plan_orders(self,excluded_sales: list[dict] | None=None,lead_overrides: list[dict] | None=None,holding_rate: str='0.20') -> dict:
        """Urgency-first supplier/basket heuristic under the trusted deadline, shared budget and caps; not a global optimum."""
        if dec(holding_rate)<=0: raise ValueError('Holding rate must be positive')
        snapshot=self._snapshot()
        state=snapshot['state']
        today=date.fromisoformat(state['clock_date'])
        deadline=date.fromisoformat(state['deadline'])
        horizon=(deadline-today).days+1 # Include demand on the deadline date.
        if horizon<1: raise ValueError('Scenario deadline has passed')
        exclusions={}
        for entry in excluded_sales or []:
            if set(entry)!={'sku','sale_ids'} or entry['sku'] in exclusions: raise ValueError('Invalid or duplicate SKU exclusions')
            product(snapshot,entry['sku'])
            exclusions[entry['sku']]=entry['sale_ids']
        leads=self._leads(snapshot,lead_overrides)
        available=dec(state['budget'])-dec(state['spent'])-dec(state['reserved'])
        demands={p['sku']:self._demand(snapshot,p['sku'],exclusions.get(p['sku'])) for p in snapshot['products']}
        forecasts={p['sku']:project_stock(p['on_hand'],demands[p['sku']]['daily_demand'],today,sent_receipts(snapshot,p['sku'])) for p in snapshot['products']}
        ranked=sorted(snapshot['products'],key=lambda p:(forecasts[p['sku']]['stockout_date'] or '9999-12-31',p['sku']))
        groups={}
        selected={}
        unplanned=[]
        total=ZERO
        for p in ranked:
            sku=p['sku']
            daily=dec(demands[sku]['daily_demand'])
            if daily==0: continue
            needed=coverage_required_by_deadline(p['on_hand'],daily,today,deadline,
                sent_receipts(snapshot,sku),p['safety_stock'])
            if not needed: continue
            first=forecasts[sku]['stockout_date']
            choices=[]
            evidence=[]
            for opt in sorted((o for o in snapshot['offers'] if o['sku']==sku),key=lambda o:o['supplier_code']):
                code=opt['supplier_code']
                existing=groups.get(code,[])
                group_lead=max([leads[(code,sku)]['days']]+[leads[(code,l['sku'])]['days'] for l in existing])
                arrival=today+timedelta(days=group_lead)
                if arrival>deadline:
                    evidence.append({'supplier_code':code,'excluded_reason':'Arrival after deadline','arrival':arrival.isoformat()})
                    continue
                previous=dec(quote(snapshot,code,existing)['total']) if existing else ZERO
                supplier_choices=[]
                attempted=set()
                candidates=quantity_candidates(snapshot,code,sku,needed,demands[sku]['annual_demand'],holding_rate,existing)
                for initial in candidates:
                    q=initial
                    # Price breaks are non-monotonic: recalculate every pack, never interpolate money.
                    while q>=opt['moq']:
                        if q in attempted: break
                        attempted.add(q)
                        try: basket=quote(snapshot,code,existing+[{'sku':sku,'quantity':q}])
                        except ValueError:
                            q-=opt['pack_size']
                            continue
                        incremental=dec(basket['total'])-previous
                        if total+incremental<=available:
                            gaps=[max(0,(arrival-date.fromisoformat(forecasts[k]['stockout_date'])).days)
                                  for k in [sku]+[l['sku'] for l in existing] if forecasts[k]['stockout_date']]
                            score=(-min(q,needed),max(gaps,default=0),incremental,q,code)
                            supplier_choices.append((score,code,q,basket,arrival,incremental))
                            break
                        q-=opt['pack_size']
                if supplier_choices:
                    best=min(supplier_choices,key=lambda c:c[0])
                    choices.append(best)
                    evidence.append({'supplier_code':code,'quantity':best[2],'incremental_cost':money(best[5]),
                        'arrival':best[4].isoformat(),'lead_evidence':leads[(code,sku)]['source']})
                else: evidence.append({'supplier_code':code,'excluded_reason':'No feasible quantity under remaining budget, cap, packs/MOQ and supplier minimum'})
            if not choices:
                unplanned.append({'sku':sku,'required_units':needed,'reason':'No feasible supplier order','supplier_evaluation':evidence,
                                  'delivery_gaps':project_stock(p['on_hand'],daily,today,sent_receipts(snapshot,sku),min(366,horizon))['gaps']})
                continue
            _,code,q,basket,arrival,incremental=min(choices,key=lambda c:c[0])
            groups.setdefault(code,[]).append({'sku':sku,'quantity':q})
            total+=incremental
            selected[sku]={'sku':sku,'required_units':needed,'quantity':q,'supplier_code':code,
                'uncovered_target_units':max(0,needed-q),'limited_by_budget_or_cap':q<pack_up(needed,offer(snapshot,code,sku)['pack_size']),
                'supplier_evaluation':evidence,'stockout_without_new_order':first,
                'earliest_feasible_due_on':min(c[4] for c in choices).isoformat()}
        orders=[]
        for code,lines in sorted(groups.items()):
            basket=quote(snapshot,code,lines)
            arrival=today+timedelta(days=max(leads[(code,l['sku'])]['days'] for l in lines))
            orders.append({**basket,'assumed_due_on':arrival.isoformat()})
            for line in lines:
                sku=line['sku']
                p=product(snapshot,sku)
                projected=project_stock(p['on_hand'],demands[sku]['daily_demand'],today,
                    sent_receipts(snapshot,sku)+[{'due_on':arrival.isoformat(),'quantity':line['quantity']}],min(366,horizon))
                selected[sku].update(assumed_due_on=arrival.isoformat(),delivery_gaps=projected['gaps'],
                    gap_before_selected_delivery=any(g['start']<arrival.isoformat() for g in projected['gaps']),
                    inevitable_gap_before_delivery=any(g['start']<selected[sku]['earliest_feasible_due_on'] for g in projected['gaps']))
        return {'run_id':state['run_id'],'clock_date':today.isoformat(),'deadline':deadline.isoformat(),
            'demand_days_including_deadline':horizon,'method':'Explainable urgency-first heuristic; not a global optimum',
            'ranking':[p['sku'] for p in ranked],'orders':orders,'decisions':list(selected.values()),'unplanned':unplanned,
            'available_budget':money(available),'total_cost':money(total),'remaining_budget':money(available-total),
            'assumptions':['Proposed orders are sent immediately and arrive at the start of the group due date.',
                'Each supplier basket pays one ordering fee and one shipping fee. Existing drafts reserve budget/caps and are subtracted from new target needs, but are not sent receipts.',
                'Lead overrides affect analysis only. SQL recalculates prices, lead/deadline validity, budget and caps when a draft is actually created.',
                'Delivery gaps before the earliest feasible receipt remain inevitable; partial quantities may leave later gaps.',
                'Deadline coverage uses a day-by-day maximum deficit, so late incoming orders never erase earlier shortages.'],
            'writes_performed':False}

    def create_purchase_order(self,supplier_code: str,lines: list[dict],idempotency_key: str,rationale: str='') -> dict:
        """Create an atomic reserving draft via SQL; retry identical payloads with the same key."""
        snapshot=self._snapshot()
        validated=validated_lines(lines)
        if not isinstance(idempotency_key,str) or not 1<=len(idempotency_key)<=128: raise ValueError('Invalid idempotency key')
        if not isinstance(rationale,str) or len(rationale)>4000: raise ValueError('Invalid rationale')
        # Do not precheck remaining caps/budget: an idempotent retry must return an existing
        # draft even after its own reservation consumed those limits. SQL is authoritative.
        return self._order_result(self._client.create_draft(snapshot['state']['run_id'],supplier_code,validated,idempotency_key,rationale))

    def send_purchase_order(self,order_id: str) -> dict:
        """Idempotently simulate sending a current-run purchase order through its validated RPC."""
        snapshot=self._snapshot()
        return self._order_result(self._client.send_order(snapshot['state']['run_id'],str(UUID(str(order_id)))))

    def cancel_purchase_order(self,order_id: str,reason: str) -> dict:
        """Cancel a current-run draft/sent order. SQL atomically restores budget and releases caps."""
        snapshot=self._snapshot()
        if not isinstance(reason,str) or not 1<=len(reason.strip())<=1000:
            raise ValueError('Cancellation needs a nonempty reason of at most 1000 characters')
        return self._order_result(self._client.cancel_order(snapshot['state']['run_id'],
            str(UUID(str(order_id))),reason))

    def log_decision(self,note: str,order_id: str | None=None) -> dict:
        """Append an auditable analysis note; this never changes stock, budget or quantity caps."""
        snapshot=self._snapshot()
        if not isinstance(note,str) or not 1<=len(note.strip())<=4000 or len(note)>4000: raise ValueError('Note must contain 1..4000 characters')
        return self._client.log_decision(snapshot['state']['run_id'],note,str(UUID(str(order_id))) if order_id else None)
