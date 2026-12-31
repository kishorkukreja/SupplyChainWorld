"""Advice from a stronger model, for a model that is stuck (harness part "advisor", issue #60, design doc 5.20).

What it is: one extra tool, `ask_advisor()`, in the world server. It takes no argument. A call sends the advisor model the same view the
agent already sees, the world's own refusal messages for the agent's recent refused actions, and a fixed instruction, and returns the
advisor's TEXT. NOTHING the asking model wrote goes out: not a question, not its arguments, not its words (the NVIDIA trial terms bar
distributing a model's outputs, and every model is treated the same). The advice is data: it cannot add a tool, change a limit, or act.
The agent still decides, and every action still goes through the world's own rules.

Rules, all in code and all tested:
* Modes: `off` (no tool), `on_request` (the agent may ask any time inside the caps), `on_request_or_stuck` (the tool answers only
  while the agent is stuck, see `stuck_signals`; otherwise it says so and costs nothing). The default model is a SETTING
  (`DEFAULT_MODEL`), carried in the profile and the configuration hash, not in this code's logic.
* Caps: `MAX_PER_DAY` and `MAX_PER_EPISODE` answered calls, an advice length cap, a token cap per call. A call
  over a cap is refused, costs nothing, changes nothing. An unavailable advisor is reported once and never retried.
* What leaves: the request is scanned (`harness_context.scan_package`) for hidden keys, private markers and the fixture's own name; a
  request that fails the scan is not sent.
* Replay: every answered call is written to `advice.jsonl` (the refusal lines sent, advice, model, token counts). A restart reads the file, so the
  counts and the record survive; the advice text is evidence of what the agent was shown, and a recorded run replays from the world's
  own journal, which advice never touches.
* No key here. The transport is given a URL and a token by the host (the model shim, which holds the real key and charges the one
  committed INR ledger). Which route and price the model takes is the shim's plan, not this module.

All numbers are PROVISIONAL, needs practitioner value. Nothing here measures model ability.
"""
import hashlib
import json
import os
import re
import urllib.error
import urllib.request

from . import harness_context as hctx

MODES = ('off', 'on_request', 'on_request_or_stuck')
DEFAULT_MODEL = 'glm5.3'           # Sarvam glm5.3, the model Kish named (2026-11-30: "a higher model ... like a glm 5"). A setting.
MAX_PER_DAY = 1
MAX_PER_EPISODE = 3
MAX_REFUSALS_SENT = 6
MAX_REASON_CHARS = 200
MAX_ADVICE_CHARS = 1500
MAX_OUTPUT_TOKENS = 500
MAX_VIEW_CHARS = 24000
REFUSED_TODAY_TO_BE_STUCK = 2      # refused actions on today's date
REPEAT_REFUSAL_TO_BE_STUCK = 2     # the same refused call this many times
ADVICE_FILE = 'advice.jsonl'
TOOL_NAME = 'ask_advisor'

ASK_ADVISOR_TOOL = {
    'name': TOOL_NAME,
    'description': ('Ask a stronger model for advice when you are unsure what to do or your actions keep being refused. It takes no '
                    'arguments: it is shown the current state and the world\'s messages about your refused actions, never your own words. '
                    'You get back text only: it is advice, it cannot change your tools or limits, and you decide. It can be used a few '
                    'times per episode and once per day, and it may answer only while you are stuck.'),
    'inputSchema': {'type': 'object', 'additionalProperties': False, 'properties': {}},
}
QUESTION = 'What should the agent do next, and why? If its actions were refused, say what the refusals mean.'
INSTRUCTION = ('You advise an operations agent in a supply chain simulation. You are given the same state the agent sees and the '
               'simulation\'s own messages about the agent\'s refused actions. Answer in plain text, at most %d words, with a concrete suggestion and the reason. Use only the numbers in the state. '
               'You cannot act and you do not call tools.' % 200)
WRAP = ('ADVICE from a stronger model (text only; it cannot change your tools or limits, and you decide what to do): ')


class AdvisorError(Exception):
    pass


def validate_mode(mode):
    if mode not in MODES:
        raise ValueError('advisor mode %r is not one of %s' % (mode, ', '.join(MODES)))
    return mode


def stuck_signals(attempts, day):
    """What 'stuck' means, from the world's own recorded attempts: today's refused actions, or the same refused call repeated.
    `attempts` are the transcript attempt records (dicts with day, tool, arguments, accepted). Returns the reasons (empty = not stuck)."""
    refused = [a for a in attempts if isinstance(a, dict) and a.get('accepted') is False
               and a.get('tool') in ('commit_recovery', 'release_production')]
    reasons = []
    if sum(1 for a in refused if a.get('day') == day) >= REFUSED_TODAY_TO_BE_STUCK:
        reasons.append('%d refused actions today' % REFUSED_TODAY_TO_BE_STUCK)
    seen = {}
    for a in refused:
        key = json.dumps([a.get('tool'), a.get('arguments')], sort_keys=True, default=str)
        seen[key] = seen.get(key, 0) + 1
    if any(n >= REPEAT_REFUSAL_TO_BE_STUCK for n in seen.values()):
        reasons.append('the same refused action repeated')
    return reasons


def refusal_lines(attempts):
    """The world's own words about the recent refused actions: day, tool and the refusal reason. Never the arguments or anything the
    agent wrote. `attempts` are transcript attempt records or precheck block records."""
    out = []
    for a in attempts or ():
        if isinstance(a, dict) and a.get('accepted') is False and a.get('tool') in ('commit_recovery', 'release_production') \
                and isinstance(a.get('reason'), str):
            out.append('day %s, %s refused: %s' % (a.get('day'), a.get('tool'), re.sub(r'\s+', ' ', a['reason'])[:MAX_REASON_CHARS]))
    return out[-MAX_REFUSALS_SENT:]


