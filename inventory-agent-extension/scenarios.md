# Inventory extension — scenario / test run log

## Observed locally (no OpenAI or database)

Test command: `python tests/offline_extension_checks.py`.

- Baseline `disruption`: no sent orders, previous heuristic proposes WEST PAPER-A4,
  180 units for $1,033 (NOT the lecturer's different implementation's 520 / $2,937).
- 80 paper on hand and 200 sent due March 12: the corrected 3-day WEST reorder
  comparison uses **80**, excludes all **200** late units and reports reorder needed.
- 160 paper on hand, 200 sent due March 12 and $300 remaining: the plan proposes
  only 40 WEST units costing $284 and reports **60 units still uncovered**.
- Sent order due March 20: the March 15 coverage target ignores it and reports
  **180 units required** before new orders.
- Offline pure-engine checks: **passed**. This is NOT proof of PostgreSQL, Gradio,
  random-message generation or an OpenAI agent run.

## Changes to earlier demonstrations

- Earlier clock tests assume it only decreased stock by a flat daily amount and
  did not write sales rows. The extension sells day by day, records observed units,
  and records unmet demand after stock runs out.
- Earlier seed data used different weekday factors. This exercise's NEW migration
  normalizes history on every scenario reset to the handout's requested paper
  sequence, without editing applied migrations. Date-aware demand may shift.
- Earlier paper receipt test expected stock 200 after three days, as if no sales
  occurred. With March 1–3 sales of 20+22+20, the correct stock after receiving
  100 paper reams on March 4 is 198.
- Earlier model tool count was 13; it is now 14 after adding cancellation. The
  migration also adds `cancelled` to valid status checks.

## Required combined task-2 + task-3 + task-5 live run

**PENDING. Do not submit this section as an executed run yet.** The opt-in
Colab notebook cell `88_combined_extension_demo.py` provides an operator-started
run with an actual Supabase project and the configured OpenAI model:

1. Reset the simulated `budget` scenario, create and send a simulated WEST paper
   order as test fixture.
2. Advance the simulated clock one day, which writes actual sales observations
   and generates a structured, untrusted WEST supplier delay message.
3. Ask the agent to inspect the evidence and act, including cancellation if the
   new delay justifies it. Verify status `cancelled` and recovered simulated budget.
4. Copy the exact `COMBINED_OBSERVED` JSON printed by the notebook below, whether
   the run succeeded or failed, plus the actual agent response and database outcome.

### Actual output (paste after the live run)

```
NOT RUN / NOT OBSERVED
```

### Failure/limitations to record

- Full `pytest` could not collect in this build environment: missing pinned packages;
  no DNS connection to PyPI, and no authorized disposable Postgres server.
- The Gradio interface was constructed statically but its reload test needs a live DB.
- No model calls or cancellation RPCs have been observed here. Never present the
  expected combined-run sequence as a success before running it.
