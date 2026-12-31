"""Langfuse export for Pi harness episodes (issue #60 follow-up). OFF by default. New file beside `tracing` and `tracing_v2` (both untouched).

One finished episode becomes one Langfuse trace, in the same shape as the older eval19 traces and under the same rules (PR #50):
a root `agent` observation, one `generation` per model call (model name, the messages the model was shown, the reply or tool call, token
counts), one `tool` observation per tool call, and the checker's facts as separate scores. The plan is built from two things a run
already keeps: Pi's own session log of the episode (what the model was shown and said) and the committed run row (the checker's verdict,
the measures, the cost). It is built AFTER the episode, so it cannot change a run, a verdict or a replay.

Rules, all tested:
* Off unless SCW_LANGFUSE=1 and the three Langfuse variables are set (`tracing.tracing_client`). This module never reads, prints or stores a key.
* Never for the NVIDIA route: its trial terms bar distributing the models' output, so nothing from it leaves the machine.
* Only what the model was shown or said. The hidden scenario file is never read. The finished plan is scanned for hidden-key names, private
  markers, the other fixtures' names and any caller-supplied private string, and refused (not redacted) on a hit.
* The same episode exported twice is one trace (a trace id derived from the run label and the step), and a failure here never raises.
* Business numbers in scores are PROVISIONAL, needs practitioner value. Nothing here claims model ability.
"""
import hashlib
import json
from pathlib import Path

from . import harness_context as hctx
from . import tracing as t1

PLAN_SCHEMA = 'scw-harness-trace-plan-1'
ROOT_NAME = 'run-s01-episode-pi'
WINDOW_EXCHANGES = 8                     # the same window the older traces show
MAX_LOG_BYTES = 8 * 1024 * 1024


class NotExported(ValueError):
    """An episode that must never be sent (the NVIDIA route), or a log that cannot be read."""


def _is_nvidia(provider, model):
    return str(provider or '').lower() == 'nvidia' or str(model or '').lower().startswith('nvidia/')


def read_session(path):
    """The message records of one Pi session log, in order. A torn or non-JSON line is skipped, as the other logs are read."""
    p = Path(path)
    if p.is_dir():
        logs = sorted(p.glob('*.jsonl'))
        if len(logs) != 1:
            raise NotExported('expected one session log in %s, found %d' % (p.name, len(logs)))
        p = logs[0]
    if not p.is_file() or p.stat().st_size > MAX_LOG_BYTES:
        raise NotExported('session log missing or too large')
    out, header = [], {}
    for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if rec.get('type') == 'session':
            header = rec
        elif rec.get('type') == 'message' and isinstance(rec.get('message'), dict):
            out.append(rec['message'])
    return header, out


def _text(content):
    if isinstance(content, str):
        return content
    parts = []
    for c in content if isinstance(content, list) else []:
        if isinstance(c, dict) and c.get('type') == 'text' and isinstance(c.get('text'), str):
            parts.append(c['text'])
    return '\n'.join(parts)


def _openai(msg):
    """One Pi message as an OpenAI-format message (a tool call shows as a card only inside an assistant message's tool_calls)."""
    role = msg.get('role')
    if role == 'system':
        sections = msg.get('sections')
        body = '\n\n'.join(str(v) for v in sections.values()) if isinstance(sections, dict) and sections else _text(msg.get('content'))
        return {'role': 'system', 'content': body}
    if role == 'user':
        return {'role': 'user', 'content': _text(msg.get('content'))}
    if role == 'assistant':
        calls = [c for c in (msg.get('content') or []) if isinstance(c, dict) and c.get('type') == 'toolCall']
        out = {'role': 'assistant', 'content': _text(msg.get('content')) or None}
        if calls:
            out['tool_calls'] = [{'id': str(c.get('id')), 'type': 'function',
                                  'function': {'name': str(c.get('name')), 'arguments': json.dumps(c.get('arguments'), sort_keys=True, default=str)}}
                                 for c in calls]
        return out
    if role == 'toolResult':
        return {'role': 'tool', 'tool_call_id': str(msg.get('toolCallId')), 'content': _text(msg.get('content'))}
    return {'role': str(role), 'content': _text(msg.get('content'))}


