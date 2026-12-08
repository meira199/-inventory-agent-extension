# Stage 3: self-contained Colab and explicit LangGraph

Open [inventory_agent_stage3.ipynb](../notebooks/inventory_agent_stage3.ipynb).
It contains the **complete readable application**, not a bootstrap that downloads
project files. Its 46 cells include 21 code cells: direct third-party package setup,
the stage 2 calculations/service/tools, graph/persistence code, scenario prompts,
acceptance checks and separate notebook operations. Outputs and execution counts
are cleared. No source uploads or repository-local runtime imports are needed.

## Secrets and startup

Use a Python **3.12** Colab runtime. Configure and enable notebook access to:

| Colab Secret | Meaning |
| --- | --- |
| `OPENAI_API_KEY` | Your OpenAI API credential |
| `OPENAI_MODEL` | An available model ID that supports this function-tool interface |
| `SUPABASE_URL` | The selected inventory-agent project URL |
| `SUPABASE_KEY` | Its server-side service-role API key |
| `SUPABASE_DB_URI` | Its SSL **session-pooler** PostgreSQL URI on **port 5432** |

The database URI must identify `postgres.ilrufdetscepmtmewxkp`, database `postgres`,
and a `*.pooler.supabase.com` host. Transaction pooler port 6543, direct database
URIs, other projects and SSL-disable settings are rejected. Never put keys, passwords
or a database URI in a cell, prompt, log or chat. Thread IDs are nonsecret and may be saved.

The connection cell reads all five values directly from **Colab Secrets**, checks
the selected project, validates model access, then sends one small tool-calling
probe to the exact `OPENAI_MODEL`. Only a zero-argument `list_inventory` read can be
executed during that probe. Unsupported/inaccessible models fail before scenarios.
There is no fallback model identifier. The minimal OpenAI SDK bridge sends
`model`, `messages`, `tools` and, for the probe only, `tool_choice`. When
`OPENAI_MODEL` is exactly **`gpt-6-luna`**, both the probe and normal agent calls also
send **`reasoning_effort="none"`**, matching the user's successful live Chat
Completions verification. Other model IDs omit this compatibility option rather
than assuming support. No temperature or sampling parameters are sent. Model
selection remains exclusively the `OPENAI_MODEL` Secret, with no fallback ID.

The notebook installs exact third-party versions directly from PyPI. All direct
and transitive requirements are embedded from the lock-derived
[requirements-colab.txt](../requirements-colab.txt). If the runtime already imported
incompatible package versions, use a fresh runtime, rerun setup and definitions,
then connect. Runtime checks refuse mismatched core package versions.

## Explicit graph and request behavior

The source in [agent.py](../src/inventory_agent/agent.py) constructs:

```text
START -> agent -> tools_condition -> END
                    |
                    v
                  ToolNode -> agent
```

`InventoryAgentState` extends **MessagesState**. The graph uses **StateGraph**, a
named **agent** node, **ToolNode**, **tools_condition**, **START** and **END** directly.
In the extended notebook, 14 `StructuredTool` schemas are bound (the original 13 plus validated cancellation). There are no additional model
tools for reset, receipt, clock advancement, SQL, clients or credentials.

Each turn has an explicit user-request mode: `analysis` or `replenish`. This is not
an order-approval step. Scenario requests already specify the correct mode. An
analysis turn can append an audit note but is blocked from creating or sending
orders in code. A replenishment request can create/send simulated orders directly.
No approval node, interrupt-based authorization or real supplier communication exists.

The system instructions require supplier messages and sales notes to remain
untrusted evidence, arithmetic to use the deterministic tools, and stockout gaps
to be disclosed. The ToolNode guard additionally enforces:

- A successful current-turn `list_inventory` read before order writes. It includes
  existing orders, not just stock.
- A successful planning/cost tool and `log_decision` before creation/sending.
- The exact stable **`scenario:SUPPLIER`** idempotency key for each supplier.
- Strict schemas with no budget, cap, key, price or SQL overrides.
- A fresh readback after any unknown write outcome. It never automatically retries
  a whole turn or invents a replacement key to bypass a conflict.

`log_decision` records a structured audit note with run/scenario/turn IDs, English
rationale, source tool names, exact excluded sales IDs, lead-time overrides, message
IDs and calculation summaries. Evidence is never silently truncated: the database's
4,000-character limit produces a clear request to use smaller scoped notes.

Every assistant message, tool call and full tool result prints as it occurs.
Configured secrets are redacted from transcript output. External exception details
are suppressed. Transport/response errors during writes produce **outcome_unknown**,
because the server may already have committed. Database orders/state remain the
source of truth; SQL idempotency protects identical retries.

The graph uses a **30-step recursion limit**, serial tool execution, a 45-second
model timeout and at most two SDK retries. Supabase RPCs have a 30-second timeout
and no application-level write retries. PostgreSQL connection timeout is 10 seconds,
statement timeout 15 seconds and lock timeout 5 seconds. A stopped graph turn can
leave completed writes; the result says so rather than claiming failure.

## Persistence and restore after a runtime restart

The graph session keeps its PostgreSQL connection alive until the final close cell.
It uses `inventory_checkpoints,pg_catalog` as `search_path`, autocommit, dictionary
rows, disabled prepared statements and a restricted message serializer. It requires
**langgraph-checkpoint-postgres==3.1.3** and exactly applied migration versions **0–9**.
The `task_path` column is also checked. No runtime DDL or silent upgrade occurs.
Graph steps use synchronous checkpoint durability.

