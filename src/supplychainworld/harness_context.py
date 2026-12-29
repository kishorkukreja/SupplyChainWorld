"""The context package builder and the harness-owned state record (harness stage 2, issue #58).

One place builds every prompt the harness sends, so one place can be tested for leaks. Switches (harness_config.SWITCHES):
* `state_record` = off | on. The record is built from the observations the agent was shown, with this module's own code (it
  does not import the world or the runner, so a test can compare it with the world's complete view and mean it).
* `context_package` = v0.7_prompt | v0.8_package. `v0.7_prompt` builds exactly the text the v0.7 loop sent as its first
  message (and, after older exchanges are dropped, as its base message). `v0.8_package` builds the same agent-visible view as
  one labelled package. No other section exists yet (plan, skills and notes come in later stages and must add themselves to
  SECTIONS, with their own no-leak test).

Every package is scanned before it is returned; a package that holds a hidden key name, a private marker or the fixture's
name is refused (ContextLeak) and never returned. Every package and every model request can be logged (`PackageLog`).

All numbers are PROVISIONAL, needs practitioner value.
"""
import copy
import hashlib
import json
import os
import threading

PACKAGE_SCHEMA = 'harness-context-1'
VIEW_KEYS = ('clock', 'state', 'rules', 'lateness_cost', 'tools', 'last_outcome')
CHANGING_SECTIONS = ('state', 'rules', 'tools')
SECTIONS = ('state',)                      # what a v0.8 package may carry today; later stages add their own, with tests
NODE_KEYS = {'replace', 'changed', 'added', 'removed', 'items', 'append'}
MAX_DEPTH = 40                             # a change nested deeper than this is refused, not followed

# Same lists the v0.7 guard uses (eval19.PRIVATE_MARKERS and eval19_v5.HIDDEN_KEYS), kept here so the harness imports no loop code.
# A supplementary test checks they are equal to the originals.
PRIVATE_MARKERS = ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'opening_components',
                   'hand_ledger', 'oracle', 'known_wrong', 'optimal_cost', 'valid_alternatives', 'expected_outcome',
                   'expected_submission', 'comparison_by_policy', 'baseline_score')
HIDDEN_KEYS = ('delay_outcome', 'delayed_arrival_day', 'signal_day', 'notice_day', 'opening_components', 'hand_ledger',
               'oracle', 'known_wrong', 'optimal_cost', 'valid_alternatives', 'expected_outcome', 'baseline_score')


class StateRecordError(ValueError):
    """An observation that does not fit the record. The record is left exactly as it was."""


class ContextLeak(ValueError):
    """A package that holds something the agent must not see. It is never returned."""


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _apply(old, node, depth=0):
    """Apply one change to a value. Anything that does not fit raises StateRecordError (a damaged change is never guessed at)."""
    if depth > MAX_DEPTH:
        raise StateRecordError('change nested too deep')
    if not isinstance(node, dict):
        return copy.deepcopy(node)
    if not node or set(node) - NODE_KEYS:
        raise StateRecordError('unknown or empty change')
    if 'replace' in node:
        if len(node) != 1:
            raise StateRecordError('replace stands alone')
        return copy.deepcopy(node['replace'])
    if isinstance(old, dict) and not ({'items', 'append'} & set(node)):
        out = copy.deepcopy(old)
        changed, added, removed = node.get('changed') or {}, node.get('added') or {}, node.get('removed') or []
        if not isinstance(changed, dict) or not isinstance(added, dict) or not isinstance(removed, list):
            raise StateRecordError('changed and added are objects, removed is a list')
        for k, sub in changed.items():
            if k not in out:
                raise StateRecordError('change to a missing key %r' % (k,))
            out[k] = _apply(out[k], sub, depth + 1)
        for k, v in added.items():
            if k in out:
                raise StateRecordError('added key %r already exists' % (k,))
            out[k] = copy.deepcopy(v)
        for k in removed:
            if not isinstance(k, str) or k not in out:
                raise StateRecordError('removed key %r is missing' % (k,))
            del out[k]
        return out
    if isinstance(old, list) and not ({'changed', 'added', 'removed'} & set(node)):
        out = copy.deepcopy(old)
        items = node.get('items') or {}
        if not isinstance(items, dict):
            raise StateRecordError('items is an object')
        for pos, sub in items.items():
            if not (isinstance(pos, str) and pos.isdigit() and int(pos) < len(out)):
                raise StateRecordError('change to a missing position %r' % (pos,))
            out[int(pos)] = _apply(out[int(pos)], sub, depth + 1)
        extra = node.get('append') or []
        if not isinstance(extra, list):
            raise StateRecordError('append needs a list')
        return out + copy.deepcopy(extra)
    raise StateRecordError('change does not fit the value')


