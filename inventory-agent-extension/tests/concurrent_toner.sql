-- Run concurrently with concurrent_chairs.sql in the budget scenario after transactional.sql.
-- A rejected draft is contained in a PL/pgSQL subtransaction and rolls back.
DO $$ DECLARE r uuid; BEGIN
  SELECT run_id INTO r FROM inventory.demo_state;
  BEGIN
    PERFORM public.inventory_create_draft(r,'TECH','[{"sku":"TONER-BLK","quantity":100}]','concurrent-toner');
    PERFORM set_config('inventory.concurrent_outcome','accepted toner',true);
    PERFORM pg_sleep(2);
  EXCEPTION WHEN SQLSTATE '22023' THEN
    IF position('shared budget exceeded' IN SQLERRM)=0 THEN RAISE; END IF;
    PERFORM set_config('inventory.concurrent_outcome','rejected toner: shared budget exceeded',true);
  END;
END $$;
SELECT current_setting('inventory.concurrent_outcome') AS outcome;
