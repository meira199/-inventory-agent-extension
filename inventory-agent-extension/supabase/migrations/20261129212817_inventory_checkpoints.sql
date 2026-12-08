-- Frozen from langgraph-checkpoint-postgres==3.1.3 wheel.
-- SHA256: 050ae583223e24d97747f27b9e06e7345bf13c972f1fb6ed33bb3d1f9c11cee4
-- Changes: schema qualification; nonconcurrent indexes for transactional apply_migration.
-- All 10 upstream versions (0..9) are recorded. Runtime must NOT call saver.setup().
CREATE SCHEMA inventory_checkpoints;
REVOKE ALL ON SCHEMA inventory_checkpoints FROM PUBLIC,anon,authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA inventory_checkpoints REVOKE ALL ON TABLES FROM PUBLIC,anon,authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA inventory_checkpoints REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC,anon,authenticated;

-- Upstream version 0
CREATE TABLE IF NOT EXISTS inventory_checkpoints.checkpoint_migrations (
    v INTEGER PRIMARY KEY
);

-- Upstream version 1
CREATE TABLE IF NOT EXISTS inventory_checkpoints.checkpoints (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    parent_checkpoint_id TEXT,
    type TEXT,
    checkpoint JSONB NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);

-- Upstream version 2
CREATE TABLE IF NOT EXISTS inventory_checkpoints.checkpoint_blobs (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL,
    version TEXT NOT NULL,
    type TEXT NOT NULL,
    blob BYTEA,
    PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
);

-- Upstream version 3
CREATE TABLE IF NOT EXISTS inventory_checkpoints.checkpoint_writes (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    channel TEXT NOT NULL,
    type TEXT,
    blob BYTEA NOT NULL,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);

-- Upstream version 4
ALTER TABLE inventory_checkpoints.checkpoint_blobs ALTER COLUMN blob DROP not null;

-- Upstream version 5
SELECT 1;

-- Upstream version 6
CREATE INDEX IF NOT EXISTS checkpoints_thread_id_idx ON inventory_checkpoints.checkpoints(thread_id);

-- Upstream version 7
CREATE INDEX IF NOT EXISTS checkpoint_blobs_thread_id_idx ON inventory_checkpoints.checkpoint_blobs(thread_id);

-- Upstream version 8
CREATE INDEX IF NOT EXISTS checkpoint_writes_thread_id_idx ON inventory_checkpoints.checkpoint_writes(thread_id);

-- Upstream version 9
ALTER TABLE inventory_checkpoints.checkpoint_writes ADD COLUMN IF NOT EXISTS task_path TEXT NOT NULL DEFAULT '';

INSERT INTO inventory_checkpoints.checkpoint_migrations SELECT generate_series(0,9);
DO $$ DECLARE t record; BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname='inventory_checkpoints' LOOP
    EXECUTE format('ALTER TABLE inventory_checkpoints.%I ENABLE ROW LEVEL SECURITY',t.tablename);
    EXECUTE format('ALTER TABLE inventory_checkpoints.%I FORCE ROW LEVEL SECURITY',t.tablename);
  END LOOP;
END $$;
REVOKE ALL ON ALL TABLES IN SCHEMA inventory_checkpoints FROM PUBLIC,anon,authenticated;
GRANT USAGE ON SCHEMA inventory_checkpoints TO service_role;
GRANT SELECT,INSERT,UPDATE,DELETE ON inventory_checkpoints.checkpoints,inventory_checkpoints.checkpoint_blobs,inventory_checkpoints.checkpoint_writes TO service_role;
GRANT SELECT ON inventory_checkpoints.checkpoint_migrations TO service_role;
