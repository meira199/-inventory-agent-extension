"""Record build/test evidence without running notebook live cells or loading secrets."""
from pathlib import Path
import hashlib
import json
import nbformat

ROOT=Path(__file__).resolve().parents[1]
notebook_path=ROOT/'notebooks/inventory_agent_stage3.ipynb'
nb=nbformat.read(notebook_path,as_version=4)
nbformat.validate(nb)
tests=json.loads((ROOT/'reports/stage3-tests.json').read_text())
if tests['failures'] or tests['errors'] or tests['skipped']:
    raise RuntimeError('A complete passing regression report is required')
code=[c for c in nb.cells if c.cell_type=='code']
assert all(c.execution_count is None and c.outputs==[] for c in code)
for cell in code: compile(cell.source,cell.metadata['source_file'],'exec')
report={
    'project_id':'ilrufdetscepmtmewxkp','notebook':'notebooks/inventory_agent_stage3.ipynb',
    'notebook_sha256':hashlib.sha256(notebook_path.read_bytes()).hexdigest(),
    'cells':len(nb.cells),'code_cells':len(code),'outputs_cleared':True,
    'syntax_and_nbformat_valid':True,'application_source_cells':sum('application-source' in c.metadata.get('tags',[]) for c in code),
    'repository_sources':[dict(c.metadata) for c in code],
    'graph':['START -> agent','agent -> tools_condition -> tools or END','tools -> agent'],
    'model_tools':13,'recursion_limit':30,'live_model_calls_during_local_tests':0,
    'model_compatibility':{'selection':'OPENAI_MODEL Colab Secret; no fallback',
        'gpt-6-luna':{'reasoning_effort':'none','applies_to':['capability probe','normal agent calls']},
        'other_models':'reasoning_effort omitted','sampling_parameters':'omitted'},
    'user_reported_live_verification':{'reported_on':'2026-12-01','source':'user',
        'five_colab_secrets_and_connections_verified':True,'session_pooler_port':5432,'sslmode':'require',
        'model':'gpt-6-luna','api':'Chat Completions','tool_calling_succeeded':True,'reasoning_effort':'none'},
    'latest_user_report':{'stage3_live_initialization_successful':True,
        'verified_components':['OpenAI tool calling','Supabase inventory retrieval','PostgreSQL checkpoint initialization'],
        'supabase_options_fix':'Public synchronous ClientOptions imported directly from supabase',
        'postgres_authentication_resolution':'Corrected Colab Secret; no database code change required'},
    'tests':tests,
    'validated':[
        'Notebook is generated from readable matching Python sources; no checkout imports at runtime',
        'Isolated python -I process executes the actual inline graph with a scripted model',
        'Real PostgreSQL graph reconnection restores messages, reuses the saved order and preserves old checkpoints after reset',
        'Analysis-only order blocking, stable keys, unknown-write readback and no automatic abandoned-write replay',
        'Exact excluded sales IDs and evidence-backed lead overrides are recorded in audit notes',
        'Mocked real-SDK requests verify gpt-6-luna reasoning_effort=none in probe and regular calls, omission for other models, and no sampling parameters',
        'Pinned dependencies and pre-applied checkpoint version contract are checked without runtime DDL',
    ],
    'no_supabase_schema_or_fixture_change_for_stage3':True,
    'live_execution_still_required':[
        'Rerun regenerated definitions and connection validation with the already verified Colab Secrets',
        'All five live-model scenario transcripts and acceptance reports',
        'Colab runtime restart with the same saved thread ID',
        'Explicit notebook clock advancement, receipt and connection cleanup cells',
    ],
    'limitations':[
        'Scripted/mocked tests do not establish untested live model reasoning quality',
        'Outcome checks verify constraints and audit behavior, not a global optimum or absence of delivery gaps',
        'An external write and its graph checkpoint are not a single distributed transaction; unknown outcomes require readback with stable keys',
    ],
    'credentials_displayed':False,
}
(ROOT/'reports/stage3-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'tests_passed':tests['passed'],'notebook_cells':len(nb.cells),'live_model_calls':0,'report':'reports/stage3-verification.json'}))
