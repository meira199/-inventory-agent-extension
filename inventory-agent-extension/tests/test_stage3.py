import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock
import nbformat
from inventory_agent.client import InventoryClient,InventoryWriteOutcomeUnknown
from inventory_agent.persistence import ColabConfiguration,SafeTranscript,SessionConfigurationError,validate_session_uri
from inventory_agent.agent import OpenAIInventoryModel
from inventory_agent.service import InventoryService
from inventory_agent.tools import model_tools
from langchain_core.messages import HumanMessage
from support import FakeGateway

ROOT=Path(__file__).resolve().parents[1]
NOTEBOOK=ROOT/'notebooks/inventory_agent_stage3.ipynb'

class Stage3NotebookTests(unittest.TestCase):
    def test_actual_openai_sdk_probe_uses_only_selected_model_and_tool_fields(self):
        import httpx as httpx2
        from openai import OpenAI
        requests=[]
        selected='configured-test-model'
        def handler(request):
            if request.url.path.endswith('/models/'+selected):
                return httpx2.Response(200,json={'id':selected,'object':'model','created':0,'owned_by':'unit-test'})
            payload=json.loads(request.content)
            requests.append(payload)
            return httpx2.Response(200,json={'id':'unit-chat','object':'chat.completion','created':0,'model':selected,
                'choices':[{'index':0,'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
                    'tool_calls':[{'id':'probe-call','type':'function','function':{'name':'list_inventory','arguments':'{}'}}]}}]})
        http=httpx2.Client(transport=httpx2.MockTransport(handler))
        sdk=OpenAI(api_key='unit-test-placeholder',http_client=http,timeout=45,max_retries=2)
        try:
            service=InventoryService(FakeGateway())
            model=OpenAIInventoryModel(sdk,selected)
            self.assertTrue(model.validate_access(model_tools(service),service,lambda m:None))
            model.invoke([HumanMessage(content='Read current inventory.')])
            self.assertEqual(requests[0]['model'],selected)
            self.assertEqual(set(requests[0]),{'model','messages','tools','tool_choice'})
            self.assertEqual(len(requests[0]['tools']),14)
            self.assertEqual(set(requests[1]),{'model','messages','tools'})
            self.assertTrue(all('reasoning_effort' not in body and 'temperature' not in body for body in requests))
        finally: sdk.close()

    def test_gpt_6_luna_probe_and_regular_calls_send_verified_reasoning_setting(self):
        import httpx as httpx2
        from openai import OpenAI
        requests=[]
        model_lookups=[]
        # Configuration still selects the model through the Colab Secret loader.
        secrets={'OPENAI_API_KEY':'unit-test-placeholder','OPENAI_MODEL':'gpt-6-luna',
            'SUPABASE_URL':'https://ilrufdetscepmtmewxkp.supabase.co','SUPABASE_KEY':'unit-test-placeholder',
            'SUPABASE_DB_URI':'postgresql://postgres.ilrufdetscepmtmewxkp:unit-test-placeholder@aws-0-test.pooler.supabase.com:5432/postgres?sslmode=require'}
        cfg=ColabConfiguration.load(secrets.__getitem__)
        def handler(request):
            if '/models/' in request.url.path:
                model_lookups.append(request.url.path.rsplit('/',1)[-1])
                return httpx2.Response(200,json={'id':cfg.openai_model,'object':'model','created':0,'owned_by':'unit-test'})
            body=json.loads(request.content)
            requests.append(body)
            return httpx2.Response(200,json={'id':'unit-chat','object':'chat.completion','created':0,'model':cfg.openai_model,
                'choices':[{'index':0,'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
                    'tool_calls':[{'id':'probe-call','type':'function','function':{'name':'list_inventory','arguments':'{}'}}]}}]})
        sdk=OpenAI(api_key=cfg.openai_api_key,http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),timeout=45,max_retries=2)
        try:
            service=InventoryService(FakeGateway())
            model=OpenAIInventoryModel(sdk,cfg.openai_model)
            self.assertTrue(model.validate_access(model_tools(service),service,lambda m:None))
            model.invoke([HumanMessage(content='Continue the inventory conversation.')])
            self.assertEqual(model_lookups,['gpt-6-luna'])
            self.assertEqual(len(requests),2)
            for body in requests:
                self.assertEqual(body['model'],cfg.openai_model)
                self.assertEqual(body['reasoning_effort'],'none')
                self.assertEqual(len(body['tools']),14)
                self.assertNotIn('temperature',body)
            self.assertEqual(set(requests[0]),{'model','messages','tools','reasoning_effort','tool_choice'})
            self.assertEqual(set(requests[1]),{'model','messages','tools','reasoning_effort'})
        finally: sdk.close()

    def test_notebook_is_synchronized_valid_and_output_free(self):
        result=subprocess.run([sys.executable,str(ROOT/'scripts/build_colab.py'),'--check'],capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        nb=nbformat.read(NOTEBOOK,as_version=4); nbformat.validate(nb)
        for cell in nb.cells:
            if cell.cell_type!='code': continue
            self.assertIsNone(cell.execution_count); self.assertEqual(cell.outputs,[])
            tree=ast.parse(cell.source)
            for node in ast.walk(tree):
                if isinstance(node,ast.ImportFrom):
                    self.assertEqual(node.level,0)
                    self.assertFalse((node.module or '').startswith('inventory_agent'))
        setup=next(c.source for c in nb.cells if 'dependency-setup' in c.metadata.get('tags',[]))
        self.assertIn('PINNED_REQUIREMENTS',setup)
        self.assertNotIn('git clone',setup)

    def test_inline_graph_in_isolated_python_without_checkout_imports(self):
        with tempfile.TemporaryDirectory() as empty:
            env={k:v for k,v in os.environ.items() if k not in {'PYTHONPATH','OPENAI_API_KEY','SUPABASE_KEY','SUPABASE_DB_URI'}}
            process=subprocess.run([sys.executable,'-I',str(ROOT/'tests/inline_stage3_runner.py'),str(NOTEBOOK)],
                cwd=empty,env=env,capture_output=True,text=True,timeout=60)
        self.assertEqual(process.returncode,0,process.stdout+process.stderr)
        result=json.loads(process.stdout.strip().splitlines()[-1])
        self.assertFalse(result['repository_modules_available'])
        self.assertEqual(result['paid_model_calls'],0)
        self.assertGreaterEqual(len(result['checks']),9)

    def test_ambiguous_rpc_write_is_not_reported_as_failure(self):
        sdk=Mock(); sdk.rpc.side_effect=TimeoutError('private transport diagnostic')
        with self.assertRaises(InventoryWriteOutcomeUnknown) as caught:
            InventoryClient(sdk).create_draft('00000000-0000-0000-0000-000000000001','NORTH',[], 'stable')
        self.assertIn('may have committed',str(caught.exception))
        self.assertNotIn('private transport',str(caught.exception))

    def test_session_uri_requires_selected_pooler_ssl_and_port(self):
        valid='postgresql://postgres.ilrufdetscepmtmewxkp:unit-test-placeholder@aws-0-test.pooler.supabase.com:5432/postgres?sslmode=require'
        self.assertEqual(validate_session_uri(valid)['port'],'5432')
        for invalid in (valid.replace(':5432',':6543'),valid.replace('sslmode=require','sslmode=disable'),
            valid.replace('ilrufdetscepmtmewxkp','another-project'),valid.replace('aws-0-test.pooler.supabase.com','db.ilrufdetscepmtmewxkp.supabase.co')):
            with self.assertRaises(SessionConfigurationError): validate_session_uri(invalid)

    def test_secret_redaction_and_missing_secret_diagnostic(self):
        uri='postgresql://postgres.ilrufdetscepmtmewxkp:unit-test-placeholder@aws-0-test.pooler.supabase.com:5432/postgres?sslmode=require'
        config=ColabConfiguration('test-openai-placeholder','configured-model','https://ilrufdetscepmtmewxkp.supabase.co','test-supabase-placeholder',uri)
        output=[]; transcript=SafeTranscript(config,output.append)
        transcript.text(config.openai_api_key+' '+config.supabase_key+' '+uri)
        self.assertNotIn(config.openai_api_key,output[0]); self.assertNotIn(uri,output[0])
        self.assertNotIn('unit-test-placeholder',repr(config))
        with self.assertRaisesRegex(SessionConfigurationError,'OPENAI_API_KEY'):
            ColabConfiguration.load(lambda name:None)

if __name__=='__main__': unittest.main()
