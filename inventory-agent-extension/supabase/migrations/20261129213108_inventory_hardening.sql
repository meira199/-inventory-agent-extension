-- Cover the composite order FK, and make client-role denial explicit and restrictive.
CREATE INDEX po_lines_order_supplier_idx ON inventory.po_lines(order_id,supplier_code);
DO $$ DECLARE t record; BEGIN
  FOR t IN SELECT schemaname,tablename FROM pg_tables
    WHERE schemaname IN ('inventory','inventory_checkpoints') LOOP
    EXECUTE format('CREATE POLICY deny_client_roles ON %I.%I AS RESTRICTIVE FOR ALL TO anon,authenticated USING (false) WITH CHECK (false)',t.schemaname,t.tablename);
  END LOOP;
END $$;
-- Prepare the budget scenario for the concurrent-reservation verification.
SELECT inventory.reset_demo('budget');
