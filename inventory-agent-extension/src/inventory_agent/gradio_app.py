"""Human-only Gradio controls and a durable, browser-restored conversation.

The browser receives no database credentials and never sees the admin connection.
Reset and clock advancement are direct operator operations, NOT model tools.
"""
from __future__ import annotations
import gradio as gr
from langchain_core.messages import HumanMessage,AIMessage

SCENARIOS=['disruption','anomaly','consolidation','budget','injection']

def _public_state(service) -> tuple[str,list[dict]]:
    current=service.list_inventory()
    lines=[
        f"**Scenario:** {current['scenario']}  |  **Simulation date:** {current['clock_date']}",
        f"**Planning deadline:** {current['deadline']}  |  **Remaining budget:** ${current['available_budget']}",
        f"**Reserved:** ${current['reserved']}  |  **Spent:** ${current['spent']}",
        f"**Active SKUs:** {', '.join(p['sku'] for p in current['products'])}",
    ]
    if current.get('recent_unmet'):
        lines.append(f"**Recorded unmet-demand events (last 30 days):** {len(current['recent_unmet'])}")
    return '\n\n'.join(lines),current['orders']

def _visible_history(session,thread_id: str) -> list[dict]:
    if not thread_id: return []
    values=session.graph.get_state(session._config(thread_id)).values or {}
    history=[]
    for item in values.get('messages',[]):
        if isinstance(item,HumanMessage) and isinstance(item.content,str):
            history.append({'role':'user','content':item.content})
        elif isinstance(item,AIMessage) and isinstance(item.content,str) and item.content.strip():
            history.append({'role':'assistant','content':item.content})
    return history

def build_inventory_ui(session):
    """Use the same InventoryGraphSession as the notebook (same model, graph, tools and DB)."""
    with gr.Blocks(title='Inventory Agent — Simulated Operations') as demo:
        gr.Markdown('## Inventory Agent · Manager Console\nAll inventory and supplier actions are **simulated**.')
        browser_thread=gr.BrowserState(default_value='',storage_key='inventory-agent-exercise-thread-v2',
                                       secret='inventory-agent-exercise-browser-state-v2')
        current_thread=gr.Textbox(label='Current conversation ID (nonsecret)',interactive=False)
        with gr.Row():
            with gr.Column(scale=3):
                chat=gr.Chatbot(label='Conversation',height=360)
                question=gr.Textbox(label='Ask the inventory agent',placeholder='Check if paper needs an order')
                request_mode=gr.Radio(['analysis','replenish'],value='analysis',label='Request mode')
                with gr.Row():
                    send=gr.Button('Send to agent',variant='primary')
                    fresh=gr.Button('New conversation')
            with gr.Column(scale=2):
                scenario=gr.Dropdown(SCENARIOS,value='disruption',label='Scenario to reset')
                reset=gr.Button('Reset selected scenario (operator only)')
                days=gr.Number(value=1,precision=0,minimum=1,maximum=14,label='Advance days (1–14)')
                advance=gr.Button('Advance simulated clock (operator only)')
                details=gr.Markdown(label='Run state')
                orders=gr.JSON(label='Orders in current run')
                feedback=gr.Markdown(value='Ready. An agent turn may call external tools; the interface remains busy until completion.')

        def restore(thread):
            try:
                state=session.service.list_inventory()
                if thread:
                    try:
                        session.inspect_thread(thread)
                        restored=thread
                    except Exception:
                        restored=session.new_thread_id()
                else: restored=session.new_thread_id()
                details_value,orders_value=_public_state(session.service)
                return restored,restored,_visible_history(session,restored),state['scenario'],details_value,orders_value,'Conversation ready.'
            except Exception:
                return '', '', [],'disruption','Unable to load current scenario.',[], 'Connection/state is unavailable; reconnect in Colab.'

        def submit(text,thread,mode):
            if not isinstance(text,str) or not text.strip():
                detail,order_state=_public_state(session.service)
                return _visible_history(session,thread), '',detail,order_state,'Enter a nonempty request.'
            try:
                if not thread: thread=session.new_thread_id()
                result=session.run_turn(thread,text,request_mode=mode)
                detail,order_state=_public_state(session.service)
                state_message=('Completed' if result['status']=='complete' else
                    'Turn stopped; inspect existing orders before retrying because writes may have committed.')
                return _visible_history(session,thread), '',detail,order_state,state_message
            except Exception:
                detail,order_state=_public_state(session.service)
                return _visible_history(session,thread), '',detail,order_state,'Turn failed or was interrupted; inspect orders before retrying.'

        def start_new():
            thread=session.new_thread_id()
            detail,order_state=_public_state(session.service)
            return thread,thread,[],detail,order_state,'New conversation started. Existing checkpoints remain in PostgreSQL.'

        def reset_operator(selected):
            try:
                if selected not in SCENARIOS: raise ValueError('Invalid scenario')
                thread=session.reset_scenario(selected)
                detail,order_state=_public_state(session.service)
                return thread,thread,[],selected,detail,order_state,'Scenario reset; switched to new run and thread.'
            except Exception:
                detail,order_state=_public_state(session.service)
                return gr.skip(),gr.skip(),gr.skip(),gr.skip(),detail,order_state,'Reset may have committed; verify run ID before retrying.'

        def advance_operator(n):
            try:
                if isinstance(n,bool) or int(n)!=n or not 1<=int(n)<=14: raise ValueError('Use 1–14 whole days')
                expected=session.service.list_inventory()['clock_date']
                session.advance_clock(expected,int(n))
                detail,order_state=_public_state(session.service)
                return detail,order_state,'Clock advanced. Sales, due receipts, and supplier messages were processed by the database.'
            except Exception:
                detail,order_state=_public_state(session.service)
                return detail,order_state,'Clock result uncertain or invalid; check the current date before another attempt.'

        demo.load(restore,inputs=[browser_thread],outputs=[browser_thread,current_thread,chat,scenario,details,orders,feedback])
        send.click(submit,inputs=[question,browser_thread,request_mode],outputs=[chat,question,details,orders,feedback])
        question.submit(submit,inputs=[question,browser_thread,request_mode],outputs=[chat,question,details,orders,feedback])
        fresh.click(start_new,outputs=[browser_thread,current_thread,chat,details,orders,feedback])
        reset.click(reset_operator,inputs=[scenario],outputs=[browser_thread,current_thread,chat,scenario,details,orders,feedback])
        advance.click(advance_operator,inputs=[days],outputs=[details,orders,feedback])
    return demo.queue(default_concurrency_limit=1)
