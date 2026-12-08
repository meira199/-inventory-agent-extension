-- Stage 2: narrow service-role RPCs for decision logging and notebook reset.
-- No data reset is performed by this migration.
ALTER TABLE inventory.agent_decisions DROP CONSTRAINT agent_decisions_event_check;
ALTER TABLE inventory.agent_decisions ADD CONSTRAINT agent_decisions_event_check
  CHECK (event IN ('draft_created','order_sent','order_received','analysis_logged'));
CREATE FUNCTION public.inventory_log_decision(p_run_id uuid,p_note text,p_order_id uuid DEFAULT NULL)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE s inventory.demo_state; result inventory.agent_decisions;
BEGIN
  SELECT * INTO s FROM inventory.demo_state WHERE run_id=p_run_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  IF p_note IS NULL OR length(btrim(p_note)) NOT BETWEEN 1 AND 4000 THEN
    RAISE EXCEPTION 'decision note must contain 1..4000 characters' USING ERRCODE='22023'; END IF;
  IF p_order_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM inventory.purchase_orders WHERE order_id=p_order_id AND run_id=p_run_id) THEN
    RAISE EXCEPTION 'unknown order in this run' USING ERRCODE='22023'; END IF;
  INSERT INTO inventory.agent_decisions(run_id,order_id,simulated_on,event,details)
    VALUES(p_run_id,p_order_id,s.clock_date,'analysis_logged',jsonb_build_object('note',p_note)) RETURNING * INTO result;
  RETURN to_jsonb(result);
END $$;
-- Notebook-only utility: never register it as a model tool.
CREATE FUNCTION public.inventory_reset_scenario(p_scenario text) RETURNS uuid
LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
  SELECT inventory.reset_demo(p_scenario)
$$;
REVOKE ALL ON FUNCTION public.inventory_log_decision(uuid,text,uuid),public.inventory_reset_scenario(text)
  FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.inventory_log_decision(uuid,text,uuid),public.inventory_reset_scenario(text),
  inventory.reset_demo(text) TO service_role;
-- Clock advancement remains database-admin-only.
NOTIFY pgrst, 'reload schema';
