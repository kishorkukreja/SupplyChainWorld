"""Harness fields for the run record and the trace plan (issue #76). Beside `tracing` (untouched, version 1).

The run files stay the record of truth. This module reads three files a run already wrote (the hook events, the blocked attempts,
the permission refusals) plus the configuration, and builds one small plain-data block: the switch settings and the configuration hash,
how many decisions each hook made, and the hashes (never the text) of the context packages and model requests the context log holds.
The full context package per call is in that log already (`harness_context.PackageLog`); it is not copied anywhere else.

`add_to_plan` puts the block on a trace plan from `tracing.build_trace_plan` as root metadata and tags. The Langfuse export of version 1
sends only a fixed list of metadata keys, so the block stays on this machine until someone extends the export; the tags (switch
settings and a short hash) are the only part version 1 sends. A plan that holds a caller-supplied private string is refused.
Nothing here reads a key, and tracing stays off unless SCW_LANGFUSE=1.
"""
import json
from pathlib import Path

from . import harness_config as hc
from . import harness_hooks as hh
from . import harness_precheck as hp

BLOCK_SCHEMA = 'harness-trace-1'


class HarnessTraceLeak(ValueError):
    """A trace plan contained a string the caller said must never leave the machine."""


def _lines(path):
    p = Path(path)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue                          # a torn last line after a kill is skipped, as the other logs do
        if isinstance(rec, dict):
            out.append(rec)
    return out


def harness_block(config, run_dir, context_log=None):
    run_dir = Path(run_dir)
    events = _lines(run_dir / hh.EVENTS_FILE)
    by_hook = {}
    for e in events:
        by_hook[str(e.get('hook'))] = by_hook.get(str(e.get('hook')), 0) + 1
    packages = [{'what': r.get('what'), 'sha256': r.get('sha256'), 'problems': len(r.get('problems') or [])}
                for r in _lines(context_log)] if context_log else []
    return {'schema': BLOCK_SCHEMA, 'config_sha256': hc.config_hash(config), 'arm': config['arm'], 'switches': dict(config['switches']),
            'hook_decisions': by_hook, 'blocked_attempts': hp.BlockedLog(run_dir).summary()['blocked'],
            'permission_refusals': len(_lines(run_dir / hh.REFUSALS_FILE)), 'context_log': packages}


def tags_for(block):
    defaults = hc.switch_defaults()
    tags = ['harness:' + block['config_sha256'][:12]]
    tags += ['sw:%s=%s' % (k, v) for k, v in sorted(block['switches'].items()) if defaults.get(k) != v]
    return [t[:200] for t in tags]


def add_to_plan(plan, block, private_strings=()):
    """A copy of `plan` with the harness block on the root and the harness tags added. Refuses a private string."""
    out = json.loads(json.dumps(plan))
    out['root']['metadata']['harness'] = block
    out['tags'] = list(out['tags']) + tags_for(block)
    text = json.dumps(out)       # the block holds only digests, counts and switch names; the plan was sanitised by tracing.build_trace_plan
    for n, s in enumerate(private_strings):
        if s and s in text:
            raise HarnessTraceLeak('private string #%d would be sent' % n)
    return out
