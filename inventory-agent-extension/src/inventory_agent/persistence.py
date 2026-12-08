"""Stage 3 session-pooler configuration and pre-applied checkpoint validation. No DDL."""
from __future__ import annotations
from dataclasses import dataclass
from importlib.metadata import version
import re
import os
from urllib.parse import urlsplit,unquote
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langchain_core.messages import AIMessage,HumanMessage,SystemMessage,ToolMessage
from .client import PROJECT_ID,PROJECT_URL

class SessionConfigurationError(RuntimeError):
    """Safe configuration error; never includes a key, password or URI."""

@dataclass(frozen=True,repr=False)
class ColabConfiguration:
    openai_api_key: str
    openai_model: str
    supabase_url: str
    supabase_key: str
    supabase_db_uri: str

    @classmethod
    def load(cls,get_secret=None):
        if get_secret is None:
            try:
                from google.colab import userdata
                get_secret=userdata.get
            except Exception: raise SessionConfigurationError('Run this notebook in Colab and configure the five named Colab Secrets') from None
        values=[]
        for name in ('OPENAI_API_KEY','OPENAI_MODEL','SUPABASE_URL','SUPABASE_KEY','SUPABASE_DB_URI'):
            try: value=get_secret(name)
            except Exception: raise SessionConfigurationError(f'Colab Secret {name} is missing or inaccessible') from None
            if not isinstance(value,str) or not value.strip(): raise SessionConfigurationError(f'Colab Secret {name} must be a nonempty string')
            values.append(value)
        cfg=cls(*values)
        if cfg.supabase_url.rstrip('/')!=PROJECT_URL: raise SessionConfigurationError('SUPABASE_URL must identify the explicitly selected inventory-agent project')
        if '://' in cfg.openai_model or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}',cfg.openai_model):
            raise SessionConfigurationError('OPENAI_MODEL must be an available model identifier, not a placeholder or URL')
        validate_session_uri(cfg.supabase_db_uri)
        return cfg

def validate_session_uri(uri: str):
    try:
        if not uri.startswith(('postgresql://','postgres://')): raise ValueError()
        info=conninfo_to_dict(uri)
        host=info.get('host','')
        if not host.endswith('.pooler.supabase.com') or ',' in host: raise ValueError()
        if info.get('port','5432')!='5432' or info.get('dbname')!='postgres': raise ValueError()
        if info.get('user')!=f'postgres.{PROJECT_ID}' or not info.get('password'): raise ValueError()
        if info.get('sslmode','require') not in {'require','verify-ca','verify-full'}: raise ValueError()
    except Exception:
        raise SessionConfigurationError('SUPABASE_DB_URI must be the selected project session-pooler postgres URI on port 5432 with SSL; transaction-pooler/direct/other-project URIs are rejected') from None
    return info

def checkpoint_serializer():
    return JsonPlusSerializer(allowed_msgpack_modules=[AIMessage,HumanMessage,SystemMessage,ToolMessage],pickle_fallback=False)

def checked_postgres_saver(conn):
    if version('langgraph-checkpoint-postgres')!='3.1.3':
        raise SessionConfigurationError('Checkpoint package differs from frozen langgraph-checkpoint-postgres==3.1.3 DDL')
    try:
        applied=[row['v'] for row in conn.execute('SELECT v FROM inventory_checkpoints.checkpoint_migrations ORDER BY v')]
        if applied!=list(range(10)): raise SessionConfigurationError('Pre-applied checkpoint migration must contain exactly versions 0..9; runtime upgrades are disabled')
        path=conn.execute('SHOW search_path').fetchone()['search_path'].replace(' ','')
        if path!='inventory_checkpoints,pg_catalog': raise SessionConfigurationError('Checkpoint search_path must be inventory_checkpoints,pg_catalog')
        conn.execute('SELECT task_path FROM inventory_checkpoints.checkpoint_writes LIMIT 0')
    except SessionConfigurationError: raise
    except Exception: raise SessionConfigurationError('The pre-applied checkpoint schema is unavailable or incompatible; no runtime migration was attempted') from None
    return PostgresSaver(conn,serde=checkpoint_serializer())

def open_checkpoint_connection(configuration: ColabConfiguration):
    validate_session_uri(configuration.supabase_db_uri)
    try:
        conn=psycopg.connect(configuration.supabase_db_uri,autocommit=True,row_factory=dict_row,
            prepare_threshold=0,connect_timeout=10,sslmode=conninfo_to_dict(configuration.supabase_db_uri).get('sslmode','require'),
            options='-c search_path=inventory_checkpoints,pg_catalog -c statement_timeout=15000 -c lock_timeout=5000 -c idle_in_transaction_session_timeout=30000')
        conn.execute('SET ROLE service_role')
        saver=checked_postgres_saver(conn)
        return conn,saver
    except Exception as exc:
        if 'conn' in locals(): conn.close()
        if isinstance(exc,SessionConfigurationError): raise
        raise SessionConfigurationError('Session-pooler/checkpoint validation failed; check the selected project URI, SSL and pre-applied versions. Credentials suppressed.') from None

class SafeTranscript:
    def __init__(self,configuration: ColabConfiguration | None=None,emit=print):
        self._emit=emit
        self._secrets=[]
        if configuration:
            self._secrets=[configuration.openai_api_key,configuration.supabase_key,configuration.supabase_db_uri]
            password=urlsplit(configuration.supabase_db_uri).password
            if password: self._secrets.extend([password,unquote(password)])

    def text(self,value):
        text=str(value)
        for secret in sorted(self._secrets,key=len,reverse=True):
            if secret: text=text.replace(secret,'[REDACTED]')
        self._emit(text)

    def message(self,message):
        self.text(f'[{message.type}] {message.content}')
        for call in getattr(message,'tool_calls',[]):
            self.text(f"[tool call] {call['name']} id={call['id']} args={call['args']}")
        if isinstance(message,ToolMessage): self.text(f'[tool result] {message.name} call_id={message.tool_call_id}')

def disable_external_tracing():
    os.environ['LANGSMITH_TRACING']='false'
    os.environ['LANGCHAIN_TRACING_V2']='false'
