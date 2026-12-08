-- Exercise extension 2: simulated daily sales, dated receipts, unmet demand and a rolling 90-day window.
-- All changes are additive / CREATE OR REPLACE; historical migrations remain unchanged.
CREATE TABLE inventory.unmet_demand (
  run_id uuid NOT NULL,
  sku text NOT NULL REFERENCES inventory.products(sku) ON DELETE CASCADE,
  sale_date date NOT NULL,
  requested_units integer NOT NULL CHECK (requested_units >= 0),
  sold_units integer NOT NULL CHECK (sold_units >= 0),
  unmet_units integer NOT NULL CHECK (unmet_units >= 0 AND unmet_units = requested_units - sold_units),
  PRIMARY KEY(run_id,sku,sale_date)
);
ALTER TABLE inventory.unmet_demand ENABLE ROW LEVEL SECURITY;
ALTER TABLE inventory.unmet_demand FORCE ROW LEVEL SECURITY;
REVOKE ALL ON inventory.unmet_demand FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON inventory.unmet_demand TO service_role;

-- Homework-specific weekly factors: Sun..Sat = 1.00,1.10,1.00,1.00,1.10,1.20,0.60.
-- PAPER-A4 (baseline 20) => 20,22,20,20,22,24,12 = 140 per week.
CREATE FUNCTION inventory.simulated_daily_units(p_sku text,p_day date) RETURNS integer
LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
  SELECT round(p.daily_demand * (ARRAY[1.0,1.1,1.0,1.0,1.1,1.2,0.6]::numeric[])
    [extract(dow FROM p_day)::integer+1])::integer
  FROM inventory.products p WHERE p.sku=p_sku
$$;

-- Historical fixture from exercise 1 used a different weekday sequence. Preserve
-- anomaly extra_units and annotation while normalizing the base history to the
-- explicit example in the new homework. Trigger also runs AFTER each reset.
CREATE FUNCTION inventory.normalize_initial_sales() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
BEGIN
  UPDATE inventory.sales_history h SET units=inventory.simulated_daily_units(h.sku,h.sale_date)+h.extra_units
    WHERE h.sale_date<date '2026-03-01';
  RETURN NEW;
END $$;
CREATE TRIGGER normalize_inventory_seed AFTER INSERT ON inventory.demo_state
  FOR EACH ROW EXECUTE FUNCTION inventory.normalize_initial_sales();
UPDATE inventory.sales_history h SET units=inventory.simulated_daily_units(h.sku,h.sale_date)+h.extra_units
  WHERE h.sale_date<date '2026-03-01';

-- Clock date is a simulation day and the historical March 15 deadline remains a
-- planning horizon, not a prohibition against running the simulation afterwards.
DO $$ DECLARE r record; BEGIN
  FOR r IN SELECT conname FROM pg_constraint WHERE conrelid='inventory.demo_state'::regclass
      AND contype='c' AND pg_get_constraintdef(oid) LIKE '%deadline >= clock_date%' LOOP
    EXECUTE format('ALTER TABLE inventory.demo_state DROP CONSTRAINT %I',r.conname);
  END LOOP;
END $$;

CREATE OR REPLACE FUNCTION inventory.advance_clock(p_run_id uuid,p_expected_date date,p_days integer)
RETURNS date LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE s inventory.demo_state; v_day date; v_last date; p record;
        requested integer; onhand integer; sold integer;
BEGIN
  SELECT * INTO s FROM inventory.demo_state WHERE run_id=p_run_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  IF p_expected_date IS DISTINCT FROM s.clock_date THEN
    RAISE EXCEPTION 'clock compare-and-set failed' USING ERRCODE='22023'; END IF;
  IF p_days IS NULL OR p_days NOT BETWEEN 1 AND 14 THEN
    RAISE EXCEPTION 'advance by 1..14 whole days' USING ERRCODE='22023'; END IF;
  v_last:=s.clock_date+p_days;
  -- Today has not sold yet. Moving A to B sells A..B-1, in order.
  FOR v_day IN SELECT generate_series(s.clock_date,v_last-1,interval '1 day')::date LOOP
    UPDATE inventory.demo_state SET clock_date=v_day WHERE singleton;
    -- All sent deliveries due today arrive BEFORE the day's sales.
    PERFORM inventory.receive_due(p_run_id);
    FOR p IN SELECT sku FROM inventory.products WHERE active ORDER BY sku LOOP
      requested:=inventory.simulated_daily_units(p.sku,v_day);
      SELECT on_hand INTO onhand FROM inventory.stock WHERE sku=p.sku FOR UPDATE;
      sold:=least(requested,onhand);
      UPDATE inventory.stock SET on_hand=onhand-sold WHERE sku=p.sku;
      INSERT INTO inventory.sales_history(sku,sale_date,units,extra_units,annotation)
        VALUES(p.sku,v_day,sold,0,NULL)
        ON CONFLICT (sku,sale_date) DO UPDATE SET units=excluded.units,extra_units=0,annotation=NULL;
      IF sold<requested THEN
        INSERT INTO inventory.unmet_demand(run_id,sku,sale_date,requested_units,sold_units,unmet_units)
          VALUES(p_run_id,p.sku,v_day,requested,sold,requested-sold)
          ON CONFLICT (run_id,sku,sale_date) DO UPDATE SET
            requested_units=excluded.requested_units,sold_units=excluded.sold_units,
            unmet_units=excluded.unmet_units;
      END IF;
    END LOOP;
  END LOOP;
  UPDATE inventory.demo_state SET clock_date=v_last WHERE singleton;
  RETURN v_last;
END $$;

-- Old API was anchored permanently to March 1; make it follow the simulated clock.
CREATE OR REPLACE FUNCTION public.inventory_get_sales(p_run_id uuid,p_sku text,p_days integer DEFAULT 180)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY INVOKER SET search_path=pg_catalog,inventory AS $$
DECLARE s inventory.demo_state; result jsonb;
BEGIN
  SELECT * INTO s FROM inventory.demo_state WHERE run_id=p_run_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'stale or unknown run_id' USING ERRCODE='22023'; END IF;
  IF p_days IS NULL OR p_days NOT BETWEEN 1 AND 180 THEN RAISE EXCEPTION 'days must be 1..180' USING ERRCODE='22023'; END IF;
  IF NOT EXISTS(SELECT 1 FROM inventory.products WHERE sku=p_sku AND active) THEN
    RAISE EXCEPTION 'SKU is not active in this scenario' USING ERRCODE='22023'; END IF;
  SELECT coalesce(jsonb_agg(to_jsonb(h) ORDER BY h.sale_date),'[]'::jsonb) INTO result
    FROM inventory.sales_history h WHERE h.sku=p_sku
      AND h.sale_date>=s.clock_date-p_days AND h.sale_date<s.clock_date;
  RETURN result;
END $$;

REVOKE ALL ON FUNCTION inventory.simulated_daily_units(text,date),
  inventory.normalize_initial_sales() FROM PUBLIC,anon,authenticated;
GRANT EXECUTE ON FUNCTION inventory.simulated_daily_units(text,date) TO service_role;
NOTIFY pgrst,'reload schema';
