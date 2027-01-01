"""Langfuse switch, version 3: tracing is ON by default (owner decision 2027-01-01). New file beside `tracing` (untouched: committed plans bind it by hash).

`SCW_LANGFUSE=0` (also off, false, no, any case) is the explicit opt-out. Without it tracing is on, and works only when the three Langfuse
variables are set; missing ones are named by `tracing_status` so a run can report them. `tracing_client` keeps the name and meaning of the
older function: None when tracing is off or cannot start. Nothing here reads, prints or stores a key value.
"""
import os

from . import tracing as t1

OFF_VALUES = ('0', 'off', 'false', 'no')


def tracing_status(env=None):
    """Why tracing is on or off, in words a run report can print. Never holds a key, only the names of the missing variables.
    On by default (owner decision 2027-01-01): only SCW_LANGFUSE=0 (or off, false, no) turns it off, and a missing key is reported, never silent."""
    env = os.environ if env is None else env
    if str(env.get(t1.ENABLE_ENV, '')).strip().lower() in OFF_VALUES:
        return {'state': 'off_by_switch', 'missing': []}
    missing = [k for k in t1.REQUIRED_ENV if not env.get(k)]
    return {'state': 'no_keys' if missing else 'on', 'missing': missing}


def tracing_client(env=None, factory=None):
    """A Langfuse client, or None when tracing is off or cannot start. On by default: SCW_LANGFUSE=0 turns it off, missing keys give None
    (see `tracing_status` for the reason; callers report it)."""
    env = os.environ if env is None else env
    if tracing_status(env)['state'] != 'on':
        return None
    if factory is None:
        try:
            from langfuse import Langfuse as factory
        except ImportError as exc:
            raise t1.TracingUnavailable('install the trace extra: pip install -e ".[trace]"') from exc
    return factory(environment=env.get('LANGFUSE_TRACING_ENVIRONMENT', 'development'))
