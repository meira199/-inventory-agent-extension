"""Notebook-only operations. These functions are intentionally absent from model_tools()."""
from uuid import UUID
from .service import InventoryService

SCENARIOS=frozenset({'disruption','anomaly','consolidation','budget','injection'})

def reset_scenario(service: InventoryService,scenario: str) -> dict:
    """Explicitly restore demo fixtures and rebind this notebook service to the new run."""
    if scenario not in SCENARIOS: raise ValueError('Invalid scenario')
    run_id=service._client.reset_scenario(scenario)
    service._run_id=str(UUID(str(run_id)))
    return service.list_inventory()

def receive_due(service: InventoryService) -> dict:
    """Receive due sent orders at the current clock; never advance the clock implicitly."""
    state=service._snapshot()
    return service._client.receive_due(state['state']['run_id'])
