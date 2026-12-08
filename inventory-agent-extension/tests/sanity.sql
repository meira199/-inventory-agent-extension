WITH demo_tables AS (
  SELECT c.oid,n.nspname,c.relname,c.relrowsecurity,c.relforcerowsecurity
  FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE n.nspname IN ('inventory','inventory_checkpoints') AND c.relkind='r'
), demo_functions AS (
  SELECT p.oid,p.proname,p.prosecdef,p.proconfig,n.nspname
  FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
  WHERE n.nspname='inventory' OR (n.nspname='public' AND p.proname LIKE 'inventory\_%' ESCAPE '\')
), unindexed AS (
  SELECT c.conname FROM pg_constraint c JOIN demo_tables t ON t.oid=c.conrelid
  WHERE c.contype='f' AND NOT EXISTS(
    SELECT 1 FROM pg_index i WHERE i.indrelid=c.conrelid AND i.indisvalid AND i.indpred IS NULL
    AND c.conkey <@ (i.indkey::smallint[])[0:cardinality(c.conkey)-1]
  )
)
SELECT jsonb_build_object(
  'products',(SELECT count(*) FROM inventory.products),
  'suppliers',(SELECT count(*) FROM inventory.suppliers),
  'supplier_products',(SELECT count(*) FROM inventory.supplier_products),
  'dual_source_skus',(SELECT count(*) FROM (SELECT sku FROM inventory.supplier_products GROUP BY sku HAVING count(*)=2) x),
  'sales_rows',(SELECT count(*) FROM inventory.sales_history),
  'days_per_sku',(SELECT jsonb_object_agg(sku,n) FROM (SELECT sku,count(*) n FROM inventory.sales_history GROUP BY sku) x),
  'messages',(SELECT count(*) FROM inventory.supplier_messages),
  'price_breaks',(SELECT count(*) FROM inventory.price_breaks),
  'state',(SELECT to_jsonb(s) FROM inventory.demo_state s),
  'active_skus',(SELECT jsonb_agg(sku ORDER BY sku) FROM inventory.products WHERE active),
  'orders',(SELECT count(*) FROM inventory.purchase_orders),
  'decisions',(SELECT count(*) FROM inventory.agent_decisions),
  'demo_tables',(SELECT count(*) FROM demo_tables),
  'rls_enabled_and_forced',(SELECT bool_and(relrowsecurity AND relforcerowsecurity) FROM demo_tables),
  'client_table_privilege_leaks',(SELECT count(*) FROM demo_tables t CROSS JOIN (VALUES('anon'),('authenticated')) r(role_name)
    WHERE has_table_privilege(r.role_name,t.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')),
  'client_function_privilege_leaks',(SELECT count(*) FROM demo_functions f CROSS JOIN (VALUES('anon'),('authenticated')) r(role_name)
    WHERE has_function_privilege(r.role_name,f.oid,'EXECUTE')),
  'all_demo_functions_security_invoker',(SELECT bool_and(NOT prosecdef) FROM demo_functions),
  'public_rpc_count',(SELECT count(*) FROM demo_functions WHERE nspname='public'),
  'public_rpcs_service_executable',(SELECT bool_and(has_function_privilege('service_role',oid,'EXECUTE')) FROM demo_functions WHERE nspname='public'),
  'admin_reset_service_executable',has_function_privilege('service_role','inventory.reset_demo(text)','EXECUTE'),
  'admin_clock_service_executable',has_function_privilege('service_role','inventory.advance_clock(uuid,date,integer)','EXECUTE'),
  'unindexed_foreign_keys',(SELECT count(*) FROM unindexed),
  'invalid_indexes',(SELECT count(*) FROM pg_index i JOIN demo_tables t ON t.oid=i.indrelid WHERE NOT i.indisvalid),
  'checkpoint_versions',(SELECT jsonb_agg(v ORDER BY v) FROM inventory_checkpoints.checkpoint_migrations)
) AS sanity;
