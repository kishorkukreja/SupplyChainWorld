"""Fixed-code hooks, permissions and trace fields of the harness (issue #76). Pure: no model, no clock, no network, no world import.

* Permissions: each world tool belongs to one authority (`read`, `commit`, `advance`, the same three the v0.7 runner grants). A
  permission mode names the granted authorities. A tool whose authority is not granted gets a typed refusal and changes nothing.
  A tool this module does not know has no authority and is never granted (fail closed).
* After-action and end-of-day hooks: each is a pure function of the journal (the calls that reached the world) and the world's
  answers, so a server that is restarted and replays its journal writes the same lines again.
* Error hook: a fixed rule, no model. A read that raises is tried once more; an action that raises stops the server for further
  calls (a half-applied action must not be followed by more actions). Only the exception type is recorded, never its text.

None of these write to the world or change a reply that the model would see when nothing goes wrong. The hooks write files only.
"""
import hashlib
import json
import os

AUTHORITY = {'read_state': 'read', 'read_recovery_offers': 'read', 'read_scorecard': 'read',
             'commit_recovery': 'commit', 'release_production': 'commit', 'advance_day': 'advance'}
MODES = {'all': ('read', 'commit', 'advance'), 'read_commit': ('read', 'commit'), 'read_only': ('read',)}
EVENTS_FILE = 'hook_events.jsonl'
REFUSALS_FILE = 'permission_refusals.jsonl'
ERRORS_FILE = 'hook_errors.jsonl'          # append-only: an error is evidence and is not a function of the journal, so no restart rewrites it
MAX_REFUSAL_LINES = 1000
ERROR_REPLY_RETRY = 'the call could not be completed; no change was made'
ERROR_REPLY_HALT = 'the world server stopped after an internal error; restart it to continue from the journal'
MAX_TEXT = 200


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, default=str)


def sha256_text(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()


def authority_of(tool):
    """The authority a tool needs, or None for a tool this harness does not know. The calculators only read the visible view."""
    if not isinstance(tool, str):
        return None
    if tool in AUTHORITY:
        return AUTHORITY[tool]
    from . import harness_domain, harness_whatif
    return 'read' if tool in harness_domain.DOMAIN_TOOL_NAMES or tool in harness_whatif.TOOL_NAMES else None


def granted_authorities(mode):
    if mode not in MODES:
        raise ValueError('unknown permissions mode %r' % (mode,))
    return MODES[mode]


def is_granted(tool, mode):
    a = authority_of(tool)
    return a is not None and a in MODES[mode]


def excluded_tools(mode, tool_names):
    """The tools Pi must not declare for this mode (passed to Pi's own `--exclude-tools`)."""
    return [t for t in tool_names if not is_granted(t, mode)]


def refusal(tool, mode):
    a = authority_of(tool)
    return json.dumps({'accepted': False, 'refused_by': 'permissions', 'tool': str(tool)[:MAX_TEXT],
                       'reason': '%s needs %s authority, which is not granted' % (str(tool)[:MAX_TEXT], a or 'an unknown'),
                       'note': 'this call was not sent to the world and changed nothing'}, sort_keys=True)


def _day(view):
    try:
        d = view['state']['day']
        return d if isinstance(d, int) and not isinstance(d, bool) else None
    except (KeyError, TypeError):
        return None


def after_event(seq, tool, arguments, reply_text, day_before, view_after):
    """The after-action record of one call that reached the world. Deterministic: only the call, the reply and the view."""
    try:
        reply = json.loads(reply_text)
    except (ValueError, TypeError):
        reply = {}
    reply = reply if isinstance(reply, dict) else {}
    aid = arguments.get('action_id') if isinstance(arguments, dict) else None
    return {'hook': 'after', 'seq': seq, 'tool': str(tool)[:MAX_TEXT],
            'action_id': aid[:64] if isinstance(aid, str) else None,
            'args_sha256': sha256_text(canonical(arguments)), 'accepted': reply.get('accepted') is True,
            'reason': str(reply.get('reason') or '')[:MAX_TEXT], 'day_before': day_before, 'day_after': _day(view_after),
            'view_sha256': sha256_text(canonical(view_after))}


def day_end_event(seq, day_closed, calls, view_after):
    """The end-of-day summary. `calls` are the after-action records since the last day end. There is no plan before stage 4, so
    drift from a plan is reported as not measurable, never invented."""
    by_tool = {}
    for c in calls:
        by_tool[c['tool']] = by_tool.get(c['tool'], 0) + 1
    ev = {'hook': 'day_end', 'seq': seq, 'day_closed': day_closed, 'calls': len(calls),
          'accepted': sum(1 for c in calls if c['accepted']), 'refused': sum(1 for c in calls if not c['accepted']),
          'by_tool': by_tool, 'drift': 'not measurable: no plan is set', 'view_sha256': sha256_text(canonical(view_after))}
    try:
        from . import harness_domain
        ds = harness_domain.domain_state(view_after)
        ev['budget'] = ds.get('budget')
    except Exception:                  # noqa: BLE001 - a summary must never stop the world
        ev['budget'] = None
    return ev


def error_event(seq, tool, exc, action):
    return {'hook': 'error', 'seq': seq, 'tool': str(tool)[:MAX_TEXT], 'error_type': type(exc).__name__[:MAX_TEXT], 'action': action}


class HookFile:
    """`hook_events.jsonl`: rebuilt from the journal at start-up, then appended to. So the file is always a function of the journal."""

    def __init__(self, directory):
        self.path = None if directory is None else os.path.join(str(directory), EVENTS_FILE)

    def rewrite(self, events):
        if self.path is None:
            return
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            for e in events:
                f.write(json.dumps(e, sort_keys=True) + '\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def append(self, event):
        """Best effort and never raises: the file is rebuilt from the journal at the next start, so a lost line comes back."""
        if self.path is None:
            return True
        try:
            with open(self.path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(event, sort_keys=True) + '\n')
                f.flush()
                os.fsync(f.fileno())
            return True
        except OSError:
            return False


def append_line(directory, name, rec):
    """Best effort: a failure to write a hook file must never reach the call. Returns False when the write failed."""
    if directory is None:
        return True
    try:
        with open(os.path.join(str(directory), name), 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, sort_keys=True) + '\n')
            f.flush()
            os.fsync(f.fileno())
        return True
    except OSError:
        return False


def append_refusal(directory, tool, mode, n):
    """One line per refused call, capped so a hostile client cannot fill the disk; the count in memory is not capped."""
    if n <= MAX_REFUSAL_LINES:
        append_line(directory, REFUSALS_FILE, {'tool': str(tool)[:MAX_TEXT], 'mode': mode, 'authority': authority_of(tool)})
