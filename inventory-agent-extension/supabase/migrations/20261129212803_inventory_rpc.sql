CREATE FUNCTION inventory.order_document(p_order_id uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
  SELECT to_jsonb(o)-'canonical_payload' || jsonb_build_object('lines',(
    SELECT jsonb_agg(to_jsonb(l)-'order_id' ORDER BY l.sku) FROM inventory.po_lines l WHERE l.order_id=o.order_id))
  FROM inventory.purchase_orders o WHERE o.order_id=p_order_id
$$;

CREATE FUNCTION inventory.create_draft(p_run_id uuid,p_supplier text,p_lines jsonb,p_idempotency_key text,p_rationale text DEFAULT '')
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE
  s inventory.demo_state; sup inventory.suppliers; offer inventory.supplier_products;
  prod inventory.products; existing inventory.purchase_orders; line jsonb;
  canonical jsonb; normalized jsonb; payload jsonb; q numeric; committed bigint;
  price numeric(12,2); merch numeric(12,2):=0; shipping numeric(12,2); total_cost numeric(12,2);
  max_lead integer:=0; oid uuid; calculated jsonb:='[]'::jsonb;
BEGIN
  SELECT * INTO s FROM inventory.demo_state WHERE run_id=p_run_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  IF p_idempotency_key IS NULL OR length(p_idempotency_key) NOT BETWEEN 1 AND 128 THEN
    RAISE EXCEPTION 'idempotency key must contain 1..128 characters' USING ERRCODE='22023'; END IF;
  IF p_rationale IS NULL OR length(p_rationale)>4000 THEN RAISE EXCEPTION 'invalid rationale' USING ERRCODE='22023'; END IF;
  IF p_lines IS NULL OR jsonb_typeof(p_lines)<>'array' THEN
    RAISE EXCEPTION 'lines must be an array' USING ERRCODE='22023'; END IF;
  IF jsonb_array_length(p_lines) NOT BETWEEN 1 AND 12 THEN
    RAISE EXCEPTION 'provide 1..12 lines' USING ERRCODE='22023'; END IF;
  FOR line IN SELECT value FROM jsonb_array_elements(p_lines) LOOP
    IF jsonb_typeof(line)<>'object' OR NOT (line ?& ARRAY['sku','quantity'])
       OR (line-ARRAY['sku','quantity'])<>'{}'::jsonb
       OR jsonb_typeof(line->'sku')<>'string' OR jsonb_typeof(line->'quantity')<>'number' THEN
      RAISE EXCEPTION 'each line must contain only sku and numeric quantity' USING ERRCODE='22023'; END IF;
    q:=(line->>'quantity')::numeric;
    IF q<>trunc(q) OR q<=0 OR q>2147483647 THEN
      RAISE EXCEPTION 'quantity must be a positive integer' USING ERRCODE='22023'; END IF;
  END LOOP;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(p_lines) x GROUP BY x->>'sku' HAVING count(*)>1) THEN
    RAISE EXCEPTION 'duplicate SKU lines' USING ERRCODE='22023'; END IF;
  SELECT jsonb_agg(jsonb_build_object('sku',x->>'sku','quantity',(x->>'quantity')::integer) ORDER BY x->>'sku')
    INTO normalized FROM jsonb_array_elements(p_lines) x;
  payload:=jsonb_build_object('supplier',p_supplier,'lines',normalized,'rationale',p_rationale);
  SELECT * INTO existing FROM inventory.purchase_orders WHERE run_id=p_run_id AND idempotency_key=p_idempotency_key;
  IF FOUND THEN
    IF existing.canonical_payload<>payload THEN
      RAISE EXCEPTION 'idempotency key reused with changed payload' USING ERRCODE='22023'; END IF;
    RETURN inventory.order_document(existing.order_id);
  END IF;
  SELECT * INTO sup FROM inventory.suppliers WHERE supplier_code=p_supplier;
  IF NOT FOUND THEN RAISE EXCEPTION 'unknown supplier' USING ERRCODE='22023'; END IF;
  FOR line IN SELECT value FROM jsonb_array_elements(normalized) LOOP
    q:=(line->>'quantity')::integer;
    SELECT * INTO prod FROM inventory.products WHERE sku=line->>'sku' AND active;
    IF NOT FOUND THEN RAISE EXCEPTION 'SKU is not active in this scenario' USING ERRCODE='22023'; END IF;
    SELECT * INTO offer FROM inventory.supplier_products WHERE supplier_code=p_supplier AND sku=prod.sku;
    IF NOT FOUND THEN RAISE EXCEPTION 'supplier does not offer SKU' USING ERRCODE='22023'; END IF;
    IF q<offer.moq OR mod(q,offer.pack_size)<>0 THEN
      RAISE EXCEPTION 'invalid pack size or MOQ for %',prod.sku USING ERRCODE='22023'; END IF;
    SELECT coalesce(sum(l.quantity),0) INTO committed FROM inventory.po_lines l
      JOIN inventory.purchase_orders o USING(order_id) WHERE o.run_id=p_run_id AND l.sku=prod.sku;
    IF committed+q>prod.cumulative_cap THEN
      RAISE EXCEPTION 'cumulative SKU cap exceeded for %',prod.sku USING ERRCODE='22023'; END IF;
    -- All-unit tier: the highest qualifying threshold sets the price for EVERY unit.
    SELECT b.unit_price INTO price FROM inventory.price_breaks b
      WHERE b.supplier_code=p_supplier AND b.sku=prod.sku AND b.min_quantity<=q
      ORDER BY b.min_quantity DESC LIMIT 1;
    price:=coalesce(price,offer.unit_price);
    merch:=merch+q*price;
    max_lead:=greatest(max_lead,offer.effective_lead_days);
    calculated:=calculated || jsonb_build_array(jsonb_build_object('sku',prod.sku,'quantity',q,
      'unit_price',price,'line_total',q*price,'lead_days',offer.effective_lead_days));
  END LOOP;
  IF merch<sup.minimum_merchandise THEN RAISE EXCEPTION 'supplier minimum merchandise not met' USING ERRCODE='22023'; END IF;
  IF s.clock_date+max_lead>s.deadline THEN RAISE EXCEPTION 'order would arrive after scenario deadline' USING ERRCODE='22023'; END IF;
  shipping:=CASE WHEN merch>=sup.free_shipping_threshold THEN 0 ELSE sup.shipping_fee END;
  total_cost:=merch+sup.ordering_fee+shipping;
  IF s.reserved+s.spent+total_cost>s.budget THEN RAISE EXCEPTION 'shared budget exceeded' USING ERRCODE='22023'; END IF;
  INSERT INTO inventory.purchase_orders(run_id,supplier_code,idempotency_key,canonical_payload,created_on,merchandise,ordering_fee,shipping_fee,total)
    VALUES(p_run_id,p_supplier,p_idempotency_key,payload,s.clock_date,merch,sup.ordering_fee,shipping,total_cost) RETURNING order_id INTO oid;
  INSERT INTO inventory.po_lines(order_id,supplier_code,sku,quantity,unit_price,line_total,lead_days)
    SELECT oid,p_supplier,x.sku,x.quantity,x.unit_price,x.line_total,x.lead_days
    FROM jsonb_to_recordset(calculated) AS x(sku text,quantity integer,unit_price numeric,line_total numeric,lead_days integer);
  UPDATE inventory.demo_state SET reserved=reserved+total_cost WHERE singleton;
  INSERT INTO inventory.agent_decisions(run_id,order_id,simulated_on,event,details)
    VALUES(p_run_id,oid,s.clock_date,'draft_created',jsonb_build_object('rationale',p_rationale,'payload',payload,'reserved',total_cost));
  RETURN inventory.order_document(oid);
