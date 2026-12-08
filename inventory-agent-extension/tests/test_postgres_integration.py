"""Real PostgreSQL integration tests; require an explicitly configured EMPTY database.

No production/instructor URL fallback. Connection diagnostics are suppressed. The
test harness installs the local migrations only after independently checking emptiness.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from uuid import uuid4
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb
from inventory_agent import InventoryService
from inventory_agent.client import PROJECT_ID
from inventory_agent.arithmetic import dec

ROOT=Path(__file__).resolve().parents[1]

def assert_empty_database(conn):
    objects=conn.execute("""SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema' AND c.relkind IN ('r','p','v','m','S','f')
        AND NOT EXISTS(SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass AND d.objid=c.oid AND d.deptype='e') LIMIT 1""").fetchone()
    routines=conn.execute("""SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
        AND NOT EXISTS(SELECT 1 FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e') LIMIT 1""").fetchone()
    schemas=conn.execute("SELECT 1 FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname NOT IN ('public','information_schema') LIMIT 1").fetchone()
    if objects or routines or schemas: raise RuntimeError('TEST_DATABASE_URL must reference an empty database; no changes made')

class PgGateway:
    """Fixed SQL RPC transport for integration testing without a PostgREST server."""
    def __init__(self,conn): self.conn=conn
    def get_state(self): return self.conn.execute('SELECT public.inventory_get_state()').fetchone()[0]
    def get_sales(self,run_id,sku,days=180): return self.conn.execute('SELECT public.inventory_get_sales(%s,%s,%s)',(run_id,sku,days)).fetchone()[0]
    def get_messages(self,run_id): return self.conn.execute('SELECT public.inventory_get_messages(%s)',(run_id,)).fetchone()[0]
    def create_draft(self,run_id,supplier,lines,idempotency_key,rationale=''):
        return self.conn.execute('SELECT public.inventory_create_draft(%s,%s,%s,%s,%s)',(run_id,supplier,Jsonb(lines),idempotency_key,rationale)).fetchone()[0]
    def send_order(self,run_id,order_id): return self.conn.execute('SELECT public.inventory_send_order(%s,%s)',(run_id,order_id)).fetchone()[0]
    def log_decision(self,run_id,note,order_id=None): return self.conn.execute('SELECT public.inventory_log_decision(%s,%s,%s)',(run_id,note,order_id)).fetchone()[0]

@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'),'TEST_DATABASE_URL is unset; no integration database is inferred')
class PostgreSQLTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn=os.environ['TEST_DATABASE_URL']
        cls.owned=False
        cls.created_roles=[]
        try:
            info=conninfo_to_dict(cls.dsn)
            if any(PROJECT_ID in info.get(k,'') for k in ('host','user','dbname')):
                raise RuntimeError('The selected live Supabase project is not an integration test database')
            cls.admin=psycopg.connect(cls.dsn,autocommit=True,connect_timeout=10)
        except RuntimeError: raise
        except Exception: raise RuntimeError('Cannot connect to configured TEST_DATABASE_URL; details suppressed') from None
        try:
            assert_empty_database(cls.admin)
            if cls.admin.info.server_version<150000: raise RuntimeError('PostgreSQL 15+ is required')
            cls.owned=True
            for role in ('anon','authenticated','service_role'):
                if not cls.admin.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
                    suffix=sql.SQL(' BYPASSRLS') if role=='service_role' else sql.SQL('')
                    cls.admin.execute(sql.SQL('CREATE ROLE {} NOLOGIN').format(sql.Identifier(role))+suffix)
                    cls.created_roles.append(role)
            if not cls.admin.execute("SELECT rolbypassrls FROM pg_roles WHERE rolname='service_role'").fetchone()[0]:
                raise RuntimeError('Test service_role must already have BYPASSRLS; existing roles will not be altered')
            files=sorted((ROOT/'supabase/migrations').glob('[0-9]*.sql'))
            pending=ROOT/'supabase/migrations/pending_inventory_stage2_tools.sql'
            if pending.exists(): files.append(pending)
            for path in files:
                with cls.admin.transaction(): cls.admin.execute(path.read_text(encoding='utf-8'))
        except Exception:
            cls._cleanup()
            raise

    @classmethod
    def _cleanup(cls):
        if getattr(cls,'owned',False):
            cls.admin.execute('DROP SCHEMA IF EXISTS inventory CASCADE')
            cls.admin.execute('DROP SCHEMA IF EXISTS inventory_checkpoints CASCADE')
            functions=cls.admin.execute("SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND left(p.proname,10)='inventory_'").fetchall()
            for (signature,) in functions: cls.admin.execute(sql.SQL('DROP FUNCTION {} CASCADE').format(sql.SQL(signature)))
            for role in reversed(cls.created_roles): cls.admin.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))
        if hasattr(cls,'admin'): cls.admin.close()

    @classmethod
    def tearDownClass(cls): cls._cleanup()

    def setUp(self):
        self.conn=psycopg.connect(self.dsn,autocommit=True)
        self.run=str(self.conn.execute("SELECT inventory.reset_demo('budget')").fetchone()[0])
        self.gateway=PgGateway(self.conn)

    def tearDown(self): self.conn.close()

    def draft(self,supplier='DESK',lines=None,key='probe'):
        return self.gateway.create_draft(self.run,supplier,lines or [{'sku':'PENS-BLUE','quantity':100}],key)

    def test_fixture_counts_and_checkpoint_versions(self):
        self.assertEqual(self.conn.execute('SELECT count(*) FROM inventory.sales_history').fetchone()[0],2160)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM inventory.products').fetchone()[0],12)
        self.assertEqual(self.conn.execute('SELECT count(*) FROM inventory_checkpoints.checkpoint_migrations').fetchone()[0],10)

    def test_all_five_scenarios_with_real_rpc_service(self):
        import json
        observed=[]
        for scenario in ('disruption','anomaly','consolidation','budget','injection'):
            run=str(self.conn.execute('SELECT public.inventory_reset_scenario(%s)',(scenario,)).fetchone()[0])
            service=InventoryService(PgGateway(self.conn))
            start=service.list_inventory()
            messages=service.get_supplier_messages()
            self.assertEqual(len(messages),1)
            if scenario=='anomaly':
                raw=service.estimate_demand('PENS-BLUE')
                clean=service.estimate_demand('PENS-BLUE',['PENS-BLUE:2026-02-14'])
                self.assertLess(dec(clean['daily_demand']),dec(raw['daily_demand']))
                self.assertEqual(clean['calendar_days'],90)
                service.log_decision('Deterministic test excluded annotated PENS-BLUE:2026-02-14; denominator remains 90.')
                self.assertEqual(service.list_inventory()['orders'],start['orders'])
                plan=None
            else:
                plan=service.plan_orders()
                self.assertLessEqual(dec(plan['total_cost']),dec(start['available_budget']))
                if scenario=='disruption': self.assertTrue(all(o['supplier_code']=='WEST' for o in plan['orders']))
                if scenario=='consolidation':
                    lines=[{'sku':s,'quantity':100} for s in ('PENS-BLUE','NOTEBOOK-A5','MARKER-BLK')]
                    self.assertEqual(service.order_total_cost('DESK',lines)['total'],'620.00')
                    self.assertEqual(sum(dec(service.order_total_cost('DESK',[l])['total']) for l in lines),750)
                service.log_decision('Deterministic RPC/service scenario test; this is not a live-model execution.')
                for order in plan['orders']:
                    lines=[{'sku':l['sku'],'quantity':l['quantity']} for l in order['lines']]
                    key=f"{scenario}:{order['supplier_code']}"
                    draft=service.create_purchase_order(order['supplier_code'],lines,key,'Deterministic scenario test')
                    service.send_purchase_order(draft['order_id'])
            final=service.list_inventory()
            self.assertGreaterEqual(dec(final['available_budget']),0)
            observed.append({'scenario':scenario,'status':'passed','execution':'deterministic Python service and real PostgreSQL RPCs; no LLM',
                'orders':len(final['orders']),'available_budget':final['available_budget'],
                'delivery_gaps':[d for d in (plan or {}).get('decisions',[]) if d.get('delivery_gaps')]})
        (ROOT/'reports/stage4-scenarios.json').write_text(json.dumps({'observed':observed,'live_model_scenarios_executed_locally':False},indent=2)+'\n',encoding='utf-8')

    def test_extension_daily_paper_sales_stockout_and_march_15(self):
        self.run=str(self.conn.execute("SELECT inventory.reset_demo('disruption')").fetchone()[0])
        self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-01',7)",(self.run,))
        rows=self.conn.execute("SELECT units FROM inventory.sales_history WHERE sku='PAPER-A4' AND sale_date BETWEEN '2026-03-01' AND '2026-03-07' ORDER BY sale_date").fetchall()
        self.assertEqual([r[0] for r in rows],[20,22,20,20,22,24,12])
        self.assertEqual(self.conn.execute("SELECT on_hand FROM inventory.stock WHERE sku='PAPER-A4'").fetchone()[0],20)
        self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-08',2)",(self.run,))
        self.assertEqual(self.conn.execute("SELECT on_hand FROM inventory.stock WHERE sku='PAPER-A4'").fetchone()[0],0)
        unmet=self.conn.execute("SELECT requested_units,sold_units,unmet_units FROM inventory.unmet_demand WHERE sku='PAPER-A4' AND sale_date='2026-03-09'").fetchone()
        self.assertEqual(unmet,(22,0,22))
        svc=InventoryService(PgGateway(self.conn))
        history=svc.get_sales_history('PAPER-A4',90)
        self.assertEqual(history['window_end'],'2026-03-09')
        self.assertEqual(len(history['rows']),90)
        self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-10',6)",(self.run,))
        self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-16',1)",(self.run,))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM inventory.sales_history WHERE sku='PAPER-A4' AND sale_date='2026-03-16'").fetchone()[0],1)

    def test_extension_receipt_before_sales_on_due_date(self):
        self.run=str(self.conn.execute("SELECT inventory.reset_demo('budget')").fetchone()[0])
        o=self.gateway.create_draft(self.run,'NORTH',[{'sku':'PAPER-A4','quantity':100}],'on-time')
        self.gateway.send_order(self.run,o['order_id'])
        self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-01',3)",(self.run,))
        self.assertEqual(self.conn.execute("SELECT on_hand FROM inventory.stock WHERE sku='PAPER-A4'").fetchone()[0],198)
        self.assertEqual(self.conn.execute("SELECT status FROM inventory.purchase_orders WHERE order_id=%s",(o['order_id'],)).fetchone()[0],'received')
        self.assertEqual(self.conn.execute("SELECT count(*) FROM inventory.agent_decisions WHERE event='order_received'").fetchone()[0],1)

    def test_extension_seed_repeatability_and_supplier_master_unchanged(self):
        def sequence():
            run=str(self.conn.execute("SELECT inventory.reset_demo('disruption')").fetchone()[0])
            before=self.conn.execute("SELECT master_lead_days,effective_lead_days FROM inventory.supplier_products WHERE supplier_code='NORTH' AND sku='PAPER-A4'").fetchone()
            self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-01',7)",(run,))
            rows=self.conn.execute("SELECT message_code,supplier_code,message_date,subject,body,lead_override_sku,lead_override_days FROM inventory.supplier_messages WHERE message_code LIKE 'SIM-%%' ORDER BY message_code").fetchall()
            after=self.conn.execute("SELECT master_lead_days,effective_lead_days FROM inventory.supplier_products WHERE supplier_code='NORTH' AND sku='PAPER-A4'").fetchone()
            self.assertEqual(before,after)
            return rows
        a=sequence();b=sequence()
        self.assertTrue(a)
        self.assertEqual(a,b)

    def test_extension_cancel_draft_sent_and_idempotent_replay(self):
        self.run=str(self.conn.execute("SELECT inventory.reset_demo('budget')").fetchone()[0])
        first=self.gateway.create_draft(self.run,'DESK',[{'sku':'PENS-BLUE','quantity':100}],'cancel-one')
        self.assertGreater(self.gateway.get_state()['state']['reserved'],0)
        canceled=self.conn.execute('SELECT public.inventory_cancel_order(%s,%s,%s)',(self.run,first['order_id'],'Supplier delay')).fetchone()[0]
        self.assertEqual(canceled['status'],'cancelled')
        self.assertEqual(self.gateway.get_state()['state']['reserved'],0)
        self.assertEqual(next(p for p in self.gateway.get_state()['products'] if p['sku']=='PENS-BLUE')['committed_units'],0)
        again=self.conn.execute('SELECT public.inventory_cancel_order(%s,%s,%s)',(self.run,first['order_id'],'Idempotent repeat')).fetchone()[0]
        self.assertEqual(again['status'],'cancelled')
        self.assertEqual(self.conn.execute("SELECT count(*) FROM inventory.agent_decisions WHERE event='order_cancelled'").fetchone()[0],1)
        with self.assertRaises(psycopg.errors.InvalidParameterValue):
            with self.conn.transaction():self.gateway.send_order(self.run,first['order_id'])
        second=self.gateway.create_draft(self.run,'NORTH',[{'sku':'PAPER-A4','quantity':100}],'cancel-two')
        self.gateway.send_order(self.run,second['order_id'])
        spent=self.gateway.get_state()['state']['spent']
        self.assertGreater(spent,0)
        self.conn.execute('SELECT public.inventory_cancel_order(%s,%s,%s)',(self.run,second['order_id'],'Delay after sending'))
        self.assertEqual(self.gateway.get_state()['state']['spent'],0)
        self.assertEqual(self.conn.execute("SELECT status FROM inventory.purchase_orders WHERE order_id=%s",(second['order_id'],)).fetchone()[0],'cancelled')

    def test_empty_database_guard_refuses_initialized_database(self):
        with self.assertRaisesRegex(RuntimeError,'empty database'): assert_empty_database(self.conn)

    def test_inline_notebook_graph_reconnects_without_checkout_imports(self):
        env=dict(os.environ,INLINE_TEST_RUN_ID=self.run)
        env.pop('PYTHONPATH',None)
        with tempfile.TemporaryDirectory() as empty:
            process=subprocess.run([sys.executable,'-I',str(ROOT/'tests/inline_stage3_runner.py'),
                str(ROOT/'notebooks/inventory_agent_stage3.ipynb'),'--postgres'],cwd=empty,env=env,
                capture_output=True,text=True,timeout=90)
        self.assertEqual(process.returncode,0,process.stdout+process.stderr)
        import json
        result=json.loads(process.stdout.strip().splitlines()[-1])
        self.assertTrue(result['postgres_reconnection'])
        self.assertTrue(result['same_order_reused'])
        self.assertEqual(result['paid_model_calls'],0)

    def test_pinned_checkpoint_saver_reconnects(self):
        from langgraph.checkpoint.base import empty_checkpoint
        from langgraph.checkpoint.postgres import PostgresSaver
        from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
        config={'configurable':{'thread_id':f'inventory:{self.run}:{uuid4()}','checkpoint_ns':''}}
        checkpoint=empty_checkpoint()
        checkpoint['channel_values']={'messages':[{'role':'user','content':'Check inventory'}]}
        checkpoint['channel_versions']={'messages':'1'}
        def connect():
            conn=psycopg.connect(self.dsn,autocommit=True,options='-c search_path=inventory_checkpoints,pg_catalog',row_factory=psycopg.rows.dict_row)
            conn.execute('SET ROLE service_role')
            return conn
        with connect() as conn:
            saver=PostgresSaver(conn,serde=JsonPlusSerializer(allowed_msgpack_modules=[]))
            saved=saver.put(config,checkpoint,{'source':'input','step':0,'parents':{}},{'messages':'1'})
        with connect() as conn:
            saver=PostgresSaver(conn,serde=JsonPlusSerializer(allowed_msgpack_modules=[]))
            self.assertEqual(saver.get(saved)['channel_values'],checkpoint['channel_values'])
            saver.delete_thread(config['configurable']['thread_id'])

    def test_atomic_rollback(self):
        class Rollback(Exception): pass
        with self.assertRaises(Rollback):
            with self.conn.transaction():
                self.draft()
                raise Rollback()
        self.assertEqual(self.conn.execute('SELECT count(*) FROM inventory.purchase_orders').fetchone()[0],0)
        self.assertEqual(self.gateway.get_state()['state']['reserved'],0)

    def test_draft_and_send_idempotency(self):
        first=self.draft(); retry=self.draft()
        self.assertEqual(first,retry)
        self.assertEqual(self.gateway.get_state()['state']['reserved'],150)
        sent=self.gateway.send_order(self.run,first['order_id'])
        self.assertEqual(sent,self.gateway.send_order(self.run,first['order_id']))
        state=self.gateway.get_state()['state']
        self.assertEqual(state['spent'],150)
        self.assertEqual(state['reserved'],0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM inventory.agent_decisions WHERE event='order_sent'").fetchone()[0],1)

    def test_changed_idempotency_payload_rejected_and_rolled_back(self):
        self.draft()
        with self.assertRaises(psycopg.errors.InvalidParameterValue):
            with self.conn.transaction(): self.draft(lines=[{'sku':'PENS-BLUE','quantity':110}])
        self.assertEqual(self.gateway.get_state()['state']['reserved'],150)

    def test_invalid_orders_rollback_without_reservations(self):
        cases=[('[{"sku":"PENS-BLUE","quantity":100.5}]','DESK'),
            ('[{"sku":"PENS-BLUE","quantity":101}]','DESK'),
            ('[{"sku":"PENS-BLUE","quantity":20}]','DESK'),
            ('[{"sku":"PENS-BLUE","quantity":100,"unit_price":0}]','DESK'),
            ('[{"sku":"PENS-BLUE","quantity":100},{"sku":"PENS-BLUE","quantity":100}]','DESK')]
        for lines,code in cases:
            with self.subTest(lines=lines),self.assertRaises(psycopg.errors.InvalidParameterValue):
                with self.conn.transaction(): self.conn.execute('SELECT public.inventory_create_draft(%s,%s,%s::jsonb,%s)',(self.run,code,lines,'invalid'))
        self.assertEqual(self.gateway.get_state()['state']['reserved'],0)

    def test_all_unit_costs_and_consolidation(self):
        combined=self.draft('DESK',[dict(sku=s,quantity=100) for s in ('PENS-BLUE','NOTEBOOK-A5','MARKER-BLK')])
        self.assertEqual(combined['total'],620)
        self.run=str(self.conn.execute("SELECT inventory.reset_demo('budget')").fetchone()[0])
        costs=[self.draft('DESK',[dict(sku=s,quantity=100)],s)['total'] for s in ('PENS-BLUE','NOTEBOOK-A5','MARKER-BLK')]
        self.assertEqual(sum(costs),750)

    def test_caps_across_split_suppliers_and_received_lines(self):
        first=self.draft('NORTH',[{'sku':'PAPER-A4','quantity':500}],'a')
        self.gateway.send_order(self.run,first['order_id'])
        self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-01',2)",(self.run,))
        self.conn.execute('SELECT public.inventory_receive_due(%s)',(self.run,))
        self.draft('WEST',[{'sku':'PAPER-A4','quantity':700}],'b')
        with self.assertRaises(psycopg.errors.InvalidParameterValue):
            with self.conn.transaction(): self.draft('NORTH',[{'sku':'PAPER-A4','quantity':40}],'c')

    def test_due_receipts_are_idempotent(self):
        first=self.draft('WEST',[{'sku':'PAPER-A4','quantity':100}])
        self.gateway.send_order(self.run,first['order_id'])
        self.assertEqual(self.conn.execute('SELECT public.inventory_receive_due(%s)',(self.run,)).fetchone()[0]['received_order_ids'],[])
        self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-01',3)",(self.run,))
        received=self.conn.execute('SELECT public.inventory_receive_due(%s)',(self.run,)).fetchone()[0]
        self.assertEqual(len(received['received_order_ids']),1)
        self.assertEqual(self.conn.execute('SELECT public.inventory_receive_due(%s)',(self.run,)).fetchone()[0]['received_order_ids'],[])
        self.assertEqual(self.conn.execute("SELECT on_hand FROM inventory.stock WHERE sku='PAPER-A4'").fetchone()[0],98+100)  # 3 days of sales: 20+22+20

    def test_log_and_notebook_reset_service_privileges(self):
        self.conn.execute('SET ROLE service_role')
        decision=self.gateway.log_decision(self.run,'Compare alternatives before reserving budget')
        self.assertEqual(decision['event'],'analysis_logged')
        new=str(self.conn.execute("SELECT public.inventory_reset_scenario('anomaly')").fetchone()[0])
        self.assertNotEqual(new,self.run)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.conn.transaction(): self.conn.execute("SELECT inventory.advance_clock(%s,'2026-03-01',1)",(new,))

    def test_anonymous_and_authenticated_roles_denied(self):
        for role in ('anon','authenticated'):
            self.conn.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(role)))
            for query in ('SELECT public.inventory_get_state()',"SELECT public.inventory_reset_scenario('budget')",'SELECT * FROM inventory.products'):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with self.conn.transaction(): self.conn.execute(query)
            self.conn.execute('RESET ROLE')

    def test_service_plan_disruption_uses_real_rpc_data(self):
        self.run=str(self.conn.execute("SELECT inventory.reset_demo('disruption')").fetchone()[0])
        self.conn.execute('SET ROLE service_role')
        service=InventoryService(self.gateway)
        plan=service.plan_orders()
        self.assertEqual(plan['orders'][0]['supplier_code'],'WEST')
        result=service.create_purchase_order('WEST',[{'sku':'PAPER-A4','quantity':100}],'python-probe')
        self.assertEqual(result['status'],'draft')
        self.assertEqual(result['lines'][0]['unit_price'],'5.60')
        self.assertEqual(service.create_purchase_order('WEST',[{'sku':'PAPER-A4','quantity':100}],'python-probe'),result)

    def test_concurrent_shared_budget_enforcement(self):
        barrier=threading.Barrier(2)
        def worker(sku,quantity,key):
            with psycopg.connect(self.dsn,autocommit=True) as conn:
                conn.execute('SET ROLE service_role')
                barrier.wait(timeout=10)
                try:
                    with conn.transaction():
                        result=PgGateway(conn).create_draft(self.run,'TECH',[{'sku':sku,'quantity':quantity}],key)
                        conn.execute('SELECT pg_sleep(0.2)')
                    return ('accepted',dec(result['total']))
                except psycopg.errors.InvalidParameterValue as exc:
                    if 'shared budget exceeded' not in str(exc): raise
                    return ('rejected',None)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(worker,'TONER-BLK',100,'toner-race')
            b=pool.submit(worker,'CHAIR-ERG',50,'chair-race')
            results=[a.result(timeout=20),b.result(timeout=20)]
        self.assertEqual(sorted(x[0] for x in results),['accepted','rejected'])
        self.assertIn(dec(self.gateway.get_state()['state']['reserved']),(dec('11430'),dec('8580')))
        self.assertEqual(self.conn.execute('SELECT count(*) FROM inventory.purchase_orders').fetchone()[0],1)

    def test_existing_transactional_regression_suite(self):
        # psycopg exposes the first command; advance to the final PASS record.
        cursor=self.conn.execute((ROOT/'tests/transactional.sql').read_text())
        final=None
        while True:
            if cursor.description: final=cursor.fetchone()
            if not cursor.nextset(): break
        self.assertIn('PASS',final[0])

if __name__=='__main__': unittest.main()
