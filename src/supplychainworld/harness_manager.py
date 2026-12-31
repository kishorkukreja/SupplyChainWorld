"""Manager, plan and skills for the stock Pi harness (stage 4, issue #60). Design: docs/harness-v0.8-design.md 5.1, 5.3, 5.6.

Three switches, all off by default, built beside `harness_config` (which is bound into committed run plans and is not edited):
* `manager` = off | on. The manager is fixed code over a fixed decision list (`harness/pi/manager/decisions_*.json`, data, not
  model output). Each simulated day it asks, one at a time, the decisions that are due, each as its own small prompt with only the
  facts that decision needs. Which decisions were asked, and what each call did, is written to `decisions.jsonl`.
* `plan` = off | start_only | start_plus_weekly (needs the manager). The model writes a short plan in prose; the harness stores,
  scans and hashes it and puts it in later decision prompts.
* `skills` = off | on (needs the manager). Skill files carry method and rules, never a fixture answer. Pi's own skill loader reads
  them with a file tool, and Pi bare has no file tool, so the manager puts the skills a decision lists into that decision's prompt.

Nothing here imports the world or the simulator. The state it reads is `harness_context.StateRecord`, rebuilt only from what the
model was shown. Every prompt is scanned for hidden keys and the fixture name before it is sent (`harness_context.scan_package`).
A decision's tool list is a request, not a lock: a call outside it is counted and reported (`off_decision_calls`), not blocked.

All business numbers are PROVISIONAL, needs practitioner value. Nothing here says anything about model ability.
"""
import hashlib
import json
import re
from pathlib import Path

from . import harness_config as hc
from . import harness_context as hx

ROOT = Path(__file__).resolve().parents[2]
MANAGER_DIR = ROOT / 'harness' / 'pi' / 'manager'
SKILLS_DIR = MANAGER_DIR / 'skills'
DEFAULT_DECISIONS = MANAGER_DIR / 'decisions_s01.json'
DECISIONS_SCHEMA = 'harness-decisions-1'
STAGE4_SCHEMA = 'harness-config-stage4-1'
STAGE4_SWITCHES = ('manager', 'plan', 'skills')
TOOL_PREFIX = 'mcp__%s__' % hc.MCP_SERVER_NAME
WORLD_TOOLS = tuple(hc.V07_REFERENCE['tools'])
PLAN_MAX_CHARS = 1200
PLAN_EVERY_DAYS = 7
MAX_ASKS_PER_DECISION_DAY = 3             # the same decision on the same day, when nothing changed (a model that does not act)
ALWAYS = 'always'
FACTS = ('always', 'first_day', 'new_information', 'alert_visible', 'offer_open_today', 'open_demand_unmet', 'no_release_today')
OPS = {'>': lambda a, b: a > b, '>=': lambda a, b: a >= b, '==': lambda a, b: a == b, '!=': lambda a, b: a != b,
       '<': lambda a, b: a < b, '<=': lambda a, b: a <= b}
# paths a decision may show the model: the agent-visible view only
VISIBLE_ROOTS = hx.VIEW_KEYS

TEMPLATES = {
    'decision': 'Decision "{id}", day {day} of {horizon}.\n{question}\n{plan}{skills}Facts for this decision: {facts}\n'
                'Tools you may use for this decision: {tools}. When this decision is finished, reply with the one word: done.',
    'plan': 'Before the first action, write a short plan in plain prose, at most {words} words, from the state below. Name what you will '
            'watch and what you will protect. Do not call a tool for this message; this message is the exception to the rule about '
            'replying in prose. State: {state}',
    'replan': 'It is day {day}. Rewrite your plan in plain prose, at most {words} words, from the state below. Do not call a tool for '
              'this message. Your last plan was: {last}\nState: {state}',
    'plan_block': 'Your plan (written on day {day}): {text}\n',
    'skill_block': 'Notes on method (rules and method only):\n{text}\n',
}
PLAN_WORDS = 120


class ManagerError(ValueError):
    pass


def sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def canonical(obj):
    return hx.canonical(obj)


