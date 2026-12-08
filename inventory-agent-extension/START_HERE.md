# Final submission and observed verification

The submission covers the requirements supplied in this conversation. No separate
institutional assignment sheet/rubric was supplied; requirements outside that record
cannot be certified here.

## Observed locally

The complete suite ran on Python 3.12.12 and a disposable PostgreSQL 17.12 database:
**76 tests passed, zero failures/errors/skips**. See `reports/stage3-tests.json`.
The five scenario cases also ran against actual PostgreSQL RPCs and the deterministic
Python service; their actual records are in `reports/stage4-scenarios.json`.
These cases are explicitly **not live-model scenario executions**.

The suite covers synchronous public Supabase ClientOptions initialization without
network calls, both gpt-6-luna reasoning-effort request paths, Decimal calculations,
90-calendar-day demand/exclusions, price breaks, consolidation, budget/caps, receipt
scheduling, transaction rollback, idempotency, concurrent budget enforcement, strict
tool access, isolated inline graph execution, and PostgreSQL checkpoint reconnection.
The notebook is regenerated from source, structurally/syntactically validated and
has empty outputs and null execution counts. Its 46 cells include 21 code cells.

## User-reported live evidence

The user confirmed successful Colab initialization: OpenAI Chat Completions tool
calling, Supabase inventory retrieval and PostgreSQL checkpoint initialization.
The working compatibility settings are the public synchronous
`from supabase import ClientOptions` export and `reasoning_effort="none"` for
`gpt-6-luna`. The model ID still comes from OPENAI_MODEL. PostgreSQL authentication
was resolved by correcting the Colab Secret, without database-code changes.
No credentials or live model calls were needed for local finalization.

## Mandatory live execution still unverified

1. In Colab, rerun the regenerated definitions/connection cells using the already
   configured Secrets. Before the close cell, enable `RUN_ALL_SCENARIOS` in the
   optional five-scenario cell. It explicitly resets the demo for each scenario,
   creates a new thread ID, prints every agent/tool event and collects actual
   acceptance results. Inspect all five results; a stopped/unknown turn is not proof
   that a write failed. Keep stable keys and read current state.
2. Save the actual live transcripts and acceptance results as execution evidence.
   Initialization success alone does not establish live scenario success, correct
   model reasoning, or prompt-injection behavior. The submitted notebook itself
   should retain cleared outputs; keep evidence separately without credentials.
3. Save a thread ID and restart the Colab runtime, restore the same thread without
   resetting, then execute a follow-up. Verify conversation restoration. In a suitable
   run, explicitly advance the clock, receive due orders twice, and verify stock
   changes once; close the connections afterward.

No live scenario or runtime-restart result is fabricated or marked passed locally.
Outcome checks establish constraints, not optimal purchasing or absence of gaps.
No baseline agent, multi-agent system, human approval flow or real supplier
communication was added.

## Contents and reproduction

- `notebooks/inventory_agent_stage3.ipynb`: complete standalone Colab application.
- `src/`, `notebook_cells/`: matching application and operator-cell Python sources.
- `supabase/migrations/`: all seven applied versioned migrations and hash manifest.
- `tests/`, `scripts/`: unit/integration/inline tests, builder and local test runner.
- `pyproject.toml`, `uv.lock`, `requirements-colab.txt`: pinned dependencies.
- `docs/`, `reports/`: usage, actual local results, user-reported live evidence and limits.
- `vendor/`: pinned checkpoint wheel/source provenance and license used by DDL tests.
- `MANIFEST.json`, `SECRET_SCAN.json`: packaged file hashes and credential scan results.

Use `uv sync --locked`, then `python scripts/build_colab.py --check`.
The complete PostgreSQL suite requires a dedicated empty TEST_DATABASE_URL, or the
documented optional Windows local PostgreSQL runner. No test infers an instructor
database. Local binaries, virtual environments, caches, actual .env files and IDE
configuration are intentionally excluded from the ZIP.
