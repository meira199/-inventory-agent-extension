# Explicit notebook utility; never a model tool or an order-approval step.
SCENARIO = "disruption"  # @param ["disruption", "anomaly", "consolidation", "budget", "injection"]
RESET_SCENARIO = False  # @param {type:"boolean"}
if RESET_SCENARIO:
    THREAD_ID = SESSION.reset_scenario(SCENARIO)  # New run UUID => new thread ID.
else:
    print("No reset performed; current scenario:", SESSION.service.list_inventory()["scenario"])
