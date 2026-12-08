"""Live graph session, restart-safe threads, explicit operator utilities and outcome checks."""
from __future__ import annotations
import json
from threading import RLock
from uuid import UUID,uuid4
from datetime import date
from importlib.metadata import version
from openai import OpenAI
from langchain_core.messages import AIMessage,HumanMessage,ToolMessage
from langgraph.errors import GraphRecursionError
from .agent import build_inventory_graph,OpenAIInventoryModel,RECURSION_LIMIT,WRITE_TOOLS
from .client import InventoryClient,InventoryWriteOutcomeUnknown
from .service import InventoryService
from .notebook import reset_scenario,receive_due
from .persistence import (ColabConfiguration,SafeTranscript,SessionConfigurationError,
    open_checkpoint_connection,disable_external_tracing)
from .arithmetic import dec,eoq

class GraphSessionError(RuntimeError):
    """Safe operator diagnostic, not evidence that a previous write failed."""

class InventoryGraphSession:
    def __init__(self,service,model,conn,saver,transcript=None,model_client=None):
        self.service=service
        self._conn=conn
        self._model_client=model_client
        self._show=transcript or SafeTranscript()
        self._lock=RLock()
        self._closed=False
        self.graph=build_inventory_graph(service,model,saver)

    @classmethod
    def from_colab(cls,get_secret=None):
        disable_external_tracing()
        expected={'langgraph':'1.2.24','langgraph-prebuilt':'1.1.3','langgraph-checkpoint':'4.3.2',
                  'langgraph-checkpoint-postgres':'3.1.3','langchain-core':'1.8.5','openai':'3.60.0',
                  'supabase':'2.24.0','psycopg':'3.2.12'}
        for package,pinned in expected.items():
            if version(package)!=pinned: raise SessionConfigurationError(f'Installed {package} does not match the pinned notebook; rerun setup in a fresh runtime')
        cfg=ColabConfiguration.load(get_secret)
        transcript=SafeTranscript(cfg)
        service=InventoryService(InventoryClient.from_configuration(cfg.supabase_url,cfg.supabase_key))
        conn=None
        sdk=None
        try:
            # Only OPENAI_MODEL selects the model. The bridge applies its verified
            # model-specific reasoning setting; no sampling parameters are added.
            sdk=OpenAI(api_key=cfg.openai_api_key,base_url='https://api.openai.com/v1',timeout=45.0,max_retries=2)
            model=OpenAIInventoryModel(sdk,cfg.openai_model)
            from .tools import model_tools
            model.validate_access(model_tools(service),service,transcript.message)
            conn,saver=open_checkpoint_connection(cfg)
            session=cls(service,model,conn,saver,transcript,sdk)
            transcript.text('Model access/tool-calling and pre-applied checkpoint versions validated. No scenario writes ran.')
            return session
        except Exception as exc:
            if conn is not None: conn.close()
            if sdk is not None: sdk.close()
            if isinstance(exc,(SessionConfigurationError,GraphSessionError)) or exc.__class__.__name__=='ModelAccessError': raise
            raise GraphSessionError('Session startup did not complete; configuration/credentials suppressed. No scenario writes ran.') from None

    def _ensure_open(self):
        if self._closed: raise GraphSessionError('This graph session is closed; reopen it and reuse the saved thread ID to restore history')

    def _config(self,thread_id):
        self._ensure_open()
        current=self.service.list_inventory()
        try:
            prefix,run_id,conversation_id=thread_id.split(':')
            if prefix!='inventory' or str(UUID(run_id))!=current['run_id']: raise ValueError()
            UUID(conversation_id)
        except Exception: raise GraphSessionError('Thread ID must contain the current run UUID. A scenario reset requires a new thread ID.') from None
        return {'configurable':{'thread_id':thread_id,'checkpoint_ns':''},'recursion_limit':RECURSION_LIMIT,'max_concurrency':1}

    def new_thread_id(self):
        self._ensure_open()
        run_id=self.service.list_inventory()['run_id']
        return f'inventory:{run_id}:{uuid4()}'

    def inspect_thread(self,thread_id,show_history=False):
        with self._lock:
            try: state=self.graph.get_state(self._config(thread_id))
            except GraphSessionError: raise
            except Exception:
                raise GraphSessionError('Saved state could not be loaded. Reconnect and inspect existing orders; this does not establish whether previous writes completed.') from None
            values=state.values or {}
            if values and not {'run_id','scenario','messages'}<=values.keys():
                raise GraphSessionError('Saved checkpoint is incompatible with the stage 3 conversation state; use a new explicit thread ID')
            if values and values['run_id']!=self.service.list_inventory()['run_id']:
                raise GraphSessionError('Saved conversation belongs to another scenario run')
            if show_history:
                for message in values.get('messages',[]): self._show.message(message)
            result={'thread_id':thread_id,'restored':bool(values),'message_count':len(values.get('messages',[])),
                    'incomplete_turn':bool(state.next)}
            self._show.text(result)
            return result

    def _close_incomplete_turn(self,config):
        """Close an abandoned turn without replaying external writes or treating them as failed."""
        saved=self.graph.get_state(config)
        if not saved.next: return
        unresolved={}
        for message in saved.values.get('messages',[]):
            if isinstance(message,AIMessage): unresolved.update({c['id']:c for c in message.tool_calls})
            if isinstance(message,ToolMessage): unresolved.pop(message.tool_call_id,None)
        additions=[]
        for call in unresolved.values():
            status='outcome_unknown' if call['name'] in WRITE_TOOLS else 'not_observed'
            additions.append(ToolMessage(content=json.dumps({'tool':call['name'],'status':status,
                'reason':'Previous turn ended before a durable result was observed. No automatic replay; inspect current orders/state.'}),
                name=call['name'],tool_call_id=call['id'],status='error'))
        additions.append(AIMessage(content='The previous turn stopped before completion. External writes may have committed; no failed-write assumption or automatic write replay was made. Read current orders/state and preserve stable keys.'))
        self.graph.update_state(config,{'messages':additions},as_node='agent')
        for message in additions: self._show.message(message)

    def run_turn(self,thread_id,text,request_mode='analysis'):
        if request_mode not in {'analysis','replenish'}: raise ValueError('Request mode must be analysis or replenish')
        if not isinstance(text,str) or not text.strip(): raise ValueError('A nonempty user request is required')
        with self._lock:
            try:
                config=self._config(thread_id)
                self._close_incomplete_turn(config)
                before=self.service.list_inventory()
            except GraphSessionError: raise
            except Exception:
                raise GraphSessionError('Conversation/current state could not be loaded. No automatic retry ran; reconnect and inspect orders because prior writes may have completed.') from None
            human=HumanMessage(content=text)
            self._show.message(human)
            status='complete'
            warning=None
            turn_id=str(uuid4())
            try:
                for update in self.graph.stream({'messages':[human],'run_id':before['run_id'],
                    'scenario':before['scenario'],'request_mode':request_mode,'turn_id':turn_id},
                    config=config,stream_mode='updates',durability='sync'):
                    for values in update.values():
                        for message in values.get('messages',[]): self._show.message(message)
            except Exception as exc:
                status='stopped'
                warning=('The 30-step limit was reached. ' if isinstance(exc,GraphRecursionError) else 'This graph turn stopped. ')
                warning+='Earlier database writes may have completed. Inspect existing orders/state; reuse the same key and payload. No whole-turn retry was attempted.'
                self._show.text(warning)
            try: after=self.service.list_inventory()
            except Exception: after=None
            return {'status':status,'warning':warning,'thread_id':thread_id,'request_mode':request_mode,
                    'turn_id':turn_id,
                    'orders_before':before['orders'],'state_after':after}

    def reset_scenario(self,scenario):
        with self._lock:
            self._ensure_open()
            try: reset_scenario(self.service,scenario)
            except Exception:
                raise GraphSessionError('Reset outcome unknown or rejected. Inspect the scenario/run before retrying; do not continue an old thread after a reset.') from None
            thread_id=self.new_thread_id()
            self._show.text(f'Explicit reset complete. Use a NEW thread: {thread_id}')
            return thread_id

    def advance_clock(self,expected_date,days):
        with self._lock:
            self._ensure_open()
            if isinstance(days,bool) or not isinstance(days,int) or not 1<=days<=14: raise ValueError('Advance by 1..14 integer days')
            date.fromisoformat(expected_date)
            run_id=self.service.list_inventory()['run_id']
            try:
                # Operator cell only; the model never receives this connection or function.
                self._conn.execute('RESET ROLE')
                row=self._conn.execute('SELECT inventory.advance_clock(%s,%s,%s) AS clock_date',(run_id,expected_date,days)).fetchone()
                result=str(row['clock_date'])
            except Exception:
                raise GraphSessionError('Clock change outcome unknown or rejected; inspect the current simulated date before retrying the same compare-and-set step') from None
            finally:
                try: self._conn.execute('SET ROLE service_role')
                except Exception:
                    self._closed=True
                    self._conn.close()
                    raise GraphSessionError('Database role restoration could not be verified; connection closed. Inspect the clock after reconnecting.') from None
            self._show.text(f'Clock is {result}. Daily sales and due receipts were processed in date order.')
            return result

    def receive_due(self):
        with self._lock:
            self._ensure_open()
            try: result=receive_due(self.service)
            except Exception:
                raise GraphSessionError('Receipt outcome unknown or rejected; read current stock/orders before retrying the idempotent receipt utility') from None
            self._show.text(result)
            return result

    def outcome_checks(self,turn=None):
        """Fixed read-only operator checks; no model SQL tool or write access is added."""
        with self._lock:
            self._ensure_open()
            current=self.service.list_inventory()
            run_id=current['run_id']
            rows=self._conn.execute('''SELECT p.sku,p.cumulative_cap,coalesce(sum(l.quantity) FILTER (WHERE o.order_id IS NOT NULL),0) AS committed
                FROM inventory.products p LEFT JOIN inventory.po_lines l ON l.sku=p.sku
                LEFT JOIN inventory.purchase_orders o ON o.order_id=l.order_id AND o.run_id=%s AND o.status <> 'cancelled'
                GROUP BY p.sku,p.cumulative_cap ORDER BY p.sku''',(run_id,)).fetchall()
            notes=self._conn.execute("SELECT details->>'note' AS note FROM inventory.agent_decisions WHERE run_id=%s AND event='analysis_logged' ORDER BY decision_id",(run_id,)).fetchall()
            orders=current['orders']
            checks={'eoq_reference_100':eoq(1000,10,2)==100,
                'within_budget':dec(current['reserved'])+dec(current['spent'])<=dec(current['budget']),
                'cumulative_caps':all(r['committed']<=r['cumulative_cap'] for r in rows),
                'stable_order_keys':all(o['idempotency_key']==f"{current['scenario']}:{o['supplier_code']}" for o in orders),
                'due_by_deadline':all(not o.get('due_on') or o['due_on']<=current['deadline'] for o in orders),
                'valid_order_statuses':all(o['status'] in {'draft','sent','received','cancelled'} for o in orders)}
            if turn and turn['status']=='complete':
                parsed=[]
                for row in notes:
                    try: parsed.append(json.loads(row['note']))
                    except (ValueError,TypeError): pass
                checks['turn_evidence_logged']=any(n.get('turn_id')==turn['turn_id'] and n.get('rationale') and n.get('evidence') for n in parsed)
            if turn and turn['request_mode']=='analysis':
                checks['analysis_did_not_change_orders']=orders==turn['orders_before']
            if current['scenario']=='disruption': checks['no_delayed_north_paper_order']=all(o['supplier_code']!='NORTH' for o in orders)
            if current['scenario']=='consolidation': checks['at_most_one_order_per_supplier']=len({o['supplier_code'] for o in orders})==len(orders)
            result={'scenario':current['scenario'],'run_id':run_id,'checks':checks,
                'all_passed':all(checks.values()),'orders':orders,'available_budget':current['available_budget'],
                'audit_notes':[r['note'] for r in notes],
                'limits':'Constraint checks are not a proof of optimal planning or absence of delivery gaps. Inspect tool forecasts and the assistant rationale.'}
            self._show.text(json.dumps(result,ensure_ascii=False,indent=2))
            return result

    def close(self):
        with self._lock:
            if self._conn is not None: self._conn.close()
            if self._model_client is not None: self._model_client.close()
            # The Supabase SDK uses a synchronous HTTP session; close it without sign-out.
            sdk=getattr(self.service._client,'_sdk',None)
            if sdk is not None:
                try: sdk.postgrest.session.close()
                except Exception: pass
            self._closed=True
            self._show.text('Connections closed. Checkpoints remain; save and reuse the same thread ID to restore this run.')