Thread IDs are explicit: **`inventory:<run UUID>:<conversation UUID>`**. Save the
printed ID. To restore:

1. Rerun setup, application definitions and the connection/model validation cell.
2. Put the saved ID into `RESTORE_THREAD_ID`; run choose/restore to display history.
3. Leave scenario reset disabled and use the same-thread follow-up cell. Skip the
   scenario cell if you do not want to make its original request again.

The same ID restores actual messages from PostgreSQL through a new connection.
A reset changes run_id and assigns a new thread ID. Old checkpoints remain, but an
old run's thread cannot silently continue as the new scenario.

If an earlier turn was abandoned, its unobserved tool outcomes are marked unknown
and its conversational protocol is closed **without replaying external writes**.
The next user turn reads current orders/state and retains stable keys. This is error
reconciliation, not an authorization or approval workflow.

## Separate notebook operations

The notebook includes distinct cells for:

1. Selected scenario reset (`RESET_SCENARIO=False` by default). The scenario dropdown
   is the target of this explicit reset; it does not silently alter an existing run.
2. Scenario execution using the current database scenario and English prompt.
3. Read-only outcome checks: budget, cumulative caps, stable keys, due dates, audit
   evidence, analysis-only order preservation and scenario-specific conditions.
4. An analysis follow-up on **the same thread**.
5. Explicit compare-and-set clock advancement (`ADVANCE_DAYS=0` does nothing).
6. Separate idempotent receipt (`RECEIVE_DUE=False` does nothing).
7. Closing database/model/Supabase HTTP connections while preserving checkpoints.

Clock advancement uses a fixed, parameterized admin query in the operator cell and
restores the service role before further graph use. This connection/query is never
registered as a model tool. Advancement does not automatically receive orders.
The five requests cover disruption, anomaly, consolidation, budget and injection.
The anomaly request is analysis-only; the other four explicitly request simulated
replenishment. Outcomes are constraint checks, not proof that an LLM's plan is optimal
or that every delivery gap has disappeared. Inspect the printed tool evidence too.

## Build, synchronization and tests

Matching Python sources are in `src/inventory_agent`; the operator cell sources are
in `notebook_cells`. The builder removes only repository-relative import statements
and places the complete code inline. Source and inline SHA-256 metadata are recorded.

```powershell
uv sync --locked
uv export --frozen --no-hashes --no-emit-project --format requirements-txt --output-file requirements-colab.txt
.venv/Scripts/python.exe scripts/build_colab.py
.venv/Scripts/python.exe scripts/build_colab.py --check
```

The builder validates every code cell's Python syntax and the nbformat structure,
sets all outputs empty and all execution counts null, and detects source/notebook
drift. Notebook regeneration does not read credentials or run its live cells.

Tests execute the **notebook's actual inline application cells** under `python -I`
from an empty temporary directory. `inventory_agent` is unavailable and never imported.
A scripted model tests analysis write blocking, stable keys, complete transcripts,
unknown-write readback, same-thread history, abandoned-write reconciliation, the
30-step limit, unregistered SQL rejection and exact evidence logging. A mocked HTTP
transport also exercises the real OpenAI SDK request shape, without an API call.

The isolated PostgreSQL test uses a fresh explicitly configured `TEST_DATABASE_URL`.
It runs the inline graph, closes/reopens database connections, restores messages,
sends the same saved order without duplication and verifies new-thread behavior
after reset while retaining old checkpoint rows. It makes **zero paid model calls**.
The existing rollback, idempotency, cap and concurrent-budget regressions also run.
Use the stage 2 disposable local server runner to run the complete suite:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/run_local_postgres_tests.ps1
```

Actual results are in [stage3-tests.json](../reports/stage3-tests.json) and the
[stage 3 build report](../reports/stage3-verification.json). No Supabase schema or
fixture change was applied for stage 3; the pre-applied migration is reused.

## Reported live verification and remaining steps

On December 1, 2026, the user reported successful verification of all five Colab
Secrets/connections, including the session pooler on port 5432 with
`sslmode=require`, and live `gpt-6-luna` Chat Completions tool calling with
`reasoning_effort="none"`. The notebook now uses that model-specific setting for
both validation and scenario calls. This is user-reported live evidence; the local
compatibility tests use mocked requests and incur no model cost.

The user subsequently confirmed successful full live Colab initialization, including
OpenAI tool calling, Supabase inventory retrieval and PostgreSQL checkpoint initialization.
The synchronous options import is now `from supabase import ClientOptions`; the internal
base options class is not used. The PostgreSQL authentication issue was resolved by
correcting the Colab Secret, with no database-code change. These are user-reported
live observations, distinct from locally executed tests.

- Rerun the regenerated application definitions and connection cell before scenarios.
- Run each of the five scenario prompts and inspect its transcript/outcome checks.
- Restart the runtime and verify the saved thread ID restores the live conversation.
- Exercise the separate clock/receipt cells and close connections when finished.

Those live model, Colab, Supabase HTTP and SSL-pooler paths were not executed locally.
Scripted/mocked tests establish graph/control behavior, not the quality of untested
live model reasoning or resistance of its prose to every possible injection.

References: [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/quickstart),
[persistence](https://docs.langchain.com/oss/python/langgraph/persistence),
[Supabase connection methods](https://supabase.com/docs/guides/database/connecting-to-postgres).
