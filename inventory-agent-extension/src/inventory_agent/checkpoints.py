"""Durable checkpoints use the frozen schema; this module NEVER runs DDL or setup()."""
from __future__ import annotations

import os
from contextlib import contextmanager
from importlib.metadata import version
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from .client import PROJECT_ID, InventoryError


def conversation_config(run_id: str, conversation_id: str) -> dict:
    return {"configurable": {"thread_id": f"inventory:{UUID(run_id)}:{UUID(conversation_id)}",
                             "checkpoint_ns": ""}}


@contextmanager
def checkpoint_saver():
    if version("langgraph-checkpoint-postgres") != "3.1.3":
        raise InventoryError("Checkpoint dependency differs from the frozen DDL")
    dsn = os.environ.get("INVENTORY_CHECKPOINT_DSN")
    if not dsn:
        raise InventoryError("Set INVENTORY_CHECKPOINT_DSN in the trusted backend environment")
    try:
        info = conninfo_to_dict(dsn)
    except psycopg.Error:
        raise InventoryError("Invalid checkpoint connection configuration") from None
    host, user = info.get("host", ""), info.get("user", "")
    direct = host == f"db.{PROJECT_ID}.supabase.co"
    pooled = host.endswith(".pooler.supabase.com") and user.endswith(f".{PROJECT_ID}") and info.get("port", "5432") == "5432"
    if not (direct or pooled):
        raise InventoryError("Checkpoint connection must use the selected project and a direct/session connection")
    try:
        conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row, prepare_threshold=0,
            sslmode="require", options="-c search_path=inventory_checkpoints,pg_catalog")
    except psycopg.Error:
        raise InventoryError("Checkpoint connection failed; connection details suppressed") from None
    try:
        # The connection identity must be allowed to SET ROLE service_role.
        conn.execute("SET ROLE service_role")
        versions = [row["v"] for row in conn.execute("SELECT v FROM checkpoint_migrations ORDER BY v")]
        if versions != list(range(10)):
            raise InventoryError("Checkpoint schema differs from pinned upstream versions 0..9")
        # Allow primitive/container state only, with no arbitrary custom-class deserialization.
        yield PostgresSaver(conn, serde=JsonPlusSerializer(allowed_msgpack_modules=[]))
    finally:
        conn.close()