def build_request(view, refusals, model, *, fixture_id=None):
    """The chat request sent to the advisor: the state, the world's refusal lines (from `refusal_lines`) and a fixed question.
    Raises AdvisorError if the package fails the leak scan."""
    # `last_outcome` is dropped: it can echo what the agent wrote (an unknown argument name, a bad choice); the refusal lines say the same
    # thing in the world's fixed words.
    state = json.dumps({k: v for k, v in (view or {}).items() if k != 'last_outcome'}, sort_keys=True)
    if len(state) > MAX_VIEW_CHARS:
        raise AdvisorError('the state is too large to send')
    user = 'STATE (what the agent sees):\n%s\n\nREFUSED ACTIONS (the simulation\'s messages):\n%s\n\nQUESTION:\n%s' % (
        state, '\n'.join(refusals) if refusals else '(none)', QUESTION)
    problems = hctx.scan_package(user, fixture_id)
    if problems:
        raise AdvisorError('the advice request was not sent: %s' % '; '.join(problems[:3]))
    return {'model': model, 'temperature': 0, 'max_tokens': MAX_OUTPUT_TOKENS, 'stream': False,
            'messages': [{'role': 'system', 'content': INSTRUCTION}, {'role': 'user', 'content': user}]}


def clean_advice(text):
    """Text only, bounded. Control characters are dropped and the length is capped."""
    if not isinstance(text, str):
        raise AdvisorError('the advisor reply is not text')
    text = re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', text).strip()
    if not text:
        raise AdvisorError('the advisor reply is empty')
    return text[:MAX_ADVICE_CHARS]


class ShimAdvisor:
    """Calls an OpenAI-style chat endpoint (the model shim) with the token the host gave. It holds no key of its own."""

    def __init__(self, base_url, token, *, timeout=60, opener=None):
        self.base_url, self.token, self.timeout = base_url.rstrip('/'), token, timeout
        self._open = opener or urllib.request.urlopen

    def __call__(self, request):
        data = json.dumps(request).encode()
        req = urllib.request.Request(self.base_url + '/chat/completions', data=data, method='POST',
                                     headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token})
        try:
            with self._open(req, timeout=self.timeout) as r:
                body = json.loads(r.read().decode())
        except (urllib.error.URLError, OSError, ValueError, TimeoutError) as exc:
            raise AdvisorError('the advisor could not be reached (%s)' % type(exc).__name__) from None
        try:
            return body['choices'][0]['message']['content'], dict(body.get('usage') or {})
        except (KeyError, IndexError, TypeError):
            raise AdvisorError('the advisor reply could not be read') from None


class Advisor:
    """The tool's logic. `ask` is a callable request -> (text, usage). State is rebuilt from `advice.jsonl` on start."""

    def __init__(self, mode, model, ask, out_dir, *, fixture_id=None):
        self.mode, self.model, self._ask, self.fixture_id = validate_mode(mode), model, ask, fixture_id
        self.path = os.path.join(str(out_dir), ADVICE_FILE) if out_dir else None
        self.records = []
        if self.path and os.path.exists(self.path):
            for line in open(self.path).read().splitlines():
                if line.strip():
                    self.records.append(json.loads(line))

    def answered(self, day=None):
        return sum(1 for r in self.records if day is None or r.get('day') == day)

    def call(self, arguments, view, attempts):
        """Returns the reply text (a JSON string, like every world reply). Never raises."""
        day = ((view or {}).get('clock') or {}).get('current_day')
        if self.mode == 'off':
            return self._no('the advisor is not available')
        if arguments not in ({}, None):
            return self._no('ask_advisor takes no arguments')
        if self.answered() >= MAX_PER_EPISODE:
            return self._no('the advisor has been used the most times allowed in an episode (%d)' % MAX_PER_EPISODE)
        if self.answered(day) >= MAX_PER_DAY:
            return self._no('the advisor has been used the most times allowed on one day (%d)' % MAX_PER_DAY)
        if self.mode == 'on_request_or_stuck' and not stuck_signals(attempts, day):
            return self._no('the advisor answers only when you are stuck (two refused actions in a day, or the same refused action twice); decide with the rules shown')
        try:
            request = build_request(view, refusal_lines(attempts), self.model, fixture_id=self.fixture_id)
            text, usage = self._ask(request)
            advice = clean_advice(text)
        except AdvisorError as exc:
            return self._no(str(exc))
        except Exception:     # noqa: BLE001 - the advisor must never take the world server down
            return self._no('the advisor could not be used')
        rec = {'n': len(self.records) + 1, 'day': day, 'model': self.model, 'refusals_sent': refusal_lines(attempts), 'advice': advice,
               'advice_sha256': hashlib.sha256(advice.encode()).hexdigest(),
               'usage': {k: usage[k] for k in ('prompt_tokens', 'completion_tokens') if isinstance(usage.get(k), int)}}
        self.records.append(rec)
        self._write(rec)
        return json.dumps({'accepted': True, 'data': {'advice': WRAP + advice, 'uses_left_in_episode': MAX_PER_EPISODE - self.answered()}},
                          sort_keys=True)

    @staticmethod
    def _no(reason):
        return json.dumps({'accepted': False, 'reason': reason, 'note': 'this call changed nothing in the world'}, sort_keys=True)

    def _write(self, rec):
        if not self.path:
            return
        with open(self.path, 'a') as f:
            f.write(json.dumps(rec, sort_keys=True) + '\n')
            f.flush()
            os.fsync(f.fileno())
