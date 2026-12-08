-- In budget mode, run concurrently with concurrent_caps_b.sql after the budget race.
DO $$ DECLARE r uuid; BEGIN
  SELECT run_id INTO r FROM inventory.demo_state;
  BEGIN
    PERFORM public.inventory_create_draft(r,'WEST','[{"sku":"PAPER-A4","quantity":700}]','concurrent-cap-a');
    PERFORM set_config('inventory.cap_outcome','accepted cap-a',true);
    PERFORM pg_sleep(2);
  EXCEPTION WHEN SQLSTATE '22023' THEN
    IF position('cumulative SKU cap exceeded' IN SQLERRM)=0 THEN RAISE; END IF;
    PERFORM set_config('inventory.cap_outcome','rejected cap-a: cumulative SKU cap exceeded',true);
  END;
END $$;
SELECT current_setting('inventory.cap_outcome') AS outcome;
