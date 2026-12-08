import fs from 'node:fs';
const source = fs.readFileSync('uv.lock','utf8');
const registry = source.match(/registry = "([^"]+)/)?.[1];
if (registry) {
  const url = new URL(registry);
  console.log(JSON.stringify({registry:url.origin,hasEmbeddedCredentials:!!(url.username||url.password)}));
}
console.log(JSON.stringify({checkpointDsnConfigured:!!process.env.INVENTORY_CHECKPOINT_DSN,
  serviceKeyConfigured:!!process.env.SUPABASE_KEY}));
