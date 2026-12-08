"""Fourteen typed LangChain StructuredTools, with no LLM and no notebook/admin tools."""
from __future__ import annotations
from uuid import UUID
from langchain_core.tools import StructuredTool
from pydantic import BaseModel,ConfigDict,Field,StrictInt,StrictStr
from .client import InventoryError
from .service import InventoryService

class Args(BaseModel):
    model_config=ConfigDict(extra='forbid')

class SKUArgs(Args):
    sku: StrictStr=Field(min_length=1,max_length=64,description='An active SKU from list_inventory')

class SalesArgs(SKUArgs):
    days: StrictInt=Field(default=90,ge=1,le=180,description='Previous calendar days relative to the simulated clock')

class DemandArgs(SKUArgs):
    excluded_sale_ids: list[StrictStr]=Field(default_factory=list,max_length=90,
        description='Only annotated sales IDs for this SKU in the previous 90 calendar days; excluding a row removes ordinary sales too')

class LeadOverride(Args):
    sku: StrictStr=Field(min_length=1,max_length=64)
    supplier_code: StrictStr=Field(min_length=1,max_length=32)
    lead_days: StrictInt=Field(ge=0,le=365,description='Analytical availability days supported by recognized fixture evidence')
    evidence_message_id: StrictStr=Field(min_length=1,max_length=128,description='Current-scenario message_code supporting this exact availability fact')

class OptionsArgs(SKUArgs):
    lead_overrides: list[LeadOverride]=Field(default_factory=list,max_length=18,
        description='Optional evidence-backed analysis only; never updates supplier master data')

class EOQArgs(DemandArgs):
    supplier_code: StrictStr=Field(min_length=1,max_length=32)
    holding_rate: StrictStr=Field(default='0.20',pattern=r'^\d+(\.\d+)?$',max_length=32,
        description='Positive annual holding-rate fraction as a decimal string, e.g. 0.20')

class ReorderArgs(DemandArgs):
    supplier_code: StrictStr=Field(min_length=1,max_length=32)
    lead_overrides: list[LeadOverride]=Field(default_factory=list,max_length=18)

class OrderLine(Args):
    sku: StrictStr=Field(min_length=1,max_length=64)
    quantity: StrictInt=Field(gt=0,le=2147483647,description='Integer units, subject to trusted pack, MOQ and cumulative cap')

class CostArgs(Args):
    supplier_code: StrictStr=Field(min_length=1,max_length=32)
    lines: list[OrderLine]=Field(min_length=1,max_length=12,description='Unique SKU lines; never provide unit prices or totals')

class CreateArgs(CostArgs):
    idempotency_key: StrictStr=Field(min_length=1,max_length=128,description='Reuse for retries of the identical draft; a changed payload needs a new key')
    rationale: StrictStr=Field(default='',max_length=4000,description='Auditable explanation of quantity and supplier choice')

class SendArgs(Args):
    order_id: UUID=Field(description='Current-run draft UUID returned by create_purchase_order')

class CancelArgs(Args):
    order_id: UUID=Field(description='Current-run draft or sent order UUID; received orders cannot be cancelled')
    reason: StrictStr=Field(min_length=1,max_length=1000,
        description='Human-readable audit reason supported by the current supplier evidence')

class LogArgs(Args):
    note: StrictStr=Field(min_length=1,max_length=4000,description='English audit note; no credentials')
    order_id: UUID | None=Field(default=None,description='Optional current-run order UUID to associate with the analysis')

class SKUExclusion(Args):
    sku: StrictStr=Field(min_length=1,max_length=64)
    sale_ids: list[StrictStr]=Field(default_factory=list,max_length=90)

class PlanArgs(Args):
    excluded_sales: list[SKUExclusion]=Field(default_factory=list,max_length=12)
    lead_overrides: list[LeadOverride]=Field(default_factory=list,max_length=18)
    holding_rate: StrictStr=Field(default='0.20',pattern=r'^\d+(\.\d+)?$',max_length=32)

TOOL_SCHEMAS={
    'list_inventory':Args,'get_sales_history':SalesArgs,'get_supplier_options':OptionsArgs,
    'get_supplier_messages':Args,'estimate_demand':DemandArgs,'calculate_eoq':EOQArgs,
    'reorder_point':ReorderArgs,'predict_stockout':DemandArgs,'order_total_cost':CostArgs,
    'plan_orders':PlanArgs,'create_purchase_order':CreateArgs,'send_purchase_order':SendArgs,
    'log_decision':LogArgs,'cancel_purchase_order':CancelArgs,
}

def _plain(value):
    if isinstance(value,BaseModel): return value.model_dump(mode='json')
    if isinstance(value,UUID): return str(value)
    if isinstance(value,list): return [_plain(v) for v in value]
    if isinstance(value,dict): return {k:_plain(v) for k,v in value.items()}
    return value

def model_tools(service: InventoryService) -> list[StructuredTool]:
    def bind(method):
        def invoke(**kwargs): return method(**_plain(kwargs))
        return invoke
    return [StructuredTool.from_function(func=bind(getattr(service,name)),name=name,
        description=getattr(service,name).__doc__,args_schema=schema,infer_schema=False)
        for name,schema in TOOL_SCHEMAS.items()]

def dispatch(service: InventoryService,tool_name: str,arguments: dict):
    tool=next((tool for tool in model_tools(service) if tool.name==tool_name),None)
    if tool is None: raise InventoryError('Unknown inventory tool')
    return tool.invoke(arguments)
