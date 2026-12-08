from copy import deepcopy
from datetime import date
from decimal import Decimal,localcontext
import json
import unittest
from unittest.mock import Mock
from uuid import uuid4
from pydantic import ValidationError
from langchain_core.tools import StructuredTool
from inventory_agent import InventoryService
from inventory_agent.arithmetic import dec,eoq,money,pack_down,pack_up
from inventory_agent.client import InventoryError
from inventory_agent.engine import best_eoq,demand_window,project_stock,quantity_candidates,quote
from inventory_agent.notebook import receive_due,reset_scenario
from inventory_agent.tools import model_tools,dispatch
from support import FakeGateway,constant_history,fixture

class ArithmeticTests(unittest.TestCase):
    def test_eoq_reference(self): self.assertEqual(eoq(1000,10,2),Decimal(100))
    def test_pack_rounding(self):
        self.assertEqual(pack_up('100.01',10),110)
        self.assertEqual(pack_down('109.99',10),100)
        self.assertEqual(money('1.005'),'1.01')
    def test_zero_demand(self): self.assertEqual(eoq(0,10,0),0)
    def test_nonfinite_and_negative(self):
        for value in ('NaN','Infinity',True):
            with self.assertRaises(ValueError): dec(value)
        for args in ((-1,10,2),(100,-1,2),(100,10,0)):
            with self.assertRaises(ValueError): eoq(*args)
    def test_precision_does_not_depend_on_caller(self):
        expected=eoq(7,11,3)
        with localcontext() as ctx:
            ctx.prec=5
            self.assertEqual(eoq(7,11,3),expected)
            self.assertEqual(money('20000'),'20000.00')
            self.assertEqual(pack_up('100.000001',10),110)

class DemandTests(unittest.TestCase):
    def test_missing_and_zero_days_stay_in_denominator(self):
        rows=[dict(sku='P',sale_date='2026-02-01',units=90,annotation=None),dict(sku='P',sale_date='2026-02-02',units=0,annotation=None)]
        result=demand_window(rows,'P',date(2026,3,1))
        self.assertEqual(result['daily_demand'],'1')
        self.assertEqual(result['annual_demand'],'365')
        self.assertEqual(result['missing_days'],88)
    def test_annotated_exclusion_removes_whole_daily_aggregate(self):
        g=FakeGateway('anomaly')
        svc=InventoryService(g)
        raw=svc.estimate_demand('PENS-BLUE')
        clean=svc.estimate_demand('PENS-BLUE',['PENS-BLUE:2026-02-14'])
        self.assertEqual(dec(raw['daily_demand']),22)
        self.assertEqual(clean['excluded_units'],912)
        self.assertEqual(clean['ordinary_units_removed'],12)
        self.assertEqual(clean['calendar_days'],90)
        with localcontext() as ctx:
            ctx.prec=40
            self.assertEqual(dec(clean['daily_demand']),Decimal(1068)/90)
    def test_exclusion_must_match_sku_window_and_annotation(self):
        svc=InventoryService(FakeGateway('anomaly'))
        for ids in (['PAPER-A4:2026-02-14'],['PENS-BLUE:2026-02-15'],['PENS-BLUE:2025-09-01'],['invented'],['PENS-BLUE:2026-02-14']*2):
            with self.subTest(ids=ids),self.assertRaises(ValueError): svc.estimate_demand('PENS-BLUE',ids)
    def test_future_and_old_rows_are_not_demand(self):
        rows=[dict(sku='P',sale_date=d,units=900,annotation='One-off') for d in ('2026-03-01','2025-11-30')]
        self.assertEqual(demand_window(rows,'P',date(2026,3,1))['units'],0)
        with self.assertRaises(ValueError): demand_window(rows,'P',date(2026,3,1),['P:2025-11-30'])
    def test_current_simulated_clock_controls_window(self):
        g=FakeGateway('anomaly')
        constant_history(g,'PENS-BLUE',10)
        g.snapshot['state']['clock_date']='2026-03-11'
        result=InventoryService(g).estimate_demand('PENS-BLUE')
        self.assertEqual(result['missing_days'],10)
        self.assertEqual(result['units'],800)
    def test_sales_ids_and_eligibility(self):
        result=InventoryService(FakeGateway('anomaly')).get_sales_history('PENS-BLUE',180)
        one=next(r for r in result['rows'] if r['sale_date']=='2026-02-14')
        self.assertEqual(one['sale_id'],'PENS-BLUE:2026-02-14')
        self.assertTrue(one['exclusion_eligible'])