# ---- data files
def load_decisions(path=None):
    """Read and check a decision list. A malformed list is an error, never repaired."""
    path = Path(path or DEFAULT_DECISIONS)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ManagerError('decision list cannot be read: %s' % exc) from None
    if not isinstance(data, dict) or data.get('schema') != DECISIONS_SCHEMA or not isinstance(data.get('decisions'), list) or not data['decisions']:
        raise ManagerError('decision list has the wrong schema')
    seen = set()
    for d in data['decisions']:
        if not isinstance(d, dict) or not isinstance(d.get('id'), str) or d['id'] in seen:
            raise ManagerError('decision needs a unique id')
        seen.add(d['id'])
        if not isinstance(d.get('question'), str) or not d['question']:
            raise ManagerError('decision %s needs a question' % d['id'])
        _check_due(d.get('due'), d['id'])
        for p in d.get('slice') or []:
            if not isinstance(p, str) or p.split('.')[0] not in VISIBLE_ROOTS:
                raise ManagerError('decision %s slice path %r is not in the agent-visible view' % (d['id'], p))
        tools = d.get('allowed_tools')
        if not isinstance(tools, list) or not tools or any(t not in WORLD_TOOLS for t in tools):
            raise ManagerError('decision %s allowed_tools must be world tools' % d['id'])
        for opt in ('label', 'tools_shown'):
            if opt in d and (not isinstance(d[opt], str) or not d[opt]):
                raise ManagerError('decision %s: %s must be a non-empty string' % (d['id'], opt))
        if not isinstance(d.get('skills', []), list):
            raise ManagerError('decision %s skills must be a list' % d['id'])
    if data['decisions'][-1]['id'] != 'advance' or data['decisions'][-1]['allowed_tools'] != ['advance_day']:
        raise ManagerError('the last decision must be advance (the only way time moves)')
    return data


def _check_due(node, did, depth=0):
    if depth > 8 or not isinstance(node, dict):
        raise ManagerError('decision %s: due is malformed' % did)
    keys = set(node)
    if keys in ({'all'}, {'any'}):
        items = node.get('all', node.get('any'))
        if not isinstance(items, list) or not items:
            raise ManagerError('decision %s: all/any needs a list' % did)
        for n in items:
            _check_due(n, did, depth + 1)
    elif keys == {'fact'}:
        if node['fact'] not in FACTS:
            raise ManagerError('decision %s: unknown fact %r' % (did, node['fact']))
    elif keys == {'path', 'op', 'value'}:
        if node['op'] not in OPS or not isinstance(node['path'], str) or node['path'].split('.')[0] not in VISIBLE_ROOTS \
                or isinstance(node['value'], bool) or not isinstance(node['value'], (int, float)):
            raise ManagerError('decision %s: bad path condition' % did)
    else:
        raise ManagerError('decision %s: due has unknown keys' % did)


_FRONT = re.compile(r'\A---\n(.*?)\n---\n(.*)\Z', re.S)


def load_skills(directory=None):
    """name -> {'use_when', 'body'}. A file needs front matter with name and use_when; the name must equal the file name."""
    out = {}
    for p in sorted(Path(directory or SKILLS_DIR).glob('*.md')):
        m = _FRONT.match(p.read_text(encoding='utf-8'))
        if not m:
            raise ManagerError('skill %s needs front matter' % p.name)
        meta = dict(line.split(': ', 1) for line in m.group(1).splitlines() if ': ' in line)
        if meta.get('name') != p.stem or not meta.get('use_when'):
            raise ManagerError('skill %s needs name equal to the file name and a use_when line' % p.name)
        out[p.stem] = {'use_when': meta['use_when'], 'body': m.group(2).strip(), 'sha256': sha256_text(p.read_text(encoding='utf-8'))}
    return out


def skill_problems(skills, forbidden_numbers=()):
    """Skills carry method, not numbers. Returns the problems: any digit, and any fixture number given in `forbidden_numbers`."""
    problems = []
    for name, s in skills.items():
        text = s['use_when'] + '\n' + s['body']
        if re.search(r'\d', text):
            problems.append('skill %s holds a digit' % name)
        for n in forbidden_numbers:
            if re.search(r'(?<![\w.])%s(?![\w.])' % re.escape(str(n)), text):
                problems.append('skill %s holds the fixture number %s' % (name, n))
    return problems


