-- Accept numeric JSON values such as 100.0 after proving they are integral; reject 100.5.
CREATE OR REPLACE FUNCTION inventory.create_draft(p_run_id uuid,p_supplier text,p_lines jsonb,p_idempotency_key text,p_rationale text DEFAULT '')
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
  SELECT jsonb_agg(jsonb_build_object('sku',x->>'sku','quantity',(x->>'quantity')::numeric::integer) ORDER BY x->>'sku')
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
