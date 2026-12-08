"""Credential-private Supabase SDK adapter. Every write is a named, validated RPC."""
from __future__ import annotations
import os
import re
from dataclasses import dataclass,field
from typing import Any
from uuid import UUID
from postgrest.exceptions import APIError
from supabase import Client,ClientOptions,create_client

PROJECT_ID='ilrufdetscepmtmewxkp'
PROJECT_URL=f'https://{PROJECT_ID}.supabase.co'
RPC_NAMES=frozenset({'inventory_get_state','inventory_get_sales','inventory_get_messages',
    'inventory_create_draft','inventory_send_order','inventory_log_decision','inventory_cancel_order'})
UTILITY_RPCS=frozenset({'inventory_reset_scenario','inventory_receive_due','inventory_cancel_order'})

class InventoryError(RuntimeError):
    """Safe error without credentials or client configuration."""

class InventoryWriteOutcomeUnknown(InventoryError):
    """A transport/response error does not establish whether the server committed a write."""

def _secret(name: str) -> str | None:
    value=os.environ.get(name)
    if value: return value
    try:
        from google.colab import userdata
        return userdata.get(name)
    except Exception: return None

@dataclass(repr=False)
class InventoryClient:
    _sdk: Client=field(repr=False)

    @classmethod
    def from_environment(cls) -> 'InventoryClient':
        url=_secret('SUPABASE_URL')
        if not url or url.rstrip('/')!=PROJECT_URL:
            raise InventoryError('SUPABASE_URL must identify the explicitly selected inventory-agent project')
        return cls.from_configuration(url,_secret('SUPABASE_KEY'))

    @classmethod
    def from_configuration(cls,url,key) -> 'InventoryClient':
        """Trusted application configuration, never a model tool argument."""
        if not url or url.rstrip('/')!=PROJECT_URL:
            raise InventoryError('SUPABASE_URL must identify the explicitly selected inventory-agent project')
        if not key: raise InventoryError('Set SUPABASE_KEY in the process environment or Colab Secrets')
        try:
            sdk=create_client(url.rstrip('/'),key,options=ClientOptions(schema='public',
                auto_refresh_token=False,persist_session=False,postgrest_client_timeout=30))
        except Exception:
            raise InventoryError('Supabase client configuration failed; credentials suppressed') from None
        return cls(sdk)

    def _execute(self,name: str,arguments: dict[str,Any]) -> Any:
        writes={'inventory_create_draft','inventory_send_order','inventory_log_decision',
                'inventory_reset_scenario','inventory_receive_due','inventory_cancel_order'}
        try: return self._sdk.rpc(name,arguments).execute().data
        except APIError as exc:
            code=str(getattr(exc,'code','unknown'))
            if not re.fullmatch(r'(?:[A-Z0-9]{5}|PGRST\d{3})',code): code='unknown'
            if name in writes and code not in {'22023','23502','23503','23505','23514','42501','PGRST202','PGRST301'}:
                raise InventoryWriteOutcomeUnknown('Write outcome unknown. Read current orders/state before retrying; keep the same idempotency key and payload.') from None
            known={
                'stale or unknown run_id':'stale or unknown run_id',
                'idempotency key reused with changed payload':'idempotency key reused with changed payload',
                'cumulative SKU cap exceeded':'cumulative SKU cap exceeded',
                'shared budget exceeded':'shared budget exceeded',
                'invalid pack size or MOQ':'invalid pack size or MOQ',
                'supplier minimum merchandise not met':'supplier minimum merchandise not met',
                'order would arrive after scenario deadline':'order would arrive after scenario deadline',
                'SKU is not active':'SKU is not active in this scenario',
                'supplier does not offer SKU':'supplier does not offer SKU',
                'unknown order in this run':'unknown order in this run',
                'received order cannot be cancelled':'received order cannot be cancelled',
                'cancelled order cannot be sent':'cancelled order cannot be sent',
            }
            message=str(getattr(exc,'message',''))
            reason=next((safe for prefix,safe in known.items() if message.startswith(prefix)),'review inputs and current run')
            raise InventoryError(f'Inventory RPC rejected ({code}): {reason}') from None
        except Exception:
            if name in writes:
                raise InventoryWriteOutcomeUnknown('Write outcome unknown. The request may have committed; read current orders/state and reuse the same key and payload.') from None
            raise InventoryError('Inventory RPC transport failed; credentials suppressed') from None

    def _rpc(self,name: str,arguments: dict[str,Any]) -> Any:
        if name not in RPC_NAMES: raise InventoryError('RPC is outside the model-operation allowlist')
        return self._execute(name,arguments)

    def _notebook_rpc(self,name: str,arguments: dict[str,Any]) -> Any:
        if name not in UTILITY_RPCS: raise InventoryError('RPC is outside the notebook-utility allowlist')
        return self._execute(name,arguments)

    def get_state(self) -> dict:
        return self._rpc('inventory_get_state',{})

    def get_sales(self,run_id: str,sku: str,days: int=180) -> list[dict]:
        return self._rpc('inventory_get_sales',{'p_run_id':str(UUID(run_id)),'p_sku':sku,'p_days':days})

    def get_messages(self,run_id: str) -> list[dict]:
        return self._rpc('inventory_get_messages',{'p_run_id':str(UUID(run_id))})

    def create_draft(self,run_id: str,supplier: str,lines: list[dict],idempotency_key: str,rationale: str='') -> dict:
        return self._rpc('inventory_create_draft',{'p_run_id':str(UUID(run_id)),'p_supplier':supplier,
            'p_lines':lines,'p_idempotency_key':idempotency_key,'p_rationale':rationale})

    def send_order(self,run_id: str,order_id: str) -> dict:
        return self._rpc('inventory_send_order',{'p_run_id':str(UUID(run_id)),'p_order_id':str(UUID(order_id))})

    def cancel_order(self,run_id: str,order_id: str,reason: str) -> dict:
        return self._rpc('inventory_cancel_order',{'p_run_id':str(UUID(run_id)),
            'p_order_id':str(UUID(order_id)),'p_reason':reason})

    def log_decision(self,run_id: str,note: str,order_id: str | None=None) -> dict:
        return self._rpc('inventory_log_decision',{'p_run_id':str(UUID(run_id)),'p_note':note,
            'p_order_id':str(UUID(order_id)) if order_id else None})

    def reset_scenario(self,scenario: str) -> str:
        return self._notebook_rpc('inventory_reset_scenario',{'p_scenario':scenario})

    def receive_due(self,run_id: str) -> dict:
        return self._notebook_rpc('inventory_receive_due',{'p_run_id':str(UUID(run_id))})
