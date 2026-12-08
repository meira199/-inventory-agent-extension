# Load ONLY Colab Secrets. Never paste a key or database URI into this notebook.
# Secrets: OPENAI_API_KEY, OPENAI_MODEL, SUPABASE_URL, SUPABASE_KEY, SUPABASE_DB_URI.
# This performs one small live model tool-calling probe before any scenario can run.
SESSION = InventoryGraphSession.from_colab()
print(inline_acceptance_examples())
