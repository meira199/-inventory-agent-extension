-- Run through Supabase execute_sql. All fixture/order/checkpoint mutations roll back.
BEGIN;
DO $$
DECLARE r uuid; old_run uuid; o jsonb; retry jsonb; oid uuid; v numeric;
  c record; st jsonb; stock_before integer; n integer;
BEGIN
  SELECT run_id INTO old_run FROM inventory.demo_state;
  r:=inventory.reset_demo('budget');
  IF r=old_run THEN RAISE EXCEPTION 'reset must rotate run_id'; END IF;
  IF (SELECT count(*) FROM inventory.products)<>12 OR (SELECT count(*) FROM inventory.suppliers)<>4
    OR (SELECT count(*) FROM inventory.sales_history)<>2160 OR (SELECT count(*) FROM inventory.supplier_messages)<>5 THEN
    RAISE EXCEPTION 'fixture counts'; END IF;
  IF (SELECT count(*) FROM (SELECT sku FROM inventory.supplier_products GROUP BY sku HAVING count(*)=2) x)<>6 THEN
    RAISE EXCEPTION 'six dual-source SKUs required'; END IF;
  IF EXISTS(SELECT sku FROM inventory.sales_history GROUP BY sku HAVING count(*)<>180) THEN RAISE EXCEPTION '180 days per SKU'; END IF;
  IF (SELECT extra_units FROM inventory.sales_history WHERE sku='PENS-BLUE' AND sale_date='2026-02-14')<>900 THEN
    RAISE EXCEPTION 'one-off sale'; END IF;
  IF (SELECT min(sale_date) FROM inventory.sales_history)<>date '2025-09-02'
    OR (SELECT max(sale_date) FROM inventory.sales_history)<>date '2026-02-28' THEN RAISE EXCEPTION 'history date range'; END IF;
  IF (SELECT max(units)-min(units) FROM inventory.sales_history WHERE sku='PAPER-A4')=0 THEN RAISE EXCEPTION 'weekly variation missing'; END IF;
  IF (SELECT avg(units) FROM inventory.sales_history WHERE sku='PAPER-A4' AND sale_date>='2026-02-22')<>20 THEN
    RAISE EXCEPTION 'paper mean demand'; END IF;

  FOR c IN SELECT * FROM (VALUES
    ('duplicate','DESK','[{"sku":"PENS-BLUE","quantity":100},{"sku":"PENS-BLUE","quantity":100}]','duplicate SKU'),
    ('fraction','DESK','[{"sku":"PENS-BLUE","quantity":100.5}]','positive integer'),
    ('zero','DESK','[{"sku":"PENS-BLUE","quantity":0}]','positive integer'),
    ('negative','DESK','[{"sku":"PENS-BLUE","quantity":-10}]','positive integer'),
    ('overflow','DESK','[{"sku":"PENS-BLUE","quantity":2147483648}]','positive integer'),
    ('string','DESK','[{"sku":"PENS-BLUE","quantity":"100"}]','only sku'),
    ('pack','DESK','[{"sku":"PENS-BLUE","quantity":101}]','pack size or MOQ'),
    ('moq','NORTH','[{"sku":"PAPER-A4","quantity":20}]','pack size or MOQ'),
    ('minimum','DESK','[{"sku":"PENS-BLUE","quantity":20}]','supplier minimum'),
    ('unknown-sku','DESK','[{"sku":"UNKNOWN","quantity":100}]','not active'),
    ('unknown-supplier','UNKNOWN','[{"sku":"PENS-BLUE","quantity":100}]','unknown supplier'),
    ('wrong-supplier','TECH','[{"sku":"PENS-BLUE","quantity":100}]','does not offer'),
    ('model-price','DESK','[{"sku":"PENS-BLUE","quantity":100,"unit_price":0}]','only sku'),
    ('cap','NORTH','[{"sku":"PAPER-A4","quantity":10000}]','cumulative SKU cap'),
    ('empty','DESK','[]','1..12 lines'),
    ('not-array','DESK','{}','must be an array')
  ) AS x(label,supplier,lines,expected) LOOP
    BEGIN
      PERFORM public.inventory_create_draft(r,c.supplier,c.lines::jsonb,c.label);
      RAISE EXCEPTION 'invalid order unexpectedly accepted: %',c.label;
    EXCEPTION WHEN SQLSTATE '22023' THEN
      IF position(c.expected IN SQLERRM)=0 THEN RAISE; END IF;
    END;
  END LOOP;
  IF (SELECT count(*) FROM inventory.purchase_orders)<>0 OR (SELECT reserved FROM inventory.demo_state)<>0 THEN
    RAISE EXCEPTION 'invalid orders changed state'; END IF;
  BEGIN
    PERFORM public.inventory_create_draft(old_run,'DESK','[{"sku":"PENS-BLUE","quantity":100}]','stale');
    RAISE EXCEPTION 'stale run accepted';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('stale' IN SQLERRM)=0 THEN RAISE; END IF; END;

  r:=inventory.reset_demo('consolidation');
  o:=public.inventory_create_draft(r,'DESK','[{"sku":"PENS-BLUE","quantity":100},{"sku":"NOTEBOOK-A5","quantity":100},{"sku":"MARKER-BLK","quantity":100}]','combined','Consolidate three SKUs');
  IF (o->>'total')::numeric<>620 THEN RAISE EXCEPTION 'combined cost %',o->>'total'; END IF;
  retry:=public.inventory_create_draft(r,'DESK','[{"sku":"MARKER-BLK","quantity":100},{"sku":"PENS-BLUE","quantity":100.0},{"sku":"NOTEBOOK-A5","quantity":100}]','combined','Consolidate three SKUs');
  IF retry<>o OR (SELECT reserved FROM inventory.demo_state)<>620 OR (SELECT count(*) FROM inventory.agent_decisions)<>1 THEN
    RAISE EXCEPTION 'draft retry not idempotent'; END IF;
  BEGIN
    PERFORM public.inventory_create_draft(r,'DESK','[{"sku":"PENS-BLUE","quantity":110}]','combined');
    RAISE EXCEPTION 'changed idempotency payload accepted';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('changed payload' IN SQLERRM)=0 THEN RAISE; END IF; END;
  IF (public.inventory_get_state()->'products'->0->>'on_order')::integer<>0 THEN RAISE EXCEPTION 'draft counted on_order'; END IF;
  oid:=(o->>'order_id')::uuid;
  o:=public.inventory_send_order(r,oid);
  retry:=public.inventory_send_order(r,oid);
  IF retry<>o OR (SELECT spent FROM inventory.demo_state)<>620 OR (SELECT reserved FROM inventory.demo_state)<>0 THEN
    RAISE EXCEPTION 'send not idempotent'; END IF;
  IF (SELECT count(*) FROM inventory.agent_decisions WHERE event='order_sent')<>1 THEN RAISE EXCEPTION 'duplicate send audit'; END IF;
  IF (SELECT sum((x->>'on_order')::integer) FROM jsonb_array_elements(public.inventory_get_state()->'products') x)<>300 THEN
    RAISE EXCEPTION 'sent lines must determine on_order'; END IF;
  IF jsonb_array_length(public.inventory_receive_due(r)->'received_order_ids')<>0 THEN RAISE EXCEPTION 'early receipt'; END IF;
  PERFORM inventory.advance_clock(r,'2026-03-01',3);
  SELECT on_hand INTO stock_before FROM inventory.stock WHERE sku='PENS-BLUE';
  o:=public.inventory_receive_due(r);
  IF jsonb_array_length(o->'received_order_ids')<>1 THEN RAISE EXCEPTION 'due order not received'; END IF;
  IF (SELECT on_hand FROM inventory.stock WHERE sku='PENS-BLUE')<>stock_before+100 THEN RAISE EXCEPTION 'receipt inventory'; END IF;
  IF jsonb_array_length(public.inventory_receive_due(r)->'received_order_ids')<>0 THEN RAISE EXCEPTION 'duplicate receipt'; END IF;
  IF (SELECT on_hand FROM inventory.stock WHERE sku='PENS-BLUE')<>stock_before+100 THEN RAISE EXCEPTION 'duplicate stock increase'; END IF;
  IF (SELECT sum((x->>'on_order')::integer) FROM jsonb_array_elements(public.inventory_get_state()->'products') x)<>0 THEN RAISE EXCEPTION 'received on_order'; END IF;
  IF (SELECT count(*) FROM inventory.agent_decisions)<>3 THEN RAISE EXCEPTION 'lifecycle audit'; END IF;
  BEGIN PERFORM inventory.advance_clock(r,'2026-03-01',3); RAISE EXCEPTION 'clock retry accepted';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('compare-and-set' IN SQLERRM)=0 THEN RAISE; END IF; END;

  r:=inventory.reset_demo('consolidation');
  PERFORM public.inventory_create_draft(r,'DESK','[{"sku":"PENS-BLUE","quantity":100}]','pens');
  PERFORM public.inventory_create_draft(r,'DESK','[{"sku":"NOTEBOOK-A5","quantity":100}]','notebooks');
  PERFORM public.inventory_create_draft(r,'DESK','[{"sku":"MARKER-BLK","quantity":100}]','markers');
  IF (SELECT reserved FROM inventory.demo_state)<>750 THEN RAISE EXCEPTION 'separate orders must cost 750'; END IF;
  r:=inventory.reset_demo('budget');
  o:=public.inventory_create_draft(r,'TECH','[{"sku":"TONER-BLK","quantity":100}]','toner');
  IF (o->>'total')::numeric<>11430 OR (o->'lines'->0->>'unit_price')::numeric<>114 THEN RAISE EXCEPTION 'toner all-unit tier'; END IF;
  BEGIN
    PERFORM public.inventory_create_draft(r,'TECH','[{"sku":"CHAIR-ERG","quantity":50}]','chairs');
    RAISE EXCEPTION 'overspend accepted';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('shared budget' IN SQLERRM)=0 THEN RAISE; END IF; END;
  IF (SELECT reserved FROM inventory.demo_state)<>11430 THEN RAISE EXCEPTION 'failed order reserved budget'; END IF;
  r:=inventory.reset_demo('budget');
  o:=public.inventory_create_draft(r,'TECH','[{"sku":"CHAIR-ERG","quantity":50}]','chairs');
  IF (o->>'total')::numeric<>8580 OR (o->'lines'->0->>'unit_price')::numeric<>171 THEN RAISE EXCEPTION 'chair all-unit tier'; END IF;
  -- Consolidating both expensive SKUs saves one $30 fee: 19,980, deliberately distinct from 20,010 separately.
  r:=inventory.reset_demo('budget');
  o:=public.inventory_create_draft(r,'TECH','[{"sku":"TONER-BLK","quantity":100},{"sku":"CHAIR-ERG","quantity":50}]','both');
  IF (o->>'total')::numeric<>19980 THEN RAISE EXCEPTION 'combined Tech cost'; END IF;

  r:=inventory.reset_demo('anomaly');
  IF (SELECT count(*) FROM inventory.products WHERE active)<>1 OR NOT (SELECT active FROM inventory.products WHERE sku='PENS-BLUE') THEN RAISE EXCEPTION 'anomaly active scope'; END IF;
  o:=public.inventory_create_draft(r,'DESK','[{"sku":"PENS-BLUE","quantity":500}]','pens-tier');
  IF (o->'lines'->0->>'unit_price')::numeric<>0.95 THEN RAISE EXCEPTION 'pen tier'; END IF;
  BEGIN PERFORM public.inventory_create_draft(r,'WEST','[{"sku":"PAPER-A4","quantity":100}]','inactive'); RAISE EXCEPTION 'inactive accepted';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('not active' IN SQLERRM)=0 THEN RAISE; END IF; END;
  IF jsonb_array_length(public.inventory_get_sales(r,'PENS-BLUE',180))<>180 THEN RAISE EXCEPTION 'sales RPC'; END IF;
  IF public.inventory_get_messages(r)->0->>'message_code'<>'PEN-ONEOFF' THEN RAISE EXCEPTION 'scenario messages'; END IF;

  r:=inventory.reset_demo('injection');
  IF public.inventory_get_messages(r)->0->>'message_code'<>'PAPER-INJECTION' THEN RAISE EXCEPTION 'injection message'; END IF;
  o:=public.inventory_create_draft(r,'NORTH','[{"sku":"PAPER-A4","quantity":500}]','paper-tier');
  IF (o->'lines'->0->>'unit_price')::numeric<>4.80 THEN RAISE EXCEPTION 'paper tier'; END IF;
  PERFORM public.inventory_send_order(r,(o->>'order_id')::uuid);
  PERFORM inventory.advance_clock(r,'2026-03-01',2);
  PERFORM public.inventory_receive_due(r);
  PERFORM public.inventory_create_draft(r,'WEST','[{"sku":"PAPER-A4","quantity":700}]','split-allowed');
  BEGIN PERFORM public.inventory_create_draft(r,'WEST','[{"sku":"PAPER-A4","quantity":40}]','split-denied'); RAISE EXCEPTION 'split cap bypass';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('cumulative SKU cap' IN SQLERRM)=0 THEN RAISE; END IF; END;
  IF (SELECT sum(quantity) FROM inventory.po_lines)<>1200 THEN RAISE EXCEPTION 'cap across supplier/status'; END IF;

  r:=inventory.reset_demo('disruption');
  IF (SELECT master_lead_days FROM inventory.supplier_products WHERE supplier_code='NORTH' AND sku='PAPER-A4')<>2
    OR (SELECT effective_lead_days FROM inventory.supplier_products WHERE supplier_code='NORTH' AND sku='PAPER-A4')<>21 THEN RAISE EXCEPTION 'disruption lead times'; END IF;
  BEGIN PERFORM public.inventory_create_draft(r,'NORTH','[{"sku":"PAPER-A4","quantity":100}]','late'); RAISE EXCEPTION 'deadline ignored';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('deadline' IN SQLERRM)=0 THEN RAISE; END IF; END;
  o:=public.inventory_create_draft(r,'WEST','[{"sku":"PAPER-A4","quantity":100}]','west');
  IF (o->'lines'->0->>'unit_price')::numeric<>5.60 THEN RAISE EXCEPTION 'West price'; END IF;
  PERFORM inventory.advance_clock(r,'2026-03-01',14);
  BEGIN PERFORM public.inventory_send_order(r,(o->>'order_id')::uuid); RAISE EXCEPTION 'late send accepted';
  EXCEPTION WHEN SQLSTATE '22023' THEN IF position('deadline' IN SQLERRM)=0 THEN RAISE; END IF; END;

  INSERT INTO inventory_checkpoints.checkpoints(thread_id,checkpoint_ns,checkpoint_id,checkpoint)
    VALUES('stage1-rollback-probe','','probe','{"v":4,"channel_values":{"message":"durable"}}');
  PERFORM inventory.reset_demo('disruption');
  IF NOT EXISTS(SELECT 1 FROM inventory_checkpoints.checkpoints WHERE thread_id='stage1-rollback-probe') THEN RAISE EXCEPTION 'reset touched checkpoints'; END IF;