# ---- switches and the configuration hash
def validate_stage4(switches):
    """Return (stage4 settings, base switches). The base switches go to harness_config unchanged and get the stage 4 names reset to off."""
    sw = dict(switches or {})
    s4 = {'manager': sw.pop('manager', 'off'), 'plan': sw.pop('plan', 'off'), 'skills': sw.pop('skills', 'off')}
    for name, ok in (('manager', ('off', 'on')), ('plan', ('off', 'start_only', 'start_plus_weekly')), ('skills', ('off', 'on'))):
        if s4[name] not in ok:
            raise ValueError('switch %r has no setting %r' % (name, s4[name]))
    if s4['manager'] == 'off' and (s4['plan'] != 'off' or s4['skills'] != 'off'):
        raise hc.NotBuiltYet('plan and skills run inside the manager in stage 4; they are not built without manager=on')
    base = hc.validate_switches(sw)
    if s4['manager'] == 'on' and base['state_record'] != 'on':
        raise ValueError('manager=on reads the state record: it needs state_record=on')
    return s4, base


def build_stage4_config(switches, decisions_path=None, skills_dir=None, *, lockfile=None):
    """With the three switches off this is exactly `harness_config.build_config` (same hash as Pi bare). Otherwise it adds a stage4
    section that covers the decision list, every skill file, the prompt templates and the plan limits."""
    s4, base = validate_stage4(switches)
    config = hc.build_config(base, lockfile=lockfile)
    if s4 == {'manager': 'off', 'plan': 'off', 'skills': 'off'}:
        return config
    skills = load_skills(skills_dir) if s4['skills'] == 'on' else {}
    config = dict(config, arm='pi_custom')
    config['stage4'] = {'schema': STAGE4_SCHEMA, 'switches': s4,
                        'decisions_sha256': sha256_text(canonical(load_decisions(decisions_path))),
                        'skills': {n: s['sha256'] for n, s in skills.items()},
                        'templates_sha256': sha256_text(canonical(TEMPLATES)),
                        'limits': {'plan_max_chars': PLAN_MAX_CHARS, 'plan_words': PLAN_WORDS, 'plan_every_days': PLAN_EVERY_DAYS,
                                   'max_asks_per_decision_day': MAX_ASKS_PER_DECISION_DAY}}
    return config


# ---- the manager
def _get(view, path):
    node = view
    for part in path.split('.'):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _day(view):
    return (view.get('clock') or {}).get('current_day')


def _offer_open(view):
    offers = _get(view, 'rules.recovery_offers')
    if not isinstance(offers, dict):
        return False
    return any(isinstance(o, dict) and isinstance(o.get('today'), dict) for k, o in offers.items() if k in ('expedite', 'alternate'))


class Manager:
    """Chooses the next decision from the visible view. Keeps only counters (what was asked today, the information seen), no model output."""

    def __init__(self, decisions):
        self.decisions = decisions['decisions']
        self.day = None
        self.asked = {}                     # decision id -> times asked today
        self.info_seen = 0
        self._info_now = False

    def _facts(self, view):
        state = view.get('state') or {}
        info = len(state.get('signals') or []) + len(state.get('notices') or [])
        return {'always': True, 'first_day': _day(view) == 1, 'new_information': info > self.info_seen,
                'alert_visible': info > 0, 'offer_open_today': _offer_open(view),
                'open_demand_unmet': (state.get('open_demand') or 0) > (state.get('finished_on_hand') or 0),
                'no_release_today': state.get('scheduled_production') is None}

    def _holds(self, node, view, facts):
        if 'all' in node:
            return all(self._holds(n, view, facts) for n in node['all'])
        if 'any' in node:
            return any(self._holds(n, view, facts) for n in node['any'])
        if 'fact' in node:
            return facts[node['fact']]
        v = _get(view, node['path'])
        return isinstance(v, (int, float)) and not isinstance(v, bool) and OPS[node['op']](v, node['value'])

    def next(self, view):
        """The decision to ask now, or None when none is left today (never happens before advance) or the episode is over."""
        if (view.get('clock') or {}).get('phase') != 'action':
            return None
        day = _day(view)
        if day != self.day:
            self.day, self.asked = day, {}
        facts = self._facts(view)
        for d in self.decisions:
            n = self.asked.get(d['id'], 0)
            if n >= MAX_ASKS_PER_DECISION_DAY:
                if d['id'] == 'advance':
                    raise ManagerError('stalled: the day was not closed after %d asks' % n)
                continue
            if d['id'] != 'advance' and n >= 1:
                continue
            if self._holds(d['due'], view, facts):
                self.asked[d['id']] = n + 1
                return d
        return None

    def note_decision_done(self, decision, view):
        if decision['id'] == 'check_delay':
            state = view.get('state') or {}
            self.info_seen = len(state.get('signals') or []) + len(state.get('notices') or [])


