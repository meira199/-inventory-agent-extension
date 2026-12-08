# Operator-only fixed read queries: orders, budget/caps, stable keys, due dates and audit notes.
OUTCOMES = SESSION.outcome_checks(TURN_RESULT)
assert OUTCOMES["all_passed"], "Inspect the acceptance report and tool transcript; do not infer any write failed."
