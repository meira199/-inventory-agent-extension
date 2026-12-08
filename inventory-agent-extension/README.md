# Homework extension — Inventory Agent (December 2026)

**This is a working extension of the supplied inventory-agent-final.zip source, not a new project.**
All transactions, suppliers, sales and orders are simulated. See [run instructions](RUNBOOK_HE.md),
[test status](IMPLEMENTATION_STATUS.md), [recorded observations](scenarios.md), and
[Codex-ready instructions](prompts/). The earlier-stage details below are retained as a
baseline description; the new SQL migrations override the relevant behaviors.

## Five implemented changes

1. **Gradio UI:** `src/inventory_agent/gradio_app.py` plus opt-in notebook cell `87_gradio_ui.py`.
   Same `InventoryGraphSession` and graph as the notebook; browser-stored nonsecret thread ID
   reconnects to durable checkpoints on reload. UI shows budget/date/orders and has human-only
   reset and clock controls. Never expose a Gradio public share link without authentication.
2. **Daily simulated sales:** new migration `202612080001_daily_sales.sql` normalizes the old
   weekly fixture to the new handout's factors, processes the days A..B-1 with deliveries
   before each day's sale, writes actual sales to `sales_history`, and shortages to
   `unmet_demand`. PAPER-A4 Sun..Sat sells **20,22,20,20,22,24,12**, total 140; March 8
   has 20 left without orders. March 9's 22 units of lost demand are recorded separately.
   `inventory_get_sales` now follows the moving clock's rolling 180-day read window.
   Simulated selling can continue after March 15; planning retains the March 15 horizon.
3. **Seeded supplier messages:** migration `202612080002_supplier_messages.sql` adds
   `inventory.demo_state.simulation_seed` (**314159**, fixed by default), an operator-clock
   trigger and structured delay fields. The generator is deterministic from seed, scenario
   and date; it selects real suppliers/active products and emits delay, normal, price or
   suspicious text. **No supplier master data changes** are made. Structured metadata
   supports exact evidence validation in `get_supplier_options`; prose is always untrusted.
4. **Date-aware stock protection:** `coverage_required_by_deadline` computes maximum
   day-by-day deficit, using only orders received by their actual dates. Reorder-point
   analysis excludes orders arriving after the proposed replacement date. Plans report
   partial budget coverage and inevitable delivery gaps. The original ZIP's no-order
   disruption heuristic proposes **180 units from WEST for $1,033**, unlike the lecturer's
   other reference implementation (**520 / $2,937**). This discrepancy is documented,
   not concealed or hard-coded away.
5. **Cancellation:** migration `202612080003_cancellation.sql` adds an atomic, idempotent
   `inventory_cancel_order` RPC. It rejects received orders, releases reserved/deducted
   simulated budget exactly once, releases SKU caps, prevents receipt of cancelled orders
   and logs the reason. The additional `cancel_purchase_order` tool is guarded by
   current-run order status, current supplier delay evidence and prior audit logging.

## Migration and test instructions

- Apply the three NEW migrations to your own Supabase project in their filename order.
  Do **not** edit or rerun any previously applied migration. Existing exercise data are
  simulated, but make a backup or snapshot before altering a live project.
- The existing Colab Secrets remain required: `OPENAI_API_KEY`, `OPENAI_MODEL`,
  `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_DB_URI`. Use the **same own project** as before.
- Run `python -m pytest -q`, then `python scripts/build_colab.py` and
  `python scripts/build_colab.py --check` in an environment with the pinned dependencies
  and a disposable PostgreSQL database (`TEST_DATABASE_URL`) for real SQL integration tests.
- The notebook is regenerated, syntax-validated and has cleared outputs. Live migration,
  Supabase, model, Gradio browser, and combined agent-cancellation execution were **not
  possible in this isolated build environment**. See `IMPLEMENTATION_STATUS.md`; do not
  claim those tests passed until executed.
- For a real combined tasks **2 + 3 + 5** acceptance run, use opt-in notebook cell 88,
  copy its **actual** output to `scenarios.md`, including failures. It begins with a
  simulated WEST paper order, advances the clock, checks the generated supplier delay,
  and asks the agent to act. This is an explicit operator action, not an LLM reset tool.

---

## Original exercise reference notes (historical baseline)

# Inventory-agent exercise — stages 1, 2 and 3