def _outcome(text):
    """The accepted flag and reason out of a world tool result, when the text is the world's JSON; otherwise nothing."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return None, None, None
    if not isinstance(data, dict):
        return None, None, None
    obs = data.get('observation') if isinstance(data.get('observation'), dict) else {}
    last = obs.get('last_outcome') if isinstance(obs.get('last_outcome'), dict) else {}
    accepted = data.get('accepted')
    return accepted if isinstance(accepted, bool) else None, data.get('reason') or last.get('reason'), last.get('category')


def trace_id_for(run_label, step_key):
    body = json.dumps([str(run_label), list(step_key)], sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:32]


def _scores(row):
    r = row.get('row') or {}
    out = []

    def add(name, value, kind, comment=''):
        if isinstance(value, bool):
            out.append({'name': name, 'value': 1.0 if value else 0.0, 'data_type': 'BOOLEAN', 'comment': comment})
        elif isinstance(value, (int, float)):
            out.append({'name': name, 'value': float(value), 'data_type': 'NUMERIC', 'comment': comment})

    add('verifier_feasible', r.get('feasible'), 'bool', 'independent checker')
    add('replay_reproduced', r.get('replay'), 'bool')
    add('episode_completed', r.get('completed'), 'bool')
    add('invalid_actions', r.get('invalid_actions'), 'num')
    add('observation_leaks', r.get('leaks'), 'num')
    for k, v in sorted((r.get('metrics') or {}).items()):
        add('metric_' + k, v, 'num', 'PROVISIONAL, needs practitioner value')
    add('inr_spent', row.get('inr'), 'num', 'Sarvam INR for this episode')
    return out


def build_plan(session, row, *, run_label='', config_sha256=None, environment='development', private_strings=()):
    """A plain-data plan for one episode. Raises NotExported for the NVIDIA route, TraceLeakError if anything private would be sent."""
    provider, model = row.get('provider'), row.get('model')
    if _is_nvidia(provider, model):
        raise NotExported('the NVIDIA route is never sent')
    header, messages = session if isinstance(session, tuple) else read_session(session)
    msgs = [_openai(m) for m in messages]
    fixture_id = row.get('fixture_id')
    step_key = (row.get('model'), fixture_id, row.get('repeat'), row.get('kind'), row.get('arm'))
    trace_id = trace_id_for(run_label, step_key)
    rlog = row.get('request_log') if isinstance(row.get('request_log'), list) else []
    asst = [i for i, m in enumerate(msgs) if m['role'] == 'assistant']
    by_log = len(rlog) == len(asst)
    first_user = next((m for m in msgs if m['role'] == 'user'), None)
    system = msgs[0] if msgs and msgs[0]['role'] == 'system' else None
    children, pending_calls = [], {}
    for n, i in enumerate(asst):
        raw = messages[i]
        usage = raw.get('usage') if isinstance(raw.get('usage'), dict) else {}
        log = rlog[n] if by_log and isinstance(rlog[n], dict) else {}
        history = [m for m in msgs[:i] if m['role'] in ('assistant', 'tool')][-2 * WINDOW_EXCHANGES:]
        shown = ([system] if system else []) + ([first_user] if first_user and first_user is not system else []) + history
        tokens_in = log.get('prompt_tokens', usage.get('input'))
        tokens_out = log.get('completion_tokens', usage.get('output'))
        children.append({
            'type': 'generation', 'name': 'choose-action', 'model': str(model), 'input': shown, 'output': msgs[i],
            'usage_details': {k: v for k, v in (('input', tokens_in), ('output', tokens_out)) if isinstance(v, int)} or None,
            'level': None if log.get('status') in (None, 200) else 'ERROR',
            'metadata': {'step': n, 'finish_reason': log.get('finish_reason') or raw.get('rawStopReason'),
                         'latency_ms': log.get('latency_ms', raw.get('durationMs')), 'http_status': log.get('status'),
                         'cut': log.get('cut'), 'retry_statuses': log.get('retry_statuses')}})
        for call in msgs[i].get('tool_calls') or []:
            pending_calls[call['id']] = (call['function']['name'], call['function']['arguments'])
        j = i + 1
        while j < len(msgs) and msgs[j]['role'] == 'tool':
            name, args = pending_calls.get(msgs[j]['tool_call_id'], ('unknown', None))
            accepted, reason, category = _outcome(msgs[j]['content'])
            children.append({
                'type': 'tool', 'name': 'apply-tool-call', 'input': args, 'output': msgs[j]['content'],
                'level': None if accepted in (None, True) else 'WARNING', 'status_message': None if accepted in (None, True) else str(reason),
                'metadata': {'step': n, 'tool': name, 'accepted': accepted, 'category': category}})
            j += 1
    r = row.get('row') or {}
    arm = str(row.get('arm') or 'bare')
    manager = row.get('manager') if isinstance(row.get('manager'), dict) else None
    tags = ['s01', 'harness-pilot', 'arm:' + arm, 'status:' + ('complete' if r.get('completed') else 'incomplete')]
    if config_sha256:
        tags.append('harness:' + str(config_sha256)[:12])
    plan = {
        'schema': PLAN_SCHEMA, 'trace_id': trace_id, 'session_id': t1._ascii(run_label or trace_id), 'environment': environment, 'tags': tags,
        'root': {'type': 'agent', 'name': ROOT_NAME + '-' + t1._ascii(model, 80),
                 'input': {'fixture_id': fixture_id, 'arm': arm, 'repeat': row.get('repeat'), 'kind': row.get('kind')},
                 'output': {'completed': r.get('completed'), 'feasible': r.get('feasible'), 'replay': r.get('replay'),
                            'invalid_actions': r.get('invalid_actions'), 'metrics': r.get('metrics'), 'manager': manager,
                            'requests': row.get('requests'), 'inr': row.get('inr')},
                 'metadata': {'fixture_id': fixture_id, 'model': model, 'harness_version': 'pi-harness', 'run_label': str(run_label),
                              'note': 'sent after the run; latency is in each generation metadata'}},
        'children': children, 'scores': _scores(row)}
    plan = t1.sanitize(plan)
    seen = json.dumps([plan['children'], plan['root']['output']], default=str)   # what the model saw and did; the root input names the fixture on purpose
    problems = hctx.scan_package(seen, fixture_id, private_strings)
    if problems:
        raise t1.TraceLeakError('trace refused: %s' % '; '.join(problems[:3]))
    return plan


def export_episode(session, row, client, *, run_label='', config_sha256=None, private_strings=(), propagate=None):
    """Export one episode if tracing is on. Never raises: a Langfuse problem must not cost a finished run."""
    if client is None:
        return {'exported': False, 'reason': 'tracing off'}
    try:
        plan = build_plan(session, row, run_label=run_label, config_sha256=config_sha256, private_strings=private_strings)
        return {'exported': True, 'trace_id': t1.export_plan(plan, client, propagate=propagate)}
    except NotExported as exc:
        return {'exported': False, 'reason': 'not sent', 'detail': str(exc)[:120]}
    except Exception as exc:  # noqa: BLE001 - only the class name is kept, a message could carry request data
        return {'exported': False, 'reason': 'error', 'error_class': type(exc).__name__}