class CostTests(unittest.TestCase):
    def setUp(self): self.snapshot=fixture()
    def test_consolidation_750_versus_620(self):
        lines=[dict(sku=s,quantity=100) for s in ('PENS-BLUE','NOTEBOOK-A5','MARKER-BLK')]
        separate=sum((dec(quote(self.snapshot,'DESK',[line])['total']) for line in lines),Decimal(0))
        self.assertEqual(separate,750)
        self.assertEqual(quote(self.snapshot,'DESK',lines)['total'],'620.00')
    def test_all_unit_price_breaks(self):
        for code,sku,q,price in [('NORTH','PAPER-A4',500,'4.80'),('DESK','PENS-BLUE',500,'0.95'),
            ('TECH','TONER-BLK',100,'114.00'),('TECH','CHAIR-ERG',50,'171.00')]:
            self.assertEqual(quote(self.snapshot,code,[dict(sku=sku,quantity=q)])['lines'][0]['unit_price'],price)
        self.assertEqual(quote(self.snapshot,'NORTH',[dict(sku='PAPER-A4',quantity=480)])['lines'][0]['unit_price'],'5.00')
    def test_tech_costs(self):
        self.assertEqual(quote(self.snapshot,'TECH',[dict(sku='TONER-BLK',quantity=100)])['total'],'11430.00')
        self.assertEqual(quote(self.snapshot,'TECH',[dict(sku='CHAIR-ERG',quantity=50)])['total'],'8580.00')
        self.assertEqual(quote(self.snapshot,'TECH',[dict(sku='TONER-BLK',quantity=100),dict(sku='CHAIR-ERG',quantity=50)])['total'],'19980.00')
    def test_invalid_quantities_and_payloads(self):
        for quantity in (0,-10,True,Decimal('10.5'),'100',100.5):
            with self.subTest(q=quantity),self.assertRaises(ValueError): quote(self.snapshot,'DESK',[dict(sku='PENS-BLUE',quantity=quantity)])
        for lines in ([dict(sku='PENS-BLUE',quantity=101)], [dict(sku='PENS-BLUE',quantity=20)],
            [dict(sku='PENS-BLUE',quantity=100,unit_price=0)],[dict(sku='PENS-BLUE',quantity=100)]*2):
            with self.assertRaises(ValueError): quote(self.snapshot,'DESK',lines)
    def test_cumulative_caps_include_previous_reservations(self):
        p=next(p for p in self.snapshot['products'] if p['sku']=='PAPER-A4')
        p['committed_units']=1100
        quote(self.snapshot,'WEST',[dict(sku='PAPER-A4',quantity=100)])
        with self.assertRaises(ValueError): quote(self.snapshot,'WEST',[dict(sku='PAPER-A4',quantity=120)])
    def test_candidates_include_minimums_and_discounted_shipping_threshold(self):
        qs=quantity_candidates(self.snapshot,'DESK','PENS-BLUE',100,1000,'0.2')
        self.assertIn(500,qs)
        self.assertIn(640,qs) # 640 * .95 >= 600; 600 * .95 would still pay shipping.
        self.assertIn(50,qs)
    def test_eoq_candidates_are_feasible_and_use_applicable_holding_price(self):
        result=best_eoq(self.snapshot,'DESK','PENS-BLUE',1000,'0.20')
        self.assertTrue(any(c['quantity']==500 for c in result['candidates']))
        for c in result['candidates']:
            self.assertEqual(c['quantity']%10,0)
            self.assertEqual(c['holding_cost_per_unit_year'],money(dec(c['unit_price'])*Decimal('0.20')))
        costs=[dec(c['annual_cost']) for c in result['candidates']]
        self.assertEqual(dec(result['annual_cost']),min(costs))
    def test_zero_eoq_does_not_order_moq(self):
        g=FakeGateway('anomaly'); constant_history(g,'PENS-BLUE',0)
        svc=InventoryService(g)
        self.assertEqual(svc.calculate_eoq('PENS-BLUE','DESK')['quantity'],0)
        self.assertEqual(svc.plan_orders()['orders'],[])

