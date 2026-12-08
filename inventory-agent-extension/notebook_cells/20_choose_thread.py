# Paste a previously saved NONSECRET thread ID to restore after a runtime restart.
# Leave empty only for a new conversation. Do not rerun the reset cell when restoring.
RESTORE_THREAD_ID = ""  # @param {type:"string"}
THREAD_ID = RESTORE_THREAD_ID.strip() or SESSION.new_thread_id()
THREAD_INFO = SESSION.inspect_thread(THREAD_ID, show_history=True)
print("Save this thread ID for a restart:", THREAD_ID)