END $$;

CREATE FUNCTION inventory.send_order(p_run_id uuid,p_order_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE s inventory.demo_state; o inventory.purchase_orders; lead integer;
BEGIN
  SELECT * INTO s FROM inventory.demo_state WHERE run_id=p_run_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  SELECT * INTO o FROM inventory.purchase_orders WHERE order_id=p_order_id AND run_id=p_run_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'unknown order in this run' USING ERRCODE='22023'; END IF;
  IF o.status IN ('sent','received') THEN RETURN inventory.order_document(p_order_id); END IF;
  SELECT max(lead_days) INTO lead FROM inventory.po_lines WHERE order_id=p_order_id;
  IF s.clock_date+lead>s.deadline THEN RAISE EXCEPTION 'order would arrive after scenario deadline' USING ERRCODE='22023'; END IF;
  UPDATE inventory.purchase_orders SET status='sent',sent_on=s.clock_date,due_on=s.clock_date+lead WHERE order_id=p_order_id;
  UPDATE inventory.demo_state SET reserved=reserved-o.total,spent=spent+o.total WHERE singleton;
  INSERT INTO inventory.agent_decisions(run_id,order_id,simulated_on,event,details)
    VALUES(p_run_id,p_order_id,s.clock_date,'order_sent',jsonb_build_object('simulated',true,'total',o.total));
  RETURN inventory.order_document(p_order_id);
END $$;

CREATE FUNCTION inventory.receive_due(p_run_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE s inventory.demo_state; o inventory.purchase_orders; ids jsonb:='[]'::jsonb;
BEGIN
  SELECT * INTO s FROM inventory.demo_state WHERE run_id=p_run_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  FOR o IN SELECT * FROM inventory.purchase_orders WHERE run_id=p_run_id AND status='sent' AND due_on<=s.clock_date ORDER BY order_id LOOP
    UPDATE inventory.stock st SET on_hand=st.on_hand+l.quantity FROM inventory.po_lines l WHERE l.order_id=o.order_id AND l.sku=st.sku;
    UPDATE inventory.purchase_orders SET status='received',received_on=s.clock_date WHERE order_id=o.order_id;
    INSERT INTO inventory.agent_decisions(run_id,order_id,simulated_on,event,details)
      VALUES(p_run_id,o.order_id,s.clock_date,'order_received',jsonb_build_object('due_on',o.due_on));
    ids:=ids || to_jsonb(o.order_id);
  END LOOP;
  RETURN jsonb_build_object('received_order_ids',ids,'clock_date',s.clock_date);
END $$;

CREATE FUNCTION inventory.advance_clock(p_run_id uuid,p_expected_date date,p_days integer) RETURNS date
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE s inventory.demo_state;
BEGIN
  SELECT * INTO s FROM inventory.demo_state WHERE run_id=p_run_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  IF p_expected_date IS DISTINCT FROM s.clock_date THEN RAISE EXCEPTION 'clock compare-and-set failed' USING ERRCODE='22023'; END IF;
  IF p_days IS NULL OR p_days<1 OR p_days>14 OR s.clock_date+p_days>s.deadline THEN
    RAISE EXCEPTION 'clock advancement must stay within the exercise deadline' USING ERRCODE='22023'; END IF;
  -- Explicit passage of time consumes baseline demand for active SKUs, flooring at zero.
  UPDATE inventory.stock st SET on_hand=greatest(0,st.on_hand-p.daily_demand*p_days)
    FROM inventory.products p WHERE st.sku=p.sku AND p.active;
  UPDATE inventory.demo_state SET clock_date=clock_date+p_days WHERE singleton;
  RETURN s.clock_date+p_days;
END $$;

CREATE FUNCTION public.inventory_get_state() RETURNS jsonb
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
  SELECT jsonb_build_object('state',to_jsonb(s),'available_budget',s.budget-s.reserved-s.spent,
    'products',(SELECT jsonb_agg(to_jsonb(p)||jsonb_build_object('on_hand',st.on_hand,
      'on_order',(SELECT coalesce(sum(l.quantity),0) FROM inventory.po_lines l JOIN inventory.purchase_orders o USING(order_id)
        WHERE l.sku=p.sku AND o.run_id=s.run_id AND o.status='sent'),
      'committed_units',(SELECT coalesce(sum(l.quantity),0) FROM inventory.po_lines l JOIN inventory.purchase_orders o USING(order_id)
        WHERE l.sku=p.sku AND o.run_id=s.run_id)) ORDER BY p.sku)
      FROM inventory.products p JOIN inventory.stock st USING(sku) WHERE p.active),
    'suppliers',(SELECT jsonb_agg(to_jsonb(sup) ORDER BY sup.supplier_code) FROM inventory.suppliers sup),
    'offers',(SELECT jsonb_agg(to_jsonb(sp) ORDER BY sp.supplier_code,sp.sku) FROM inventory.supplier_products sp
      JOIN inventory.products p USING(sku) WHERE p.active),
    'price_breaks',(SELECT coalesce(jsonb_agg(to_jsonb(b) ORDER BY b.supplier_code,b.sku,b.min_quantity),'[]'::jsonb)
      FROM inventory.price_breaks b JOIN inventory.products p USING(sku) WHERE p.active),
    'orders',(SELECT coalesce(jsonb_agg(inventory.order_document(o.order_id) ORDER BY o.created_on,o.order_id),'[]'::jsonb)
      FROM inventory.purchase_orders o WHERE o.run_id=s.run_id)) FROM inventory.demo_state s
$$;

CREATE FUNCTION public.inventory_get_sales(p_run_id uuid,p_sku text,p_days integer DEFAULT 180) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE result jsonb;
BEGIN
  IF NOT EXISTS(SELECT 1 FROM inventory.demo_state WHERE run_id=p_run_id) THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  IF p_days IS NULL OR p_days NOT BETWEEN 1 AND 180 THEN RAISE EXCEPTION 'days must be 1..180' USING ERRCODE='22023'; END IF;
  IF NOT EXISTS(SELECT 1 FROM inventory.products WHERE sku=p_sku AND active) THEN RAISE EXCEPTION 'SKU is not active in this scenario' USING ERRCODE='22023'; END IF;
  SELECT coalesce(jsonb_agg(to_jsonb(h) ORDER BY h.sale_date),'[]'::jsonb) INTO result FROM inventory.sales_history h
    WHERE h.sku=p_sku AND h.sale_date>=date '2026-03-01'-p_days;
  RETURN result;
END $$;

CREATE FUNCTION public.inventory_get_messages(p_run_id uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE scenario_name text; result jsonb;
BEGIN
  SELECT scenario INTO scenario_name FROM inventory.demo_state WHERE run_id=p_run_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  SELECT coalesce(jsonb_agg(to_jsonb(m) ORDER BY m.message_code),'[]'::jsonb) INTO result
    FROM inventory.supplier_messages m WHERE m.scenario=scenario_name;
  RETURN result;
END $$;

CREATE FUNCTION public.inventory_create_draft(p_run_id uuid,p_supplier text,p_lines jsonb,p_idempotency_key text,p_rationale text DEFAULT '') RETURNS jsonb
LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
  SELECT inventory.create_draft(p_run_id,p_supplier,p_lines,p_idempotency_key,p_rationale)
$$;
CREATE FUNCTION public.inventory_send_order(p_run_id uuid,p_order_id uuid) RETURNS jsonb
LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$ SELECT inventory.send_order(p_run_id,p_order_id) $$;
CREATE FUNCTION public.inventory_receive_due(p_run_id uuid) RETURNS jsonb
LANGUAGE sql VOLATILE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$ SELECT inventory.receive_due(p_run_id) $$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA inventory FROM PUBLIC,anon,authenticated,service_role;
GRANT EXECUTE ON FUNCTION inventory.order_document(uuid),inventory.create_draft(uuid,text,jsonb,text,text),
  inventory.send_order(uuid,uuid),inventory.receive_due(uuid) TO service_role;
REVOKE ALL ON FUNCTION public.inventory_get_state(),public.inventory_get_sales(uuid,text,integer),
  public.inventory_get_messages(uuid),public.inventory_create_draft(uuid,text,jsonb,text,text),
  public.inventory_send_order(uuid,uuid),public.inventory_receive_due(uuid) FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION public.inventory_get_state(),public.inventory_get_sales(uuid,text,integer),
  public.inventory_get_messages(uuid),public.inventory_create_draft(uuid,text,jsonb,text,text),
  public.inventory_send_order(uuid,uuid),public.inventory_receive_due(uuid) TO service_role;
NOTIFY pgrst, 'reload schema';