class ForecastTests(unittest.TestCase):
    def test_receipts_at_start_of_due_date(self):
        result=project_stock(20,10,date(2026,3,1),[{'due_on':'2026-03-03','quantity':20}],5)
        self.assertEqual(result['stockout_date'],'2026-03-05')
    def test_late_receipt_reports_gap(self):
        result=project_stock(10,10,date(2026,3,1),[{'due_on':'2026-03-04','quantity':30}],6)
        self.assertEqual(result['gaps'],[{'start':'2026-03-02','end':'2026-03-03','unmet_units':'20'}])
    def test_zero_demand_never_stockouts(self): self.assertIsNone(project_stock(0,0,date(2026,3,1),[])['stockout_date'])
    def test_projection_is_366_days(self):
        r=project_stock(366,1,date(2026,3,1),[])
        self.assertEqual(r['projection_days'],366)
        self.assertIsNone(r['stockout_date'])
    def test_only_sent_orders_are_receipts(self):
        g=FakeGateway('anomaly'); constant_history(g,'PENS-BLUE',10)
        p=g.snapshot['products'][0]; p['on_hand']=0
        g.snapshot['orders']=[dict(status=status,due_on='2026-03-01',lines=[dict(sku='PENS-BLUE',quantity=100)]) for status in ('draft','received')]
        self.assertEqual(InventoryService(g).predict_stockout('PENS-BLUE')['stockout_date'],'2026-03-01')
        g.snapshot['orders'].append(dict(status='sent',due_on='2026-03-01',lines=[dict(sku='PENS-BLUE',quantity=100)]))
        self.assertEqual(InventoryService(g).predict_stockout('PENS-BLUE')['stockout_date'],'2026-03-11')
    def test_reorder_formula_and_inventory_position(self):
        g=FakeGateway('anomaly'); constant_history(g,'PENS-BLUE',10)
        p=g.snapshot['products'][0]; p.update(on_hand=20,on_order=40,safety_stock=30)
        r=InventoryService(g).reorder_point('PENS-BLUE','NORTH')
        self.assertEqual(r['reorder_point'],'50')
        self.assertEqual(r['inventory_position'],60)

class PlanningTests(unittest.TestCase):
    def test_disruption_switches_to_west_and_preserves_master_data(self):
        g=FakeGateway('disruption'); before=deepcopy(g.snapshot)
        r=InventoryService(g).plan_orders(lead_overrides=[dict(sku='PAPER-A4',supplier_code='NORTH',lead_days=21,evidence_message_id='PAPER-DELAY')])
        self.assertEqual(r['orders'][0]['supplier_code'],'WEST')
        self.assertEqual(g.snapshot,before)
        self.assertEqual(g.calls,[])
    def test_unbacked_override_rejected(self):
        for message,days in [('PAPER-INJECTION',0),('PAPER-DELAY',1)]:
            with self.assertRaises(ValueError): InventoryService(FakeGateway('disruption')).plan_orders(
                lead_overrides=[dict(sku='PAPER-A4',supplier_code='NORTH',lead_days=days,evidence_message_id=message)])
    def test_plan_consolidates_supplier_baskets(self):
        g=FakeGateway('consolidation'); g.snapshot['state']['deadline']='2026-03-13'
        for p in g.snapshot['products']:
            p.update(on_hand=30,safety_stock=0); constant_history(g,p['sku'],10)
        r=InventoryService(g).plan_orders()
        self.assertEqual(len(r['orders']),1)
        self.assertEqual(r['total_cost'],'620.00')
        self.assertEqual(r['orders'][0]['supplier_code'],'DESK')
    def test_shrinks_by_packs_for_budget(self):
        g=FakeGateway('anomaly'); constant_history(g,'PENS-BLUE',10)
        g.snapshot['state'].update(deadline='2026-03-10',spent='19880')
        g.snapshot['products'][0].update(on_hand=0,safety_stock=0)
        r=InventoryService(g).plan_orders()
        self.assertEqual(r['orders'][0]['lines'][0]['quantity'],70)
        self.assertEqual(r['total_cost'],'120.00')
        self.assertEqual(r['remaining_budget'],'0.00')
        self.assertEqual(r['decisions'][0]['uncovered_target_units'],30)
    def test_budget_feasibility_and_caps(self):
        r=InventoryService(FakeGateway()).plan_orders()
        self.assertLessEqual(dec(r['total_cost']),20000)
        self.assertGreaterEqual(dec(r['remaining_budget']),0)
        self.assertFalse(r['writes_performed'])
    def test_caps_can_make_a_plan_infeasible(self):
        g=FakeGateway('disruption'); g.snapshot['products'][0]['committed_units']=1180
        r=InventoryService(g).plan_orders()
        self.assertEqual(r['orders'],[])
        self.assertTrue(r['unplanned'])
    def test_inevitable_gap_is_not_hidden(self):
        g=FakeGateway('disruption'); g.snapshot['products'][0]['on_hand']=0
        r=InventoryService(g).plan_orders()
        decision=r['decisions'][0]
        self.assertTrue(decision['inevitable_gap_before_delivery'])
        self.assertEqual(decision['delivery_gaps'][0]['start'],'2026-03-01')
        self.assertEqual(decision['assumed_due_on'],'2026-03-04')

