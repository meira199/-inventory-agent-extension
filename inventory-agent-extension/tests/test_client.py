import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from inventory_agent.client import InventoryClient,InventoryError,PROJECT_URL
from postgrest.exceptions import APIError

class ClientTests(unittest.TestCase):
    def test_real_sync_sdk_initializes_with_public_options_without_network(self):
        import httpx
        from supabase import ClientOptions
        with patch('httpx.Client.send',side_effect=AssertionError('Unexpected network')) as send:
            client=InventoryClient.from_configuration(PROJECT_URL,'unit-test-placeholder')
            try:
                self.assertIsInstance(client._sdk.options,ClientOptions)
                self.assertFalse(client._sdk.options.persist_session)
                self.assertFalse(client._sdk.options.auto_refresh_token)
                self.assertIsInstance(client._sdk.postgrest.session,httpx.Client)
                send.assert_not_called()
            finally: client._sdk.postgrest.session.close()
    def test_environment_configuration_uses_supabase_sdk(self):
        sdk=Mock()
        with patch.dict('os.environ',{'SUPABASE_URL':PROJECT_URL,'SUPABASE_KEY':'unit-test-placeholder'},clear=True),patch('inventory_agent.client.create_client',return_value=sdk) as factory:
            client=InventoryClient.from_environment()
        self.assertIs(client._sdk,sdk)
        self.assertEqual(factory.call_args.args,(PROJECT_URL,'unit-test-placeholder'))
        self.assertNotIn('unit-test-placeholder',repr(client))
    def test_colab_secrets_fallback(self):
        colab=types.ModuleType('google.colab')
        colab.userdata=SimpleNamespace(get=lambda name:{'SUPABASE_URL':PROJECT_URL,'SUPABASE_KEY':'colab-test-placeholder'}[name])
        with patch.dict('os.environ',{},clear=True),patch.dict(sys.modules,{'google.colab':colab}),patch('inventory_agent.client.create_client') as factory:
            InventoryClient.from_environment()
        self.assertEqual(factory.call_args.args[0],PROJECT_URL)
    def test_runtime_write_uses_only_named_rpc(self):
        sdk=Mock(); sdk.rpc.return_value.execute.return_value.data={'status':'draft'}
        client=InventoryClient(sdk)
        run='00000000-0000-0000-0000-000000000001'
        client.create_draft(run,'DESK',[{'sku':'PENS-BLUE','quantity':100}],'key')
        sdk.rpc.assert_called_once_with('inventory_create_draft',{'p_run_id':run,'p_supplier':'DESK',
            'p_lines':[{'sku':'PENS-BLUE','quantity':100}],'p_idempotency_key':'key','p_rationale':''})
        sdk.table.assert_not_called()
    def test_notebook_rpcs_are_outside_model_rpc_allowlist(self):
        client=InventoryClient(Mock())
        for name in ('inventory_reset_scenario','inventory_receive_due','execute_sql'):
            with self.assertRaises(InventoryError): client._rpc(name,{})
    def test_transport_errors_and_configuration_errors_are_redacted(self):
        sdk=Mock(); sdk.rpc.side_effect=RuntimeError('private diagnostic text')
        with self.assertRaises(InventoryError) as caught: InventoryClient(sdk).get_state()
        self.assertNotIn('private diagnostic',str(caught.exception))

    def test_business_rejection_is_useful_without_echoing_arbitrary_text(self):
        sdk=Mock()
        sdk.rpc.side_effect=APIError({'message':'cumulative SKU cap exceeded for private diagnostic text','code':'22023','details':None,'hint':None})
        with self.assertRaises(InventoryError) as caught: InventoryClient(sdk).get_state()
        self.assertIn('cumulative SKU cap exceeded',str(caught.exception))
        self.assertNotIn('private diagnostic',str(caught.exception))
        with patch.dict('os.environ',{'SUPABASE_URL':PROJECT_URL,'SUPABASE_KEY':'unit-test-placeholder'},clear=True),patch('inventory_agent.client.create_client',side_effect=RuntimeError('private diagnostic text')):
            with self.assertRaises(InventoryError) as caught: InventoryClient.from_environment()
        self.assertNotIn('private diagnostic',str(caught.exception))

if __name__=='__main__': unittest.main()
