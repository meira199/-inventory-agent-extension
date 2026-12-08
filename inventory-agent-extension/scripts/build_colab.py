"""Build a self-contained, output-free notebook from matching readable Python sources."""
from __future__ import annotations
import argparse
import ast
import hashlib
import json
from pathlib import Path
import sys
import nbformat

ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT/'notebooks/inventory_agent_stage3.ipynb'
SOURCES=[
 ('Deterministic Decimal arithmetic','src/inventory_agent/arithmetic.py'),
 ('Credential-private Supabase RPC client','src/inventory_agent/client.py'),
 ('Demand, delivered costs, EOQ and receipt projections','src/inventory_agent/engine.py'),
 ('The tested InventoryService','src/inventory_agent/service.py'),
 ('Fourteen typed LangChain tools','src/inventory_agent/tools.py'),
 ('Notebook-only reset and receipt utilities','src/inventory_agent/notebook.py'),
 ('MessagesState, agent node, ToolNode and explicit graph edges','src/inventory_agent/agent.py'),
 ('Colab Secrets, SSL session pooler and frozen checkpoint validation','src/inventory_agent/persistence.py'),
 ('Durable graph session, transcript and operator outcome checks','src/inventory_agent/graph_session.py'),
 ('Gradio manager UI (human-only scenario and clock controls)','src/inventory_agent/gradio_app.py'),
 ('English scenario requests and arithmetic acceptance checks','src/inventory_agent/scenarios.py'),
]
CONTROLS=[
 ('Connect and validate the selected model','notebook_cells/10_connect.py'),
 ('Choose or restore an explicit thread ID','notebook_cells/20_choose_thread.py'),
 ('Explicit scenario reset; new run requires a new thread','notebook_cells/30_reset_scenario.py'),
 ('Run the selected scenario with a complete transcript','notebook_cells/40_run_scenario.py'),
 ('Read-only outcome and acceptance checks','notebook_cells/50_outcome_checks.py'),
 ('Follow up using the SAME thread','notebook_cells/60_follow_up.py'),
 ('Explicit simulated clock advancement','notebook_cells/70_advance_clock.py'),
 ('Separate explicit receipt utility','notebook_cells/80_receive_due.py'),
 ('Optional automated five-scenario live submission run','notebook_cells/85_all_scenarios.py'),
 ('Open browser manager UI (optional)','notebook_cells/87_gradio_ui.py'),
 ('Record real combined extension run (operator opt-in)','notebook_cells/88_combined_extension_demo.py'),
 ('Close connections; checkpoints remain','notebook_cells/90_close.py'),
]

def standalone(source):
    """Remove only checkout-local import statements, preserving readable application code."""
    tree=ast.parse(source)
    removed=set()
    for node in ast.walk(tree):
        if isinstance(node,ast.ImportFrom) and (node.module or '').startswith('supabase.') and any(a.name=='ClientOptions' or a.asname=='ClientOptions' for a in node.names):
            raise ValueError('Import synchronous ClientOptions directly from supabase')
        if isinstance(node,ast.ImportFrom) and (node.level or (node.module or '').startswith('inventory_agent')):
            removed.update(range(node.lineno,node.end_lineno+1))
        if isinstance(node,ast.Import) and any(n.name.startswith('inventory_agent') for n in node.names):
            raise ValueError('Unexpected checkout-local import form')
    return ''.join(line for number,line in enumerate(source.splitlines(keepends=True),1) if number not in removed)

def setup_source():
    requirements=[line.strip() for line in (ROOT/'requirements-colab.txt').read_text().splitlines()
                  if line.strip() and not line.strip().startswith('#')]
    if not requirements or any('==' not in line or '://' in line for line in requirements):
        raise ValueError('Setup must contain pinned third-party requirements only')
    return ('# Generated from uv.lock through requirements-colab.txt; no project code is downloaded.\n'
        'import sys\nimport subprocess\n'
        "if sys.version_info[:2] != (3, 12):\n    raise RuntimeError('Use a Python 3.12 Colab runtime for this pinned notebook.')\n"
        'PINNED_REQUIREMENTS = '+json.dumps(requirements,indent=4)+'\n'
        "subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',\n"
        "    '--index-url', 'https://pypi.org/simple', *PINNED_REQUIREMENTS])\n")

