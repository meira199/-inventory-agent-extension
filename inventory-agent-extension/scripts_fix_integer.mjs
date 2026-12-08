import fs from 'node:fs';
const original = fs.readFileSync('supabase/migrations/20261129212803_inventory_rpc.sql','utf8');
const fn = original.match(/CREATE FUNCTION inventory\.create_draft[\s\S]*?END \$\$;/)?.[0];
if (!fn) throw Error('Draft function not found');
const updated = fn.replace('CREATE FUNCTION','CREATE OR REPLACE FUNCTION')
  .replace("(x->>'quantity')::integer)","(x->>'quantity')::numeric::integer)");
if (updated === fn || !updated.includes("(x->>'quantity')::numeric::integer")) throw Error('Patch failed');
fs.writeFileSync('supabase/migrations/pending_inventory_integer_normalization.sql',
  '-- Accept numeric JSON values such as 100.0 after proving they are integral; reject 100.5.\n'+updated+'\n');
