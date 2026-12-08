# Same thread, same persisted conversation. This is an analysis-only follow-up.
FOLLOW_UP = "Summarize the existing orders, current coverage and delivery gaps. Read current inventory first, use tools for arithmetic, and log the evidence/rationale. Do not create or send any order."
FOLLOW_UP_RESULT = SESSION.run_turn(THREAD_ID, FOLLOW_UP, request_mode="analysis")
FOLLOW_UP_CHECKS = SESSION.outcome_checks(FOLLOW_UP_RESULT)