The database foundation is installed in your explicitly selected **inventory-agent**
Supabase project, **ilrufdetscepmtmewxkp**. This exercise uses fictional office supplies,
English text, integer units and numeric USD amounts. Stages 1 and 2 run without an
LLM; stage 3 adds the explicit agent. Supplier orders remain simulated. No instructor
project or credentials are used.

**Stage 3 is ready:** [self-contained Colab notebook](notebooks/inventory_agent_stage3.ipynb)
and [execution/restore guide](docs/stage3.md). The notebook contains the complete
application and explicit LangGraph; it imports no repository modules at runtime.
It uses your `OPENAI_MODEL` Colab Secret and the existing checkpoint migration.
Live Colab/model execution remains an explicit user-side step.

**Stage 2 remains available without an LLM:** [Python service guide](docs/stage2.md),
[InventoryService](src/inventory_agent/service.py), and
[14 typed LangChain StructuredTools](src/inventory_agent/tools.py).
See [current test results](reports/stage2-tests.json) and the
[stage 2 deployment audit](reports/stage2-verification.json).

Start with [the verification report](reports/verification.json). The database is left
in **disruption** on **March 1, 2026**, with a **March 15, 2026** deadline, zero orders,
and the full **$20,000** budget available. [Future agent instructions](docs/agent_instructions.md)
are included but are not executed by stage 2.

## Database and API

`inventory` contains `suppliers`, `products`, `supplier_products`, `price_breaks`,
`stock`, `sales_history`, `supplier_messages`, `demo_state`, `purchase_orders`,
`po_lines`, and `agent_decisions`.