# ---- prompts
def _slice(view, paths):
    out = {}
    for p in paths:
        v = _get(view, p)
        if v is not None:
            out[p] = v
    return out


def _words(text, n):
    return ' '.join(text.split()[:n])


def _clean_plan(text):
    text = ' '.join(str(text or '').split())
    return text[:PLAN_MAX_CHARS]


def decision_prompt(decision, view, *, plan=None, skills=None, builder=None):
    """One decision as a prompt. `plan` is (day, text) or None; `skills` is the loaded skill dict or None."""
    plan_text = TEMPLATES['plan_block'].format(day=plan[0], text=plan[1]) if plan else ''
    names = [n for n in decision.get('skills') or [] if skills and n in skills]
    skill_text = TEMPLATES['skill_block'].format(text='\n\n'.join(skills[n]['body'] for n in names)) if names else ''
    clock = view.get('clock') or {}
    text = TEMPLATES['decision'].format(id=decision.get('label', decision['id']), day=clock.get('current_day'), horizon=clock.get('horizon_days'),
                                        question=decision['question'], plan=plan_text, skills=skill_text,
                                        facts=canonical(_slice(view, decision.get('slice') or [])),
                                        tools=decision.get('tools_shown') or ', '.join(decision['allowed_tools']))
    return builder._finish('decision', view.get('step', 0), text) if builder is not None else text


def plan_prompt(view, last=None, builder=None):
    state = canonical({k: view[k] for k in ('clock', 'state', 'rules') if k in view})
    if last is None:
        text = TEMPLATES['plan'].format(words=PLAN_WORDS, state=state)
    else:
        text = TEMPLATES['replan'].format(day=_day(view), words=PLAN_WORDS, last=last[1], state=state)
    return builder._finish('plan', 0, text) if builder is not None else text


# ---- reading Pi's events
def reply_texts(events):
    """The text of every tool result the model got, in order (Pi's `message_end` of role toolResult)."""
    out = []
    for e in events:
        m = e.get('message') or {}
        if e.get('type') == 'message_end' and m.get('role') == 'toolResult':
            out.append(''.join(c.get('text', '') for c in m.get('content', []) if isinstance(c, dict)))
    return out


def assistant_text(events):
    """The last assistant text of these events, or ''."""
    last = ''
    for e in events:
        m = e.get('message') or {}
        if e.get('type') == 'message_end' and m.get('role') == 'assistant':
            t = ''.join(c.get('text', '') for c in m.get('content', []) if isinstance(c, dict) and c.get('type') == 'text')
            if t.strip():
                last = t
    return last


def called_tools(events):
    names = []
    for e in events:
        if e.get('type') == 'tool_execution_start':
            n = str(e.get('toolName') or '')
            names.append(n[len(TOOL_PREFIX):] if n.startswith(TOOL_PREFIX) else n)
    return names