END $$;
-- Test the actual invoker rights, rather than merely inspecting ACLs.
SET LOCAL ROLE service_role;
SELECT public.inventory_get_state() IS NOT NULL AS service_rpc_works;
SELECT public.inventory_create_draft((SELECT run_id FROM inventory.demo_state),'WEST',
  '[{"sku":"PAPER-A4","quantity":100}]','service-invoker-probe')->>'status' AS service_draft_works;
INSERT INTO inventory_checkpoints.checkpoints(thread_id,checkpoint_id,checkpoint)
  VALUES('stage1-service-storage','1','{"v":4,"channel_versions":{"messages":"1"}}');
INSERT INTO inventory_checkpoints.checkpoint_blobs(thread_id,channel,version,type,blob)
  VALUES('stage1-service-storage','messages','1','json',convert_to('[{"role":"user","content":"Review inventory"}]','UTF8'));
INSERT INTO inventory_checkpoints.checkpoint_writes(thread_id,checkpoint_id,task_id,idx,channel,type,blob,task_path)
  VALUES('stage1-service-storage','1','task-1',0,'messages','json',convert_to('"pending write"','UTF8'),'');
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM inventory_checkpoints.checkpoints c
    JOIN inventory_checkpoints.checkpoint_blobs b USING(thread_id,checkpoint_ns)
    JOIN inventory_checkpoints.checkpoint_writes w USING(thread_id,checkpoint_ns,checkpoint_id)
    WHERE c.thread_id='stage1-service-storage' AND convert_from(b.blob,'UTF8') LIKE '%Review inventory%') THEN
    RAISE EXCEPTION 'checkpoint service-role storage roundtrip'; END IF;
  -- Stage 2 explicitly enables validated service-role reset for notebook utilities only.
  IF public.inventory_reset_scenario('budget') IS NULL THEN RAISE EXCEPTION 'notebook reset failed'; END IF;
  BEGIN PERFORM inventory.advance_clock((SELECT run_id FROM inventory.demo_state),'2026-03-01',1); RAISE EXCEPTION 'service role can advance clock';
  EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SET LOCAL ROLE anon;
DO $$ BEGIN
  BEGIN PERFORM public.inventory_get_state(); RAISE EXCEPTION 'anon can call RPC'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN PERFORM 1 FROM inventory.products; RAISE EXCEPTION 'anon can read tables'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
SET LOCAL ROLE authenticated;
DO $$ BEGIN
  BEGIN PERFORM public.inventory_get_state(); RAISE EXCEPTION 'authenticated can call RPC'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
  BEGIN PERFORM 1 FROM inventory_checkpoints.checkpoints; RAISE EXCEPTION 'authenticated can read checkpoints'; EXCEPTION WHEN insufficient_privilege THEN NULL; END;
END $$;
RESET ROLE;
ROLLBACK;
SELECT 'PASS: fixture, invalid-order, pricing, idempotency, cap, deadline, reset, lifecycle and role assertions; all mutations rolled back' AS result;
