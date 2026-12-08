# Run the request for the CURRENT database scenario. All agent/tool events print below.
CURRENT_SCENARIO = SESSION.service.list_inventory()["scenario"]
REQUEST = SCENARIO_REQUESTS[CURRENT_SCENARIO]
TURN_RESULT = SESSION.run_turn(THREAD_ID, REQUEST["text"], request_mode=REQUEST["mode"])
print("Turn status:", TURN_RESULT["status"])