def notebook():
    cells=[]
    def markdown(text): cells.append(nbformat.v4.new_markdown_cell(text))
    def code(source,path,tags):
        digest=hashlib.sha256(source.encode()).hexdigest()
        cell=nbformat.v4.new_code_cell(source,execution_count=None,outputs=[],metadata={
            'tags':tags,'source_file':path,'source_sha256':digest})
        if 'dependency-setup' not in tags:
            cell.metadata['repository_source_sha256']=hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
        cell['id']=hashlib.sha256(path.encode()).hexdigest()[:12]
        cells.append(cell)
    markdown('''# Inventory-agent — Exercise extension: Gradio, daily sales, supplier messages and cancellation\n
This notebook contains the complete application. It imports only installed third-party
packages and Python's standard library; it does not download project files or need uploads.
It uses one explicit LangGraph, the 14 typed inventory tools, a Gradio manager UI and simulated orders only.

Use a **Python 3.12** runtime. First apply the three new SQL migrations under `supabase/migrations/20261208*` to your OWN project using an operator migration tool. Configure these **Colab Secrets** and enable notebook access:
`OPENAI_API_KEY`, `OPENAI_MODEL`, `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_DB_URI`.
The URL/key and session-pooler database URI must belong to your selected project
**inventory-agent / ilrufdetscepmtmewxkp**. The URI must use **SSL and port 5432**.
Never paste credentials into cells, prompts or outputs. The checkpoint migration must
already be applied; this notebook checks versions 0–9 for checkpoint-postgres 3.1.3.

The connection cell performs a small live tool-calling probe using **only OPENAI_MODEL**.
It fails clearly before scenarios if model access/function-tool support is unavailable.
There is no fallback model, temperature setting, approval node or real supplier communication.
For the user-verified `gpt-6-luna`, both the probe and normal Chat Completions requests
use `reasoning_effort="none"`. Other selected models omit that compatibility option.
Analysis mode blocks order writes in code. Replenishment mode is the user request context,
not an approval step. Reads, cost arithmetic and audit evidence precede any simulated write.

**Restore after a restart:** rerun setup, application definitions and connection validation;
paste your saved thread ID in the choose/restore cell. Leave reset disabled. Reusing that
ID restores the persisted conversation. An explicit scenario reset always generates a new ID.
The full transcript prints every assistant message, tool call and tool result. A stopped
turn may have committed database writes; inspect orders and preserve stable keys rather
than assuming failure. Abandoned turns are closed without automatically replaying writes.
''')
    markdown('## 1. Install pinned third-party packages directly')
    code(setup_source(),'notebook_cells/00_setup.py',['dependency-setup'])
    markdown('## 2. Complete application code\nThese readable cells are generated from the matching Python source files in the repository. No repository imports occur at runtime.')
    for title,path in SOURCES:
        markdown('### '+title)
        code(standalone((ROOT/path).read_text(encoding='utf-8')),path,['application-source'])
    markdown('## 3. Live session and explicit notebook operations\nRun the connection and thread cells first. Reset, clock and receipt defaults do nothing until explicitly selected; they are never model tools. Scenario execution and the same-thread follow-up invoke the configured model. Closing the session preserves database history. Use the optional Gradio UI cell to view orders and issue operator-only clock/reset actions.')
    for title,path in CONTROLS:
        markdown('### '+title)
        code((ROOT/path).read_text(encoding='utf-8'),path,['notebook-operation'])
    markdown('''## Execution notes and acceptance limits

- The scenario cell runs only the current scenario. The Gradio cell is opt-in and uses the same `SESSION`. To try another, use the separate
  reset cell, which changes run_id and assigns a new thread ID. It does not clear checkpoints.
- The anomaly request is analysis-only; order creation/sending are blocked even if called.
  Audit logging is allowed. Excluding a daily sales aggregate removes its ordinary sales
  too; the 90-calendar-day denominator stays unchanged.
- Stable keys are exactly `scenario:SUPPLIER`. Conflicts/caps are never bypassed with new keys.
- Demand/EOQ/cost calculations use Decimal; forecasts apply sent receipts at the start
  of due dates. Planning reports partial coverage and delivery gaps and is not an optimum.
- The graph has a **30-step recursion limit**, serialized tools, finite database/model
  timeouts and bounded model SDK retries. External writes are not automatically replayed.
- Outcomes check budget, cumulative caps, stable keys, deadlines and audit notes. These
  are constraint/behavior checks, not proof of optimal planning or absence of stockouts.
- Live Colab/model access and all five scenario runs still need execution with your
  secrets. Offline build tests use a scripted model and real disposable PostgreSQL,
  without paid model calls or checkout-local imports.

References: [LangGraph](https://docs.langchain.com/oss/python/langgraph/quickstart),
[Supabase session connections](https://supabase.com/docs/guides/database/connecting-to-postgres).
''')
    for i,cell in enumerate(cells):
        if cell.cell_type=='markdown': cell['id']=f'markdown-{i:03d}'
        if cell.cell_type=='code': compile(cell.source,cell.metadata['source_file'],'exec')
    nb=nbformat.v4.new_notebook(cells=cells,metadata={
        'kernelspec':{'display_name':'Python 3.12','language':'python','name':'python3'},
        'language_info':{'name':'python','version':'3.12'},
        'colab':{'name':'inventory_agent_stage3.ipynb','provenance':[]},
        'inventory_agent':{'stage':3,'project_id':'ilrufdetscepmtmewxkp','generator':'scripts/build_colab.py'}})
    nbformat.validate(nb)
    return nb

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args()
    nb=notebook()
    serialized=nbformat.writes(nb,version=4)+'\n'
    setup=setup_source()
    if args.check:
        if not DEST.exists() or DEST.read_text(encoding='utf-8')!=serialized:
            raise SystemExit('Notebook is stale; run scripts/build_colab.py')
        if (ROOT/'notebook_cells/00_setup.py').read_text(encoding='utf-8')!=setup:
            raise SystemExit('Generated setup cell is stale')
    else:
        DEST.parent.mkdir(exist_ok=True)
        DEST.write_text(serialized,encoding='utf-8')
        (ROOT/'notebook_cells/00_setup.py').write_text(setup,encoding='utf-8')
    print(json.dumps({'notebook':str(DEST.relative_to(ROOT)),'cells':len(nb.cells),
        'code_cells':sum(c.cell_type=='code' for c in nb.cells),'outputs_cleared':True,'structure_valid':True}))

if __name__=='__main__': main()
