import fs from 'node:fs';
import crypto from 'node:crypto';

const provenance = JSON.parse(fs.readFileSync('vendor/checkpoint-source.json', 'utf8').replace(/^\uFEFF/, ''));
const wheel = fs.readFileSync('vendor/checkpoint-postgres.whl');
if (crypto.createHash('sha256').update(wheel).digest('hex') !== provenance.sha256) throw Error('Wheel digest mismatch');
const source = fs.readFileSync('vendor/checkpoint_postgres_base.py', 'utf8');
const block = source.match(/MIGRATIONS = \[([\s\S]*?)\n\]/)?.[1];
if (!block) throw Error('MIGRATIONS not found');
const migrations = [...block.matchAll(/"""([\s\S]*?)"""|"([^"\n]*)"/g)].map(m => (m[1] ?? m[2]).trim());
if (migrations.length !== 10) throw Error(`Unexpected upstream migration count ${migrations.length}`);
const ddl = migrations.map((sql, v) => `-- Upstream version ${v}\n` + sql
  .replaceAll('CONCURRENTLY ', '')
  .replace(/\b(CREATE TABLE IF NOT EXISTS|ALTER TABLE|ON) (checkpoint\w*)/g, '$1 inventory_checkpoints.$2')).join('\n\n');
fs.writeFileSync('supabase/migrations/pending_inventory_checkpoints.sql', `-- Frozen from langgraph-checkpoint-postgres==${provenance.version} wheel.\n-- SHA256: ${provenance.sha256}\n-- Changes: schema qualification; nonconcurrent indexes for transactional apply_migration.\n-- All 10 upstream versions (0..9) are recorded. Runtime must NOT call saver.setup().\nCREATE SCHEMA inventory_checkpoints;\nREVOKE ALL ON SCHEMA inventory_checkpoints FROM PUBLIC,anon,authenticated;\nALTER DEFAULT PRIVILEGES IN SCHEMA inventory_checkpoints REVOKE ALL ON TABLES FROM PUBLIC,anon,authenticated;\nALTER DEFAULT PRIVILEGES IN SCHEMA inventory_checkpoints REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC,anon,authenticated;\n\n${ddl}\n\nINSERT INTO inventory_checkpoints.checkpoint_migrations SELECT generate_series(0,9);\nDO $$ DECLARE t record; BEGIN\n  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname='inventory_checkpoints' LOOP\n    EXECUTE format('ALTER TABLE inventory_checkpoints.%I ENABLE ROW LEVEL SECURITY',t.tablename);\n    EXECUTE format('ALTER TABLE inventory_checkpoints.%I FORCE ROW LEVEL SECURITY',t.tablename);\n  END LOOP;\nEND $$;\nREVOKE ALL ON ALL TABLES IN SCHEMA inventory_checkpoints FROM PUBLIC,anon,authenticated;\nGRANT USAGE ON SCHEMA inventory_checkpoints TO service_role;\nGRANT SELECT,INSERT,UPDATE,DELETE ON inventory_checkpoints.checkpoints,inventory_checkpoints.checkpoint_blobs,inventory_checkpoints.checkpoint_writes TO service_role;\nGRANT SELECT ON inventory_checkpoints.checkpoint_migrations TO service_role;\n`);
console.log(JSON.stringify({version:provenance.version, upstream_migrations:migrations.length, sha256:provenance.sha256}));
