# Homework extension: verification status

This file is intentionally honest. The source ZIP was provided, but the Supabase
credentials and a disposable PostgreSQL test server were not available in this environment.

| Item | Observed in this environment | Not yet verified |
| --- | --- | --- |
| Source code and notebook generation | Python compileall passes; notebook regenerated with 52 cells, 24 code cells, empty outputs; `build_colab.py --check` passes | Live Colab execution |
| Gradio UI | `build_inventory_ui` constructed under Gradio 6.5.1, 23 components, 6 event bindings | Browser-reload persistence against actual Supabase |
| Dated stock | Pure Python offline probe passes for late March12 inbound: reorder counts 80, excludes 200 late; $300 budget causes only 40 units from WEST and 60 uncovered; after-deadline inbound requires 180 | Actual PostgreSQL daily sales, receipts, rolling 90-day estimate |
| SQL migrations | Three new ordered, source-reviewable migrations; original migrations preserved | SQL execution in PostgreSQL and migration upgrade on user's project |
| Random messages | Deterministic SQL generator and exact structured evidence validation implemented | Observed seeded repeats in PostgreSQL, actual agent interpretation |
| Cancellation | SQL RPC, cap/budget release, audit, 14th tool schema, strict guard implemented | Actual SQL idempotency and agent cancellation turn |
| Overall pytest | Attempted; **failed during collection** because LangChain, psycopg and PostgREST dependencies are unavailable, and PyPI DNS was unreachable | Full tests in Python 3.12 and disposable PostgreSQL |
| Combined run tasks 2+3+5 | Safe opt-in Colab cell 88 created | **Required live combined run still pending**; results must go to `scenarios.md` |

## Original ZIP compatibility difference

The student's existing project is not identical to the instructor's reference repository.
Before the extension it planned 180 WEST paper units for $1,033 in the no-order
`disruption` scenario (verified with its pure Python fixtures). The handout quotes
520 WEST units for $2,937 from the instructor's sample implementation. We did not
falsify that result or hard-code a quantity. Quantity planning remains the existing
project's heuristic; dated coverage is corrected around it.

## Commands used

```
python -m compileall -q src/inventory_agent scripts tests
python tests/offline_extension_checks.py
python scripts/build_colab.py
python scripts/build_colab.py --check
PYTHONPATH=src:tests pytest -q
```

The test collection failure is a **blocker**, not a passing test. A full end-to-end
claim requires running the migrations/tests in a real, isolated DB and testing the
Colab model workflow. Do not expose credentials in `pytest` logs or Git history.
