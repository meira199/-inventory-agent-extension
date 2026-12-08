# Separate explicit notebook utility: receipt does not advance time.
RECEIVE_DUE = False  # @param {type:"boolean"}
if RECEIVE_DUE:
    RECEIPT_RESULT = SESSION.receive_due()
else:
    print("No receipt operation was requested.")
FINAL_OUTCOMES = SESSION.outcome_checks()
