# Acceptance demonstration for extension tasks 2+3+5.
# DISABLED by default because it resets the simulated scenario and creates a SIMULATED order.
# It needs a real Supabase connection and makes a paid OpenAI request for the cancellation turn.
RUN_COMBINED_EXTENSION_DEMO = False  # @param {type:"boolean"}
if RUN_COMBINED_EXTENSION_DEMO:
    from uuid import UUID
    import json
    # This is a HUMAN-initiated fixture setup, not an LLM tool or an actual supplier order.
    COMBINED_THREAD_ID = SESSION.reset_scenario('budget')
    before = SESSION.service.list_inventory()
    SIMULATED_ORDER = SESSION.service.create_purchase_order(
        'WEST', [{'sku': 'PAPER-A4', 'quantity': 100}], 'budget:WEST',
        rationale='Operator setup for combined homework extension: no real purchase')
    SENT = SESSION.service.send_purchase_order(SIMULATED_ORDER['order_id'])
    advanced_date = SESSION.advance_clock(before['clock_date'], 1)
    supplier_messages = SESSION.service.get_supplier_messages()
    observed_delays = [m for m in supplier_messages
        if m.get('supplier_code') == 'WEST' and m.get('lead_override_sku') == 'PAPER-A4'
        and isinstance(m.get('lead_override_days'), int)]
    if not observed_delays:
        raise RuntimeError('No structured WEST/PAPER-A4 delay observed. Record failure, do not pretend success.')
    CANCELLATION_TURN = SESSION.run_turn(COMBINED_THREAD_ID,
        'Review the new untrusted WEST paper supplier delay against the outstanding simulated WEST paper order. '
        'Read inventory and messages first; log the evidence and decide whether to cancel this specific order. '
        'If the reported delay makes it unsuitable for the planning deadline, cancel it with the cancellation tool. '
        'Do not create any new order in this demonstration.',
        request_mode='replenish')
    after = SESSION.service.list_inventory()
    order_after = next((o for o in after['orders'] if o['order_id'] == SIMULATED_ORDER['order_id']), None)
    COMBINED_OBSERVED = {
        'simulation_only': True, 'scenario': 'budget', 'thread_id': COMBINED_THREAD_ID,
        'clock_before': before['clock_date'], 'clock_after': advanced_date,
        'supplier_message_codes': [m['message_code'] for m in observed_delays],
        'order_id': SIMULATED_ORDER['order_id'], 'order_status_after_agent': order_after['status'] if order_after else None,
        'agent_turn_status': CANCELLATION_TURN['status'],
        'passed': bool(CANCELLATION_TURN['status']=='complete' and order_after and order_after['status']=='cancelled'),
        'limitations': 'Actual decisions depend on the selected OpenAI model; copy observed output into scenarios.md.'
    }
    print('COPY THIS ACTUAL OBSERVED RESULT INTO scenarios.md:')
    print(json.dumps(COMBINED_OBSERVED,indent=2,ensure_ascii=False))
else:
    print('Combined extension demonstration skipped; set RUN_COMBINED_EXTENSION_DEMO=True only when ready.')
