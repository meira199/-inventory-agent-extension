# Stage 2: deterministic Python tools, without an LLM

Use Python **3.12**. `supabase==2.24.0`, `langchain-core==1.8.5`,
`pydantic==2.14.4`, the checkpoint package and every transitive dependency are
pinned in `pyproject.toml` and `uv.lock`.

```powershell
uv sync --locked
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
uv run --locked python -m unittest discover -s tests -v
```

The SDK reads **SUPABASE_URL** and **SUPABASE_KEY** from the process environment,
falling back individually to Colab Secrets via `google.colab.userdata.get`.
The URL must match your explicitly selected inventory-agent project
`ilrufdetscepmtmewxkp`. Use a server-side service-role key because anonymous and
authenticated access is denied. Do not paste the key into source, notebook cells,
prompts, outputs or reports. No credentials are printed and SDK errors are redacted.
No credential file is loaded. The blank `.env.example` only names configuration variables.

In Colab, install the project dependencies with the supplied lock-derived environment
or copy the project and use `uv sync --locked`; put the two configuration values in
Colab Secrets and permit the notebook to access them. Then import the service:

```python
from inventory_agent import InventoryService
from inventory_agent.tools import model_tools
from inventory_agent.notebook import reset_scenario, receive_due

service = InventoryService.from_environment()
inventory = service.list_inventory()
paper_demand = service.estimate_demand('PAPER-A4')
paper_options = service.get_supplier_options('PAPER-A4')
plan = service.plan_orders()  # Read-only; no orders are created or sent.
tools = model_tools(service)  # list[StructuredTool], with 14 explicit typed schemas in this extension.
```

For imports from a checkout, add its `src` directory to Python's module search path
(the PowerShell example does this). There is no agent loop, LLM client or model call.

## InventoryService and typed tools

| Method / tool | Behavior |
| --- | --- |
| `list_inventory` | Active products, positions, clock, run UUID and shared budget |
| `get_sales_history` | Previous 1–180 calendar days, annotations and stable sales IDs |
| `get_supplier_options` | Prices, breaks, packs/MOQs, order minimums, fees and analytical leads |
| `get_supplier_messages` | Current-scenario untrusted messages |
| `estimate_demand` | Fixed 90-calendar-day mean and annual demand |
| `calculate_eoq` | Feasible candidate EOQ analysis with all-unit pricing and delivery charges |
| `reorder_point` | Demand × lead + safety stock; position = on_hand + on_order |
| `predict_stockout` | 366-day projection with sent-order receipt scheduling and gaps |
| `order_total_cost` | Delivered supplier-basket quote, without a reservation |
| `plan_orders` | Read-only urgency-first, budget/deadline/cap constrained heuristic |
| `create_purchase_order` | SQL-validated atomic **draft**, reserving budget and caps |
| `send_purchase_order` | Idempotent simulated send |
| `log_decision` | Validated audit note, optionally linked to a current-run order |

`model_tools(service)` uses LangChain `StructuredTool` and explicit Pydantic argument
schemas. Unknown fields are forbidden, including nested line/override fields.
Quantities are strict positive integers. Model-facing tools accept no client/key,
URL, SQL, budget override, cap override, unit price or total. The service owns its
gateway and binds to one run UUID; an external reset produces a stale-context error.

Only the three write tools above use write RPCs. Reads also use narrow RPCs; no
runtime `.table().insert/update/delete` or SQL execution interface exists.
Creation does not pre-reject the existing draft's own reservation on an idempotent
retry: SQL checks the canonical payload and returns the existing order first.
RPCs remain authoritative for pricing, fees, deadline, current shared budget and
committed cumulative SKU caps when concurrent operations race with analysis.

## Demand and stock conventions

The demand window is **[simulated_clock − 90 days, simulated_clock)**. Missing days
and explicit zero-sales days contribute zero; the denominator is always **90**.
Annual demand is daily demand × **365**. Wall-clock time is never used.