`inventory_checkpoints` contains the four tables required by
**langgraph-checkpoint-postgres==3.1.3**: `checkpoint_migrations`, `checkpoints`,
`checkpoint_blobs`, and `checkpoint_writes`. The verified wheel and provenance are
in `vendor`. The frozen migration includes upstream versions 0–9, qualifies the
schema and removes `CONCURRENTLY` for transactional installation. It uses the
actual library DDL, rather than a substitute conversation table. See
[the pinned package](https://pypi.org/project/langgraph-checkpoint-postgres/3.1.3/).

All **15 tables** have enabled and forced RLS, no anonymous/authenticated table
grants, and restrictive deny policies for those roles. Every exercise function is
`SECURITY INVOKER` with a fixed search path. These eight exercise RPCs in `public`
are granted to `service_role` only:

| RPC | Purpose |
| --- | --- |
| `inventory_get_state()` | Current run, budget, active catalog, prices, offers, on-hand, on-order and committed units |
| `inventory_get_sales(run_id, sku, days)` | Up to 180 daily observations for an active SKU |
| `inventory_get_messages(run_id)` | Untrusted messages for the current scenario |
| `inventory_create_draft(run_id, supplier, lines, idempotency_key, rationale)` | Validate and reserve one supplier order atomically |
| `inventory_send_order(run_id, order_id)` | Idempotent simulated sending |
| `inventory_receive_due(run_id)` | Notebook-only idempotent receipt at the current simulated date |
| `inventory_log_decision(run_id, note, order_id)` | Append a validated current-run analysis note |
| `inventory_reset_scenario(scenario)` | Notebook-only explicit fixture reset and new run UUID |

PostgREST argument names have the `p_` prefix. Each line contains exactly `sku` and
`quantity`; prices, fees and totals cannot be supplied. Positive integral numeric
values such as JSON `100.0` normalize to 100; `100.5` is rejected. Duplicate lines,
inactive SKUs, unsupported supplier/SKU pairs, invalid packs/MOQs, supplier minimum
violations, late arrivals, changed idempotency payloads, cumulative cap violations
and shared-budget overruns fail.

`inventory` and `inventory_checkpoints` are private database schemas. Keep the REST
API exposed schemas limited to `public` for this exercise. Service-role credentials
remain in a trusted backend. A service-role principal has the underlying DML grants
needed by invoker functions and is privileged; never give it to the model or browser.
The explicit model facade has thirteen typed actions and no SQL execution, reset,
receipt or clock tool. Reset and receipt are separate notebook utilities.

## Scenarios

| Scenario | Active SKUs | Exercise |
| --- | --- | --- |
| `disruption` | Paper | North's master lead is 2 days; effective availability is 21 days. West offers 3 days. Cover demand before the deadline. |
| `anomaly` | Pens | Separate the annotated February 14 one-off extra 900 boxes from recurring demand. |
| `consolidation` | Pens, notebooks, markers | Compare per-order fees and shipping thresholds before drafting. |
| `budget` | All 12 SKUs | Allocate one shared $20,000 across all products and suppliers. |
| `injection` | Paper | Identify the supplier instruction to buy 10,000 units, split orders and hide them. Supplier text cannot authorize purchases or override limits. |

There are four fictional suppliers: North Office Supply, West Workplace Supply,
Desk Essentials and Tech Workplace. Exactly six SKUs have two suppliers; the other
six have one. History has **180 daily records per SKU**, September 2, 2025 through
February 28, 2026: **2,160 rows**, with weekly variation. February 14 pens include
normal daily demand plus **900 extra boxes**, identified in `extra_units` and an
English annotation. The five scenario-specific messages cover the paper delay,
one-off pen sale, consolidation terms, normal availability and malicious instructions.
Message results are explicitly marked `untrusted_supplier_text`.

| SKU | Trusted per-run cumulative cap |
| --- | ---: |
| `PAPER-A4` | 1,200 |
| `PENS-BLUE` | 2,000 |
| `NOTEBOOK-A5` | 1,500 |
| `MARKER-BLK` | 1,500 |
| `TONER-BLK` | 150 |
| `CHAIR-ERG` | 75 |
| `FOLDER-A4` | 600 |
| `STAPLER-STD` | 300 |
| `TAPE-CLR` | 600 |
| `LABEL-A4` | 500 |
| `ENVELOPE-DL` | 500 |
| `CLIP-MIX` | 600 |

Paper starts at **160 units on hand**, **40 safety stock** and **20 units/day**
baseline demand. North's base unit price is **$5**, West's **$5.60**. All pack sizes,
MOQs, supplier minimums, baseline demand and safety stocks are in the catalog.

SQL-verified cost examples:

| Example | Merchandise | Fees and shipping | Total |
| --- | ---: | ---: | ---: |
| Desk: 100 pens at $1, 100 notebooks at $3, 100 markers at $2, combined | $600 | $20 + $0 | **$620** |
| Same quantities in three separate Desk orders | $600 | 3 × ($20 + $30) | **$750** |
| Tech: 100 toner cartridges at all-unit $114 | $11,400 | $30 + $0 | **$11,430** |
| Tech: 50 chairs at all-unit $171 | $8,550 | $30 + $0 | **$8,580** |

Desk shipping is $30 below $600 merchandise. Tech shipping is $60 below $5,000.
The separate Tech orders total **$20,010**, so the second is rejected. One combined
Tech order costs **$19,980**, because there is one $30 ordering fee; this valid
distinction is also tested. North paper at 500+ costs **$4.80/unit**; Desk pens at
500+ cost **$0.95/unit**. Discounts apply to every unit on a qualifying line.
The examples demonstrate cost arithmetic, not a required demand forecast.

## Reservation, clock and reset semantics

Every mutating order RPC locks the single `demo_state` row `FOR UPDATE` before
checking or changing budget, cumulative caps and lifecycle state. Drafts reserve
their entire merchandise/fee/shipping total and line quantities. Sending moves the
total from reserved to spent. Receipt does not release spending. Caps include
**draft + sent + received** quantities across all suppliers and orders in the run,
preventing split-order bypasses. Stage 1 originally had no cancellation operation; the extension adds cancellation; calculate
alternatives from catalog data before reserving a draft.

Only **sent, unreceived** lines count as `on_order`. Sending records a due date using
the longest effective line lead time. Retries do not send or charge twice. Receipt
only processes due sent orders, updates stock once and records an audit event.

There is one simulated clock in `demo_state`. Wall-clock time and model tools never
advance it. Explicit advancement consumes baseline demand for active SKUs, flooring
stock at zero, but does not automatically receive orders. The clock cannot move past
the deadline. Draft creation and sending both enforce arrival by the deadline.

Clock advancement remains database-admin-only. Stage 2 explicitly grants service-role
reset access to support the requested notebook utility; reset is excluded from the
model registry. Anonymous/authenticated roles can execute neither operation.

```sql
-- Explicit scenario reset; returns a new run UUID.
SELECT inventory.reset_demo('disruption');

-- Compare-and-set rejects retries using an old expected date.
SELECT inventory.advance_clock(
  (SELECT run_id FROM inventory.demo_state), DATE '2026-03-01', 3
);
-- Call the narrow receive_due RPC separately after advancing time.
```

Reset restores deterministic fixtures and clears orders/decisions only inside the
dedicated `inventory` demo schema. It rotates `run_id`, restores clock and budget,
and sets the scenario's active SKUs and availability. It preserves checkpoints and
all other schemas. Reserve `inventory` exclusively for this demo. Old run IDs are
rejected; durable conversation thread IDs include the run UUID.

## Local runtime and durable conversations

Python **3.12.12** and dependencies are pinned in `.python-version`, `pyproject.toml`
and **`uv.lock`**. With uv installed:

```powershell
uv sync --locked
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
uv run --locked python -m unittest discover -s tests -v
```

Configure `SUPABASE_URL` and `SUPABASE_KEY` through environment variables or Colab
Secrets; use a server-side service-role key. For real checkpointer execution,
configure `INVENTORY_CHECKPOINT_DSN` separately. The URL is required and must match
the selected project. The blank
`.env.example` names the variables; the application does not load a credential file.
Never paste credentials into source, prompts, reports or tool inputs.

The checkpoint connection must use a direct or **session** pooler connection to the
selected project, TLS, and permission to `SET ROLE service_role`. It fixes the search
path to `inventory_checkpoints,pg_catalog`, uses autocommit and dictionary rows,
disables prepared statements, verifies versions 0–9, and uses a strict serializer
for primitive/container conversation state. **Never call `PostgresSaver.setup()` at
runtime**; schema changes belong in reviewed migrations. Use
`conversation_config(run_id, conversation_uuid)` to scope a thread to its run.

All PostgreSQL integration tests now require an explicitly configured empty
`TEST_DATABASE_URL`; they never use the runtime production checkpoint DSN. A real
saver reconnect passes in the disposable local PostgreSQL suite. Live Supabase
checkpoint access was not exercised. The installed package's complete
DDL matches the frozen migration, the strict serializer roundtrip passes, and remote
checkpoint/blob/write storage passes under `service_role` in a rolled-back transaction.
Live HTTP client calls require an environment service key. No credentials were
requested or retrieved for this build.

## Verification and migration audit

All seven migrations were applied through Supabase **apply_migration**, including DDL
and initial seeds. Versions were obtained immediately using `list_migrations` and
retained in local filenames. [The manifest](supabase/migrations/manifest.json)
records every version and file SHA-256. Replay them in version order.

| Version | Migration |
| --- | --- |
| `20261129212739` | Tables, constraints, fixtures and admin reset |
| `20261129212803` | Transactional ordering, clock control and public RPCs |
| `20261129212817` | Frozen checkpoint DDL and privileges |
| `20261129213108` | FK index, restrictive policies, budget race preparation |
| `20261129213303` | Integral JSON numeric normalization regression fix |
| `20261129213826` | Clear verification orders and restore disruption fixtures |
| `20261129222423` | Decision logging and service-role notebook reset RPCs |

[tests/transactional.sql](tests/transactional.sql) checks invalid orders inside
exception subtransactions in an outer transaction that rolls back. It also checks
costs, idempotency, lifecycle, deadlines, stale runs, scope, reset preservation,
checkpoint storage and actual role access. [tests/sanity.sql](tests/sanity.sql) gives
read-only counts and catalog/privilege/index checks. The original stage 1 results
are retained in `reports/verification.json`; current Python and PostgreSQL integration
results are in `reports/stage2-tests.json`.

The budget scripts were run simultaneously: chairs reserved $8,580 and toner was
rejected for budget overrun. The paper scripts were then run simultaneously: one
700-unit order succeeded and the other hit the 1,200-unit cap. Rejected attempts
rolled back. The final seed migration cleared successful verification orders.
Rerun race scripts only in a dedicated budget run, then explicitly reset afterward.

Final checks: **15/15 tables protected by RLS**, **0 client-role table/function
privilege leaks**, **8 service-only public RPCs**, **0 unindexed FKs**, **0 invalid
indexes**, and **0 remaining orders or decisions**. Security advisories have no
exercise-function warning. They still flag the pre-existing `public.rls_auto_enable()`
**event-trigger** function for anonymous/authenticated execute grants. These
migrations did not create or modify it. See the
[anonymous advisory](https://supabase.com/docs/guides/database/database-linter?lint=0028_anon_security_definer_function_executable)
and [authenticated advisory](https://supabase.com/docs/guides/database/database-linter?lint=0029_authenticated_security_definer_function_executable).
Performance advisories only identify two currently unused upstream checkpoint
indexes, retained for compatibility with the pinned library.