class StateRecord:
    """The complete view as the agent holds it, rebuilt from the observations alone (first full, then changes only).

    `update` is atomic: an observation that is out of order, repeated, malformed or does not fit leaves the record unchanged.
    An observation for a step already applied is accepted only if it is byte-identical to the one applied then (a repeated
    answer for a repeated action_id is exactly that); anything else for an old step is refused."""

    def __init__(self):
        self._full = None
        self._initial = None
        self._digests = []                  # sha256 of each applied observation, by step

    @property
    def step(self):
        """The step of the latest observation applied; -1 before the first."""
        return len(self._digests) - 1

    def update(self, obs):
        """Apply one observation. Returns True when it was applied, False when it was a verbatim repeat of an old one."""
        if not isinstance(obs, dict) or not isinstance(obs.get('step'), int) or isinstance(obs.get('step'), bool):
            raise StateRecordError('an observation needs an integer step')
        try:
            digest = sha256_text(canonical(obs))
        except (TypeError, ValueError, RecursionError) as exc:
            raise StateRecordError('observation is not plain data') from exc
        step = obs['step']
        if step < len(self._digests):
            if step >= 0 and self._digests[step] == digest:
                return False
            raise StateRecordError('observation for step %d does not match the one applied' % step)
        if step != len(self._digests):
            raise StateRecordError('observation out of order: expected step %d, got %d' % (len(self._digests), step))
        new = self._next(obs)
        self._full = new
        if step == 0:
            self._initial = copy.deepcopy(obs)
        self._digests.append(digest)
        return True

    def _next(self, obs):
        mode = obs.get('mode')
        if mode == 'full':
            if self._full is not None or obs['step'] != 0:
                raise StateRecordError('a full observation is only the first one (step 0)')
            if set(obs) != {'mode', 'step', *VIEW_KEYS}:
                raise StateRecordError('a full observation carries exactly the view')
            return {k: copy.deepcopy(obs[k]) for k in VIEW_KEYS}
        if mode != 'delta':
            raise StateRecordError('observation needs a mode of full or delta')
        if self._full is None:
            raise StateRecordError('the first observation must be full')
        need, may = {'mode', 'step', 'clock', 'last_outcome', 'changes'}, {'lateness_cost'}
        if not need <= set(obs) or set(obs) - need - may:
            raise StateRecordError('a delta carries mode, step, clock, last_outcome, changes and optionally lateness_cost')
        changes = obs['changes']
        if not isinstance(changes, dict) or set(changes) - set(CHANGING_SECTIONS):
            raise StateRecordError('changes may only name state, rules or tools')
        full = copy.deepcopy(self._full)
        full['clock'], full['last_outcome'] = copy.deepcopy(obs['clock']), copy.deepcopy(obs['last_outcome'])
        for section, node in changes.items():
            full[section] = _apply(full[section], node)
        if 'lateness_cost' in obs:
            full['lateness_cost'] = copy.deepcopy(obs['lateness_cost'])
        return full

    def feed_reply(self, text):
        """Take the observation out of one world tool reply (the JSON text the model got) and apply it. A reply with no
        observation is refused. Returns whatever `update` returns."""
        try:
            reply = json.loads(text)
        except (TypeError, ValueError) as exc:
            raise StateRecordError('reply is not JSON') from exc
        if not isinstance(reply, dict) or not isinstance(reply.get('observation'), dict):
            raise StateRecordError('reply carries no observation')
        return self.update(reply['observation'])

    @property
    def started(self):
        return self._full is not None

    def full(self):
        if self._full is None:
            raise StateRecordError('no observation yet')
        return copy.deepcopy(self._full)

    def initial_observation(self):
        if self._initial is None:
            raise StateRecordError('no observation yet')
        return copy.deepcopy(self._initial)

    def digest(self):
        return sha256_text(canonical(self.full()))

    def matches(self, view):
        """True when `view` (a complete view from the world) is the same value, same types all the way down."""
        try:
            return _same(json.loads(json.dumps(view)), self._full)
        except (TypeError, ValueError):
            return False