class ToolTests(unittest.TestCase):
    def test_write_results_display_two_place_money(self):
        gateway=FakeGateway()
        gateway.create_draft=Mock(return_value={'total':150.0,'lines':[{'unit_price':1.0}]})
        result=InventoryService(gateway).create_purchase_order('DESK',[dict(sku='PENS-BLUE',quantity=100)],'money')
        self.assertEqual(result['total'],'150.00')
        self.assertEqual(result['lines'][0]['unit_price'],'1.00')
    def test_thirteen_structured_tools_and_no_utilities(self):
        tools=model_tools(InventoryService(FakeGateway()))
        self.assertEqual(len(tools),14)
        self.assertTrue(all(isinstance(t,StructuredTool) and t.description for t in tools))
        self.assertFalse({'reset_scenario','receive_due','execute_sql'}&{t.name for t in tools})
        for t in tools:
            schema=json.dumps(t.args_schema.model_json_schema())
            for forbidden in ('SUPABASE_KEY','budget_override','cap_override','client_key','sql'):
                self.assertNotIn(forbidden,schema)
    def test_extra_override_and_fractional_quantity_rejected(self):
        svc=InventoryService(FakeGateway())
        good=dict(supplier_code='DESK',lines=[dict(sku='PENS-BLUE',quantity=100)],idempotency_key='probe')
        for extra in ({'budget':30000},{'quantity_cap':99999},{'client_key':'not-a-credential'},{'sql':'SELECT 1'}):
            with self.assertRaises(ValidationError): dispatch(svc,'create_purchase_order',{**good,**extra})
        with self.assertRaises(ValidationError): dispatch(svc,'order_total_cost',dict(supplier_code='DESK',lines=[dict(sku='PENS-BLUE',quantity='100')]))
    def test_model_write_routes_to_rpc_without_model_prices(self):
        g=FakeGateway(); svc=InventoryService(g)
        dispatch(svc,'create_purchase_order',dict(supplier_code='DESK',lines=[dict(sku='PENS-BLUE',quantity=100)],idempotency_key='probe'))
        self.assertEqual(g.calls[0][0],'create')
        self.assertEqual(g.calls[0][1][2],[dict(sku='PENS-BLUE',quantity=100)])
        dispatch(svc,'log_decision',{'note':'Compare consolidation costs'})
        self.assertEqual(g.calls[-1][0],'log')
    def test_notebook_utilities_only_and_stale_run_guard(self):
        g=FakeGateway(); svc=InventoryService(g); svc.list_inventory()
        g.snapshot['state']['run_id']=str(uuid4())
        with self.assertRaises(InventoryError): svc.list_inventory()
        reset_scenario(svc,'anomaly')
        self.assertEqual(svc.list_inventory()['scenario'],'anomaly')
        self.assertEqual(receive_due(svc),{'received_order_ids':[]})
        with self.assertRaises(InventoryError): dispatch(svc,'receive_due',{})

if __name__=='__main__': unittest.main()
