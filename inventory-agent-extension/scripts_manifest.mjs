import fs from 'node:fs';
import crypto from 'node:crypto';
const dir='supabase/migrations';
const audit=fs.existsSync('reports/stage2-verification.json')?'reports/stage2-verification.json':'reports/verification.json';
const expected=JSON.parse(fs.readFileSync(audit,'utf8')).migration_versions;
const migrations=fs.readdirSync(dir).filter(f=>/^\d{14}_.+\.sql$/.test(f)).sort().map(file=>({
  version:file.slice(0,14),name:file.slice(15,-4),file,
  sha256:crypto.createHash('sha256').update(fs.readFileSync(`${dir}/${file}`)).digest('hex')
}));
if (JSON.stringify(migrations.map(m=>m.version))!==JSON.stringify(expected)) throw Error('Local/remote migration versions differ');
fs.writeFileSync(`${dir}/manifest.json`,JSON.stringify({project_id:'ilrufdetscepmtmewxkp',migrations},null,2)+'\n');
console.log(JSON.stringify({saved_migrations:migrations.length,versions_match:true}));
