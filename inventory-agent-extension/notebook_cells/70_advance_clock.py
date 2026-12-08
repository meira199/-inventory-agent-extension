# Explicit operator action, outside model tools. Zero means no clock change.
# The compare-and-set expected date prevents blindly replaying an uncertain advancement.
ADVANCE_DAYS = 0  # @param {type:"integer"}
if ADVANCE_DAYS:
    EXPECTED_DATE = SESSION.service.list_inventory()["clock_date"]
    CLOCK_DATE = SESSION.advance_clock(EXPECTED_DATE, ADVANCE_DAYS)
else:
    print("Simulated clock was not advanced.")