def _strings(node, out, depth=0):
    """Every key and string value inside decoded JSON (so a name written with JSON escapes is seen as the model will see it)."""
    if depth > 200:
        out.append('')                              # too deep to walk: the raw text scan still applies
        return
    if isinstance(node, dict):
        for k, v in node.items():
            out.append(str(k))
            _strings(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _strings(v, out, depth + 1)
    elif isinstance(node, str):
        out.append(node)


def _views(text):
    """The texts a package or request is scanned as: the raw text, and, when it is JSON, every decoded key and string, and
    strings that hold JSON themselves, decoded again (one level deep is enough for Pi's messages). All case-folded."""
    views = [text]
    try:
        node = json.loads(text)
    except (ValueError, RecursionError):
        node = None
    if node is not None:
        found = []
        _strings(node, found)
        views.extend(found)
        for item in found:
            if item[:1] in '{[':
                try:
                    inner = []
                    _strings(json.loads(item), inner)
                    views.extend(inner)
                except (ValueError, RecursionError):
                    pass
    return [v.casefold() for v in views]


def scan_package(text, fixture_id=None, private_strings=()):
    """What a package or a model request must not contain: a hidden key name, a private marker, the fixture's own name or any
    string the caller knows is private. Returns the problems (empty means clean). The search ignores case and also looks at what the
    JSON decodes to, so a name written with escapes (a backslash-u code) is found. A problem names a built-in marker, but never
    a caller's private string (it says which one by position), so a problem can be logged safely."""
    if not isinstance(text, str):
        try:
            text = json.dumps(text)
        except (TypeError, ValueError):
            return ['not serialisable, so not scannable']
    views = _views(text)
    problems = []
    builtin = sorted(set(PRIVATE_MARKERS) | set(HIDDEN_KEYS) | ({fixture_id} if fixture_id else set()))
    for needle in builtin:
        if needle and any(needle.casefold() in v for v in views):
            problems.append('contains %r' % (needle,))
    for i, secret in enumerate(private_strings):
        if isinstance(secret, str) and secret and any(secret.casefold() in v for v in views):
            problems.append('contains private string #%d' % i)
    return problems


class PackageLog:
    """An append-only JSONL file of every package built and every model request seen. Thread-safe. Never holds a credential:
    only package text (already scanned) and request bodies (a request that fails the scan is logged as a hash only)."""

    def __init__(self, path, fixture_id=None, private_strings=()):
        self.path = path
        self.fixture_id = fixture_id
        self.private_strings = tuple(private_strings)
        self._lock = threading.Lock()
        self._n = 0

    def _write(self, rec):
        with self._lock:
            self._n += 1
            rec = dict(rec, n=self._n)
            with open(self.path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(rec, sort_keys=True) + '\n')
                f.flush()
                os.fsync(f.fileno())

    def record_package(self, kind, step, text):
        self._write({'what': 'package', 'kind': kind, 'step': step, 'sha256': sha256_text(text), 'text': text})

    def request_hook(self, raw):
        """For ShimServer(request_hook=...): log the model request, scan it, return the problems. A request with a problem is
        logged by hash only, so the log never holds the private text."""
        if isinstance(raw, (bytes, bytearray)):
            try:
                text = bytes(raw).decode('utf-8')
            except UnicodeDecodeError:           # a body that is not UTF-8 cannot be read the way the model reads it: refused
                text = bytes(raw).decode('utf-8', 'replace')
                rec = {'what': 'model_request', 'sha256': sha256_text(text), 'problems': ['request body is not valid UTF-8']}
                self._write(rec)
                return rec['problems']
        else:
            text = str(raw)
        problems = scan_package(text, self.fixture_id, self.private_strings)
        try:
            json.loads(text)
        except (ValueError, RecursionError):
            problems.append('request body is not valid JSON')
        rec = {'what': 'model_request', 'sha256': sha256_text(text)}
        if problems:
            rec['problems'] = problems
        else:
            rec['text'] = text
        self._write(rec)
        return problems


class ContextBuilder:
    """Builds every prompt. `switches` is the harness switch dict (defaults mean v0.7 prompt text, no state record log)."""

    def __init__(self, switches=None, *, log=None, fixture_id=None, private_strings=()):
        from . import harness_config as hc
        self.switches = hc.validate_switches(switches)
        self.log = log
        self.fixture_id = fixture_id
        self.private_strings = tuple(private_strings)
        if self.switches['context_package'] == 'v0.8_package' and self.switches['state_record'] != 'on':
            raise ValueError('context_package=v0.8_package is built from the state record: it needs state_record=on')
        self.record = StateRecord()

    # ---- what the agent was shown
    def observe(self, observation):
        """Feed one observation the agent was shown. Returns True when applied. With state_record off only the first
        (step 0) observation is kept, which is all the v0.7 first prompt needs."""
        if self.switches['state_record'] != 'on' and self.record.started:
            return False
        return self.record.update(observation)

    def observe_reply(self, text):
        if self.switches['state_record'] != 'on' and self.record.started:
            return False
        return self.record.feed_reply(text)

    # ---- the prompts
    def _finish(self, kind, step, text):
        problems = scan_package(text, self.fixture_id, self.private_strings)
        if problems:
            raise ContextLeak('%s package refused: %s' % (kind, '; '.join(problems)))
        if self.log is not None:
            self.log.record_package(kind, step, text)
        return text

    def first_prompt(self):
        """The first message of an episode, built from the observations applied so far (the step-0 observation)."""
        initial = self.record.initial_observation()
        if self.switches['context_package'] == 'v0.8_package':
            text = canonical({'package': PACKAGE_SCHEMA, 'kind': 'first', 'step': 0, 'sections': {'state': initial}})
        else:
            text = 'Initial observation: ' + json.dumps({'observation': initial})
        return self._finish('first', 0, text)

    def resume_prompt(self):
        """The base message once older exchanges are dropped (or Pi resumes): the complete view as of the latest step."""
        if self.switches['state_record'] != 'on':
            raise StateRecordError('a resume prompt is built from the state record: it needs state_record=on')
        step = self.record.step
        if step < 0:
            raise StateRecordError('no observation yet')
        view = {'mode': 'full', 'step': step, **self.record.full()}
        if self.switches['context_package'] == 'v0.8_package':
            text = canonical({'package': PACKAGE_SCHEMA, 'kind': 'resume', 'step': step, 'sections': {'state': view}})
        else:
            text = ('Complete view as of step %d. Older messages were dropped; the changes below apply to this view: ' % step
                    + json.dumps({'observation': view}))
        return self._finish('resume', step, text)
