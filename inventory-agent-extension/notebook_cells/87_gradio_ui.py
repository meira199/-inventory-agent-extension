# Human-only browser UI; all controls use the SAME SESSION/graph/tools/database.
# The browser stores only a thread ID, never secrets. No public share link is created.
LAUNCH_GRADIO = False  # @param {type:"boolean"}
if LAUNCH_GRADIO:
    DEMO = build_inventory_ui(SESSION)
    DEMO.launch(share=False,inline=True,prevent_thread_lock=True)
else:
    print('Gradio UI is ready. Set LAUNCH_GRADIO=True and rerun this cell to open it.')
