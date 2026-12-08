DO $$ DECLARE r uuid; BEGIN
  SELECT run_id INTO r FROM inventory.demo_state;
  BEGIN
    PERFORM public.inventory_create_draft(r,'TECH','[{"sku":"CHAIR-ERG","quantity":50}]','concurrent-chairs');
    PERFORM set_config('inventory.concurrent_outcome','accepted chairs',true);
    PERFORM pg_sleep(2);
  EXCEPTION WHEN SQLSTATE '22023' THEN
    IF position('shared budget exceeded' IN SQLERRM)=0 THEN RAISE; END IF;
    PERFORM set_config('inventory.concurrent_outcome','rejected chairs: shared budget exceeded',true);
  END;
END $$;
SELECT current_setting('inventory.concurrent_outcome') AS outcome;