Stage 1 has one aggregate per `(sku, sale_date)`, so a sales ID is the stable composite
string `SKU:YYYY-MM-DD`, e.g. `PENS-BLUE:2026-02-14`. Only actual, annotated records
for the requested SKU inside this 90-day window may be excluded. Cross-SKU, unknown,
out-of-window, unannotated and duplicate exclusion IDs are rejected.

**Intentional simplification:** excluding the annotated February 14 aggregate
removes its ordinary pen sales as well as the extra 900 boxes. The denominator stays
90. Results report `excluded_units` and `ordinary_units_removed`; the tool does not
silently subtract only `extra_units`.

Stockout prediction runs for **366 days**, including today. Sent/unreceived orders
arrive at the **start** of their due dates, before daily demand. Drafts and already
received orders are excluded. An overdue sent receipt is projected today, with that
assumption stated in the result. Daily unmet demand is lost sales rather than
backorders, matching the stage 1 stock-floor behavior. A stockout date is the first
date on which available stock cannot fulfill that day's demand. Gaps can close when
a later receipt arrives. Zero demand produces zero EOQ and no stockout.

## EOQ and delivered basket costs

All calculations use **Decimal**, with a fixed 40-digit working context. SDK JSON
numbers are converted at the boundary; binary float arithmetic is never used for
inventory/cost calculations. Displayed money is a two-place string, rounded HALF_UP.

`EOQ = sqrt(2 × D × S / H)`, where D is annual demand, S is the applicable ordering
plus shipping cost per order, and **H = applicable all-unit price × annual holding
rate** (default rate `"0.20"`). The pure `arithmetic.eoq(1000, 10, 2)` returns **100**.

Candidate evaluation considers MOQ, pack-rounded target quantities, EOQ rounded
both down and up to packs, each all-unit discount threshold, free-shipping thresholds,
supplier minimum-merchandise thresholds and the remaining cap. Price-dependent
thresholds are considered for each tier price. Every candidate is repriced and
checked for actual MOQ, pack, minimum and cap feasibility. Annual comparison cost is
`D × price + (D / Q) × (ordering + shipping) + (Q / 2) × H`.

A delivered supplier basket pays **one ordering fee and one shipping fee**, after
adding all lines' merchandise. The verified examples are $750 for three separate
Desk orders versus $620 combined; $11,430 for 100 Tech toner and $8,580 for 50 chairs.
Those two separate Tech orders exceed the $20,000 shared budget by $10; combining
them into one order costs $19,980 because it saves one ordering fee.

`order_total_cost` is an analysis quote, not a budget reservation or delivery promise.
Only the database validates a draft against concurrent reservations and actual
stored lead/deadline rules.

## Planning heuristic and lead evidence

The planner covers demand **through the deadline date inclusively**, plus safety
stock. It ranks active SKUs by predicted stockout date, then SKU for deterministic
ties. For each SKU it evaluates supplier/quantity candidates and the incremental
cost of adding the line to that supplier's existing basket. It favors covering the
required quantity, then reducing delivery gaps, then delivered cost. It groups
selected lines by supplier and computes each order's due date from the longest lead.
If budget requires, it shrinks quantities **one pack at a time**, repricing after
each reduction because all-unit tiers and shipping charges are discontinuous.

The trusted budget comes from `budget − reserved − spent`; remaining SKU capacity
comes from `cumulative_cap − committed_units`. Existing drafts are subtracted from
new target needs to avoid duplicate planning, while staying excluded from sent-order
stock projections. Partial targets, unplanned SKUs, later shortages and pre-delivery
gaps remain explicit. New deliveries are conditional on immediately sending the
proposed orders; planning itself writes nothing. This is an **explainable heuristic**,
not a global optimum, a guarantee that all demand is met, or an exhaustive search.

Lead overrides require SKU, supplier, days and a current-scenario evidence message
ID. The deterministic fixture adapter recognizes only the explicit paper-delay and
normal-availability facts from stage 1. Arbitrary supplier prose, including the
malicious paper message, cannot authorize a lead override. Unsupported/mismatched
facts are rejected. Overrides change analytical results only, never master rows or
RPC payloads. The database still uses its stored effective availability at write time.
`inevitable_gap_before_delivery` uses the earliest feasible considered supplier
arrival; `gap_before_selected_delivery` also exposes delay from the actual choice.

