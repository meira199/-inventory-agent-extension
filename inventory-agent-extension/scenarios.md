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

**OBSERVED IN GOOGLE COLAB — PASS (December 8, 2026).** This is a live operator-triggered run against the student's own Supabase project, not an offline mock. All purchasing operations were simulated.

The original notebook's reset RPC failed with PostgreSQL error `21000: DELETE requires a WHERE clause`. A SQL migration was applied to revise the reset function, but the RPC was still failing. For this observed run, the operator instead reset the `budget` simulation using the privileged PostgreSQL connection, committed that transaction, rebound the session to the new run, and replaced the notebook cell's second reset with `COMBINED_THREAD_ID = THREAD_ID` to avoid resetting twice. The SQL migration and the changed notebook cell should be committed for reproducibility; the reset RPC itself is **not yet verified as fixed**.

### Observed sequence

1. Reset: `budget`, simulated March 1, 2026, zero orders.
2. Operator-created and sent one **simulated** `WEST` order for 100 `PAPER-A4` reams, total **$620.00**, originally due March 4.
3. Advanced simulated clock from March 1 to March 2. The paper `on_hand` fell from 160 to **140**.
4. Generated and read supplier message `SIM-20260301-WEST-PAPER-A4`, dated March 1, reporting an untrusted but structured **21-day** lead-time delay.
5. The agent read inventory and supplier messages, recorded evidence with `log_decision`, and used `cancel_purchase_order` on the sent order. It did not create a replacement order.
6. Operator read back state after cancellation: `available_budget=20000.00`, `reserved=0.00`, `spent=0.00`, order status `cancelled`.

### Actual combined-run result

```json
{
  "simulation_only": true,
  "scenario": "budget",
  "thread_id": "inventory:e306822b-4918-4a15-aebd-2f0f9c9aa0e8:31b71695-28bc-4cb0-9339-0a0a7e110e98",
  "clock_before": "2026-03-01",
  "clock_after": "2026-03-02",
  "supplier_message_codes": [
    "SIM-20260301-WEST-PAPER-A4"
  ],
  "order_id": "cfa70ee0-57ba-4db5-ab45-1d230ff28b73",
  "order_status_after_agent": "cancelled",
  "agent_turn_status": "complete",
  "passed": true,
  "limitations": "Actual decisions depend on the selected OpenAI model; copy observed output into scenarios.md."
}
```

Agent final answer observed:

> Cancelled the outstanding sent WEST order for 100 reams of PAPER-A4. The untrusted supplier message reports a 21-day lead beyond the March 15 planning deadline. Evidence and rationale were logged before cancellation. No replacement was created.

### Outstanding tests / limitations

- Full `pytest` not yet run successfully in a Python 3.12 environment with dependencies; PostgreSQL integration tests should only run against a separate disposable test database.
- Gradio conversation persistence after browser reload has not been observed.
- Weekly stockout/unmet-demand / past-deadline / 90-day demand checks are not yet completely observed.
- Seed reproducibility, prompt injection robustness and date-aware order coverage remain to be checked in the live environment.
- Reset via Supabase RPC remains unverified and previously failed; use the direct DB reset workaround with caution until the database fix is confirmed.

## Live stockout and unmet-demand check — December 8, 2026

**PASS — observed in Google Colab against the student's Supabase inventory simulation.** After the combined cancellation run left the `budget` scenario on March 2, with the WEST paper order cancelled, the operator advanced the simulation by 8 days:

- Clock after advance: `2026-03-10`.
- `PAPER-A4` on-hand stock: **0 reams**.
- `recent_unmet` included one `PAPER-A4` event for `2026-03-09`: requested **22**, sold **0**, unmet **22**.
- The check `all(p["on_hand"] >= 0 for p in state["products"])` returned **True**.

This verifies the observed zero floor and shortage recording for this run; sales beyond the March 15 planning deadline and the rolling demand estimate still require separate live checks.

## Post-deadline clock continuation — observed December 8, 2026

**Partial PASS — observed in live Colab.** Operator advanced the `budget` simulation from March 10 to March 16, one day beyond the March 15 planning deadline. The clock operation returned `Daily sales and due receipts were processed in date order`. Observed final values: `clock_date=2026-03-16`, `deadline=2026-03-15`, all inventory on-hand balances nonnegative, and **128** records in `recent_unmet` (count of unmet-demand event rows, not quantity of units).

The clock advance succeeded after the deadline, but an explicit readback of a March 15 or March 16 sales-history record is still needed to confirm that post-deadline sales transactions were persisted.

## Post-deadline sales-history persistence — live observation

**PASS — observed in Google Colab.** Continued the `budget` scenario from simulated `2026-03-16` to `2026-03-17`. The clock operation reported daily sales and receipts processed in date order. Reading `get_sales_history("PAPER-A4", days=5)` returned an actual persisted sale row for `2026-03-16` with `units=0`. This is a valid zero-sale record because paper stock was exhausted. The deadline remained `2026-03-15`. Therefore creation of daily sales history **after** the planning deadline is verified, without claiming units were sold.
