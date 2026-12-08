# Optional explicit submission run. This resets the demo five times and makes live model calls.
# Run before closing connections. The final notebook remains output-free for submission.
RUN_ALL_SCENARIOS = False  # @param {type:"boolean"}
SCENARIO_RESULTS = []
if RUN_ALL_SCENARIOS:
    for scenario, request in SCENARIO_REQUESTS.items():
        THREAD_ID = SESSION.reset_scenario(scenario)
        result = SESSION.run_turn(THREAD_ID, request['text'], request_mode=request['mode'])
        checks = SESSION.outcome_checks(result)
        SCENARIO_RESULTS.append({'scenario':scenario,'thread_id':THREAD_ID,
            'turn_status':result['status'],'acceptance_passed':checks['all_passed'],
            'checks':checks['checks']})
    print(json.dumps(SCENARIO_RESULTS, indent=2))
    assert all(r['turn_status']=='complete' and r['acceptance_passed'] for r in SCENARIO_RESULTS), 'Inspect actual failed/unknown outcomes; do not infer write failure.'
else:
    print('Five-scenario live batch was not executed.')