## Notebook utilities and database extension

```python
# Explicit, destructive-to-this-demo reset; choose a scenario intentionally.
reset_scenario(service, 'anomaly')
clean = service.estimate_demand('PENS-BLUE', ['PENS-BLUE:2026-02-14'])

# Separate notebook operation at the CURRENT simulated date; never advances time.
receipts = receive_due(service)
```

Neither utility appears in the model tool list. Clock advancement stays a separate
database-admin operation from stage 1; stage 2 provides no clock tool.

Migration **20261129222423_inventory_stage2_tools.sql** was applied through Supabase
`apply_migration` and saved locally. It adds the `analysis_logged` audit event,
`public.inventory_log_decision` and `public.inventory_reset_scenario`. As requested
for the notebook utility, it grants service-role execution of the validated reset
implementation; this changes stage 1's admin-only reset permission. All eight RPCs
are security-invoker, service-role-only and denied to anonymous/authenticated roles.
There is no new seed or live demo reset. The clock permission is unchanged.

## Tests and limitations

`tests/test_stage2.py` covers EOQ/rounding, tier/minimum/free-shipping candidates,
missing/zero days, exact exclusion rules, consolidation, invalid quantities, cumulative
caps, scheduled receipts, disruption switching, budget shrinking, inevitable gaps,
tool schemas, write routing and run binding. `test_client.py` tests the Supabase SDK
call boundary, environment/Colab loading and credential-safe errors.

`tests/test_postgres_integration.py` requires an **explicit TEST_DATABASE_URL**. It
refuses the selected live project and checks that the target database is empty
before creating roles or applying local migrations. A normal test run with no URL
skips this suite; it never derives a URL from Supabase credentials. Use a dedicated
empty PostgreSQL 15+ database and a test administrator capable of creating test roles.
The harness removes only the schemas/functions/roles it created in that empty target.
It also rejects an already initialized database rather than clearing it automatically.

On Windows, the optional explicit local runner creates a new loopback-only database,
sets TEST_DATABASE_URL only for the test process, preserves any prior environment
value, runs the suite, and stops its server in `finally`. It uses no password and
does not connect to a Supabase project. Test data and server files stay in ignored
`.tools`; no system PostgreSQL service is installed.

```powershell
# Optional disposable server binaries; pinned test-only tooling.
npm.cmd install --prefix .tools/pg-runtime --no-audit --no-fund --save-exact @embedded-postgres/windows-x64@17.12.0-beta.19
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/run_local_postgres_tests.ps1
```

The process-only PowerShell override does not alter machine execution policy.
PostgreSQL integration tests cover migration replay, actual invoker privileges,
rollback, rejected orders, idempotency, receipt scheduling, split-order caps,
concurrent shared-budget enforcement, real RPC-backed Python planning and checkpoint
persistence across connections. [Test results](../reports/stage2-tests.json) record
the actual Python/PostgreSQL versions and pass/skip counts without a DSN or credentials.

The Supabase HTTP SDK boundary is mocked in unit tests; live RPC bodies are tested
through real PostgreSQL connections. Live Supabase HTTP/Colab access and the optional
production checkpoint connection were not exercised because those environment
credentials are unset. Integration tests intentionally never use the runtime
production checkpoint DSN; the former stage 1 production smoke test has been
replaced by a reconnect test in the empty TEST_DATABASE_URL suite.
The selected project was inspected via MCP, the extension
migration applied, and grants checked read-only; its scenario, run UUID, stock,
clock, budget and zero-order state were preserved. No LLM is included.

API references: [Supabase client initialization](https://supabase.com/docs/reference/python/initializing),
[Supabase RPC calls](https://supabase.com/docs/reference/python/rpc),
[StructuredTool.from_function](https://reference.langchain.com/python/langchain-core/tools/structured/StructuredTool/from_function).
