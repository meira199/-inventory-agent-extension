"""Assemble a whitelist-only submission, scan it, and verify its ZIP contents."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import zipfile
import nbformat

ROOT=Path(__file__).resolve().parents[1]
base=ROOT/'submission'
base.mkdir(exist_ok=True)
name='inventory-agent-final'
n=1
while (base/name).exists() or (base/(name+'.zip')).exists():
    n+=1; name=f'inventory-agent-final-{n}'
dest=base/name
dest.mkdir()
for directory in ('src','notebook_cells','scripts','notebooks','supabase','tests','docs','reports'):
    shutil.copytree(ROOT/directory,dest/directory,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.env','.env.*'))
for file in ('README.md','pyproject.toml','uv.lock','requirements-colab.txt','.python-version','.env.example','.gitignore'):
    shutil.copy2(ROOT/file,dest/file)
for file in ROOT.glob('scripts_*.mjs'): shutil.copy2(file,dest/file.name)
(dest/'vendor').mkdir()
for file in ('checkpoint-postgres.whl','checkpoint-source.json','checkpoint_postgres_base.py','LICENSE-checkpoint-postgres'):
    shutil.copy2(ROOT/'vendor'/file,dest/'vendor'/file)
shutil.copy2(ROOT/'docs/SUBMISSION.md',dest/'START_HERE.md')
nb=nbformat.read(dest/'notebooks/inventory_agent_stage3.ipynb',as_version=4)
nbformat.validate(nb)
assert all(c.outputs==[] and c.execution_count is None for c in nb.cells if c.cell_type=='code')
patterns=[re.compile(r'\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{24,}'),
          re.compile(r'\bsb_secret_[A-Za-z0-9_-]{20,}'),
          re.compile(r'\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}')]
known=[os.environ.get(k,'') for k in ('OPENAI_API_KEY','SUPABASE_KEY','SUPABASE_SERVICE_ROLE_KEY','SUPABASE_DB_URI','INVENTORY_CHECKPOINT_DSN')]
findings=[]
for file in dest.rglob('*'):
    if not file.is_file() or file.suffix=='.whl': continue
    data=file.read_text(encoding='utf-8-sig')
    if any(p.search(data) for p in patterns) or any(value and len(value)>12 and value in data for value in known):
        findings.append(str(file.relative_to(dest)))
    for match in re.finditer(r'postgres(?:ql)?://[^\s"\x27/@]+:([^@\s]+)@',data):
        if match.group(1)!='unit-test-placeholder': findings.append(str(file.relative_to(dest)))
if findings: raise RuntimeError('Potential credential findings in packaged paths; archive not created: '+', '.join(sorted(set(findings))))
provenance=json.loads((dest/'vendor/checkpoint-source.json').read_text(encoding='utf-8-sig'))
assert hashlib.sha256((dest/'vendor/checkpoint-postgres.whl').read_bytes()).hexdigest()==provenance['sha256']
scan={'credential_findings':0,'actual_env_files_included':False,'notebook_outputs_cleared':True,
    'checks':['High-confidence API-key/JWT patterns','Known process credential values','Password-bearing PostgreSQL URIs (explicit dummy unit fixtures allowed)',
              'Pinned upstream wheel SHA256 verified'],
    'limitation':'Pattern scanning is not proof against every possible secret format; package selection excludes credentials/configuration/cache directories.'}
(dest/'SECRET_SCAN.json').write_text(json.dumps(scan,indent=2)+'\n')
manifest={str(p.relative_to(dest)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(dest.rglob('*')) if p.is_file()}
(dest/'MANIFEST.json').write_text(json.dumps({'files':manifest},indent=2)+'\n')
archive=base/(name+'.zip')
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
    for file in sorted(dest.rglob('*')):
        if file.is_file(): z.write(file,Path(name)/file.relative_to(dest))
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    for relative,digest in manifest.items():
        assert hashlib.sha256(z.read(name+'/'+relative)).hexdigest()==digest
summary={'folder':str(dest),'zip':str(archive),'files':len(manifest)+1,'credential_findings':0,
         'zip_integrity_verified':True,'zip_sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}
(ROOT/'reports/submission-package.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))