class ManagedEpisode:
    """Drive one episode with the manager. `session` is anything with `prompt(text) -> events` (a `PiRpcSession`, or a fake in tests).
    `builder` is a `harness_context.ContextBuilder` that holds the state record. The world's own record stays the evidence."""

    def __init__(self, session, builder, switches, *, decisions_path=None, skills_dir=None, log_path=None, max_decisions=None, horizon=None, first_prompt=None):
        self.s4, self.base = validate_stage4(switches)
        if self.s4['manager'] != 'on':
            raise ManagerError('ManagedEpisode needs manager=on')
        self.session, self.builder = session, builder
        self.decisions = load_decisions(decisions_path)
        self.skills = load_skills(skills_dir) if self.s4['skills'] == 'on' else None
        self.manager = Manager(self.decisions)
        self.plan = None                                    # (day, text)
        self.plans = []                                     # every plan written: day, sha256, text or why it was dropped
        self.log = []
        self.log_path = Path(log_path) if log_path else None
        self.max_decisions = max_decisions
        self.stop = None
        self.horizon = horizon
        self.first_prompt = first_prompt            # optional first message (same text as the bare arm sends); scanned like every prompt

    def _write(self, rec):
        self.log.append(rec)
        if self.log_path is not None:
            with self.log_path.open('a', encoding='utf-8') as f:
                f.write(json.dumps(rec, sort_keys=True) + '\n')

    def _feed(self, events):
        for text in reply_texts(events):
            if '"observation"' not in text:
                continue
            try:
                self.builder.observe_reply(text)
            except hx.StateRecordError as exc:
                self.stop = 'record_error: %s' % str(exc)[:120]
                return False
        return True

    def _view(self):
        return self.builder.record.full()

    def _write_plan(self, view):
        replan = self.plan is not None
        prompt = plan_prompt(view, self.plan, self.builder)
        events = self.session.prompt(prompt)
        tools = called_tools(events)
        self._feed(events)
        text = _clean_plan(assistant_text(events))
        problems = hx.scan_package(text, self.builder.fixture_id, self.builder.private_strings) if text else []
        rec = {'what': 'plan', 'day': _day(view), 'replan': replan, 'prompt_sha256': sha256_text(prompt), 'tool_calls': tools}
        if not text:
            rec['kept'] = False
            rec['why'] = 'empty'
        elif problems:
            rec['kept'] = False
            rec['why'] = 'leak scan: %d problem(s)' % len(problems)             # the text is not stored
        else:
            rec.update({'kept': True, 'text': text, 'sha256': sha256_text(text)})
            self.plan = (_day(view), text)
        self.plans.append({k: rec[k] for k in ('day', 'kept') if k in rec})
        self._write(rec)

    def _plan_due(self, view):
        mode = self.s4['plan']
        if mode == 'off':
            return False
        if not self.plans:
            return True
        return mode == 'start_plus_weekly' and self.plan is not None and _day(view) - self.plan[0] >= PLAN_EVERY_DAYS

    def run(self):
        """Run until the episode is complete or something stops it. Returns a summary dict; `stop` says why."""
        if not self.builder.record.started:
            raise ManagerError('the builder must have seen the first observation before the episode starts')
        first = self.builder.first_prompt() if self.first_prompt is None else self.builder._finish('first', 0, self.first_prompt)
        self._feed(self.session.prompt(first))
        n = 0
        while self.stop is None:
            view = self._view()
            if self._plan_due(view) and not any(p['day'] == _day(view) for p in self.plans):
                self._write_plan(view)
                if self.stop:
                    break
                view = self._view()
            try:
                d = self.manager.next(view)
            except ManagerError as exc:
                self.stop = str(exc)
                break
            if d is None:
                self.stop = 'complete' if (view.get('clock') or {}).get('phase') != 'action' else 'no_decision_due'
                break
            n += 1
            if self.max_decisions is not None and n > self.max_decisions:
                self.stop = 'decision_cap'
                break
            prompt = decision_prompt(d, view, plan=self.plan, skills=self.skills, builder=self.builder)
            step_before = self.builder.record.step
            events = self.session.prompt(prompt)
            tools = called_tools(events)
            ok = self._feed(events)
            allowed = set(d['allowed_tools']) | {'read_state'}
            self._write({'what': 'decision', 'decision': d['id'], 'day': _day(view), 'ask': self.manager.asked[d['id']],
                         'prompt_sha256': sha256_text(prompt), 'tool_calls': tools,
                         'off_decision_calls': [t for t in tools if t not in allowed], 'steps': self.builder.record.step - step_before,
                         'reply_text_sha256': sha256_text(assistant_text(events))})
            if not ok:
                break
            self.manager.note_decision_done(d, self._view())
        return self.summary()

    def summary(self):
        decisions = [r for r in self.log if r['what'] == 'decision']
        by = {}
        for r in decisions:
            by[r['decision']] = by.get(r['decision'], 0) + 1
        return {'stop': self.stop, 'decisions_asked': len(decisions), 'asked_by_decision': by,
                'off_decision_calls': sum(len(r['off_decision_calls']) for r in decisions),
                'no_call_decisions': sum(1 for r in decisions if not r['tool_calls']),
                'plans': self.plans, 'plan_hash': sha256_text(self.plan[1]) if self.plan else None}
