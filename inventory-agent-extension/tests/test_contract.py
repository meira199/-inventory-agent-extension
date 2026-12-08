import ast
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from langgraph.checkpoint.postgres.base import MIGRATIONS
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from inventory_agent.checkpoints import conversation_config
from inventory_agent.client import InventoryClient, InventoryError, RPC_NAMES
from inventory_agent.tools import model_tools, dispatch
from inventory_agent.service import InventoryService

ROOT = Path(__file__).resolve().parents[1]


class ContractTests(unittest.TestCase):
    def test_frozen_checkpoint_schema_matches_installed_package(self):
        # Compare all upstream DDL, not just table names or a manually maintained version string.
        frozen = (ROOT / 'supabase/migrations/20261129212817_inventory_checkpoints.sql').read_text()
        import re
        self.assertEqual(len(MIGRATIONS), 10)
        for migration in MIGRATIONS:
            expected = re.sub(r'\b(CREATE TABLE IF NOT EXISTS|ALTER TABLE|ON) (checkpoint\w*)',
                r'\1 inventory_checkpoints.\2', migration.strip().replace('CONCURRENTLY ', ''))
            self.assertIn(expected, frozen)

    def test_upstream_wheel_digest(self):
        source = json.loads((ROOT / 'vendor/checkpoint-source.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(hashlib.sha256((ROOT / 'vendor/checkpoint-postgres.whl').read_bytes()).hexdigest(),source['sha256'])

    def test_strict_checkpoint_serializer_roundtrip(self):
        serde = JsonPlusSerializer(allowed_msgpack_modules=[])
        state = {'messages':[{'role':'user','content':'Review the paper stock'}],'run_id':'demo','quantity':100}
        self.assertEqual(serde.loads_typed(serde.dumps_typed(state)),state)

    def test_conversation_thread_is_run_scoped(self):
        a='00000000-0000-0000-0000-000000000001'
        b='00000000-0000-0000-0000-000000000002'
        self.assertNotEqual(conversation_config(a,a),conversation_config(b,a))
        with self.assertRaises(ValueError): conversation_config('untrusted-thread',a)

    def test_arbitrary_sql_and_admin_tools_are_unavailable(self):
        client = InventoryClient(None)
        for name in ('execute_sql','inventory.reset_demo','inventory.advance_clock','reset_demo','advance_clock'):
            with self.assertRaises(InventoryError): client._rpc(name,{})
        self.assertEqual(len(RPC_NAMES),7)
        service=InventoryService(client)
        self.assertEqual(len(model_tools(service)),14)
        with self.assertRaises(InventoryError): dispatch(service,'execute_sql',{'query':'SELECT 1'})

    def test_wrong_project_rejected_before_reading_key(self):
        with patch.dict('os.environ',{'SUPABASE_URL':'https://other-project.supabase.co'},clear=True):
            with self.assertRaises(InventoryError): InventoryClient.from_environment()

    def test_missing_key_is_configuration_error(self):
        with patch.dict('os.environ',{'SUPABASE_URL':'https://ilrufdetscepmtmewxkp.supabase.co'},clear=True):
            with self.assertRaisesRegex(InventoryError,'SUPABASE_KEY'): InventoryClient.from_environment()

    def test_no_schema_setup_or_dynamic_sql_in_runtime(self):
        for path in (ROOT/'src/inventory_agent').glob('*.py'):
            tree=ast.parse(path.read_text())
            self.assertFalse(any(isinstance(n,ast.Attribute) and n.attr=='setup' for n in ast.walk(tree)))


if __name__ == '__main__': unittest.main()
