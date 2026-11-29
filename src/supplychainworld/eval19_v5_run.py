"""eval19-5 run orchestration: six models, five S01 v0.7 scenarios, 2 repeats each, one model after another. Version `eval19-5-run-1`.

This module only ORCHESTRATES. It adds no rule for the world, the prompt, the checker or the adapters: the episode and its grading
come from `eval19_v5` (the v0.7 world and checker, the length-aware agent of `llm_adapter_v2`), the OpenRouter route is `llm_adapter`
behind `eval19.Guard` (free-only, USD 0), and the Sarvam route is `sarvam_adapter` (paid, one INR cap for the whole run) behind its
own Guard. Nothing here makes a network call unless the caller passes live base transports, and the script that does so refuses to
run before the plan is committed.

It mirrors `eval19_v3_run` (which is not edited) and differs in these ways:
* the queue runs ONE MODEL AT A TIME, in roster order, which alternates one Sarvam model and one OpenRouter model;
* the breaker (6 consecutive HTTP 429, or 2 consecutive HTTP 403) is the frozen `eval19.Guard` one, but a stop now also stores the
  UTC time and the counts that caused it (`stopped_v5.json`), so a later resume can tell how old a stop is; a stop older than
  `lift_stops_after_hours` is lifted at start, and the episodes that were recorded as not run only because of it are queued again;
* every episode is graded by the independent v0.7 checker through `eval19_v5.grade_s01`, traced through `tracing_v2` (model tag),
  and recorded with its length-aware telemetry (cut replies, caps sent);
* one INR ledger (`sarvam_spend.jsonl`) and one request ledger per route are shared by every model of the run, so the caps are
  caps for the whole run, also across a restart and across the per-model script.

All business numbers are PROVISIONAL, needs practitioner value. Software tests only: nothing here claims model ability.
"""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import eval19 as ev
from . import eval19_v2 as ev2
from . import eval19_v3_run as er3
from . import eval19_v5 as ev5
from . import llm_adapter as la
from . import llm_adapter_v2 as lv2
from . import sarvam_adapter as sa
from . import tracing_v2

ROOT = er3.ROOT
RUN_SCHEMA = 'eval19-5-run-1'
PLAN_SCHEMA = 'eval19-5-plan-1'
ROSTER_PATH = ROOT / 'config' / 'eval19_v5_roster.json'
PLAN_PATH = ROOT / 'evidence' / 'eval19-5' / 'plan.json'
PROVIDERS = er3.PROVIDERS
DEFAULT_REPEATS = 2
MAX_REPEATS = er3.MAX_REPEATS
OPENROUTER_REQUEST_CAP = 2000    # guard cap on HTTP requests, retries included
SARVAM_REQUEST_CAP = 2000
STOPS_FILE = 'stopped_v5.json'
ASSUMED_MAX_REQUEST_BYTES = 60000   # only for the worked worst-case figure in the plan; the INR cap itself does not depend on it
CHECKER_LABEL = 'independent v0.7 checker'

RosterError, PreflightError = er3.RosterError, er3.PreflightError
validate_roster, file_hash, git_committed_clean = er3.validate_roster, er3.file_hash, er3.git_committed_clean
_load_json, _save_json, episode_file = er3._load_json, er3._save_json, er3.episode_file

# Every file whose behaviour can change what a model is sent, what it costs, how it is graded or what is recorded. A test checks that
# every supplychainworld module this module imports (directly or not) is in this list.
HARNESS_FILES = (
    'src/supplychainworld/eval19_v5_run.py', 'src/supplychainworld/eval19_v5.py', 'src/supplychainworld/eval19_v5_summary.py',
    'src/supplychainworld/eval19_v4.py', 'src/supplychainworld/eval19_v3.py', 'src/supplychainworld/eval19_v3_run.py',
    'src/supplychainworld/eval19_v3_summary_v2.py', 'src/supplychainworld/eval19_v2.py', 'src/supplychainworld/eval19.py',
    'src/supplychainworld/llm_adapter.py', 'src/supplychainworld/llm_adapter_v2.py', 'src/supplychainworld/sarvam_adapter.py',
    'src/supplychainworld/tracing.py', 'src/supplychainworld/tracing_v2.py',
    'src/supplychainworld/schemas.py', 'src/supplychainworld/schemas_v11.py', 'src/supplychainworld/schemas_v12.py',
    'src/supplychainworld/schemas_v121.py',
    'src/supplychainworld/agent_runner.py', 'src/supplychainworld/agent_runner_v2.py', 'src/supplychainworld/agent_runner_v3.py',
    'src/supplychainworld/agent_runner_v4.py', 'src/supplychainworld/agent_runner_v5.py', 'src/supplychainworld/agent_runner_v6.py',
    'src/supplychainworld/agent_runner_v7.py',
    'src/supplychainworld/dynamic.py', 'src/supplychainworld/dynamic_v2.py', 'src/supplychainworld/dynamic_v3.py',
    'src/supplychainworld/dynamic_v4.py', 'src/supplychainworld/dynamic_v5.py', 'src/supplychainworld/dynamic_v6.py',
    'src/supplychainworld/dynamic_v7.py',
    'src/supplychainworld/dynamic_verifier.py', 'src/supplychainworld/dynamic_verifier_v2.py', 'src/supplychainworld/dynamic_verifier_v3.py',
    'src/supplychainworld/dynamic_verifier_v4.py', 'src/supplychainworld/dynamic_verifier_v5.py', 'src/supplychainworld/dynamic_verifier_v6.py',
    'src/supplychainworld/dynamic_verifier_v7.py',
    'src/supplychainworld/dynamic_demo.py', 'src/supplychainworld/dynamic_demo_v2.py', 'src/supplychainworld/dynamic_demo_v3.py',
    'src/supplychainworld/dynamic_demo_v4.py', 'src/supplychainworld/dynamic_demo_v5.py', 'src/supplychainworld/dynamic_demo_v6.py',
    'src/supplychainworld/dynamic_demo_v7.py',
    'scripts/run_eval19_v5.py', 'config/eval19_v5_roster.json', 'docs/eval19-v5-plan.md')
FIXTURE_FILES = ('fixtures/dynamic/v0.7/scenarios.json', 'fixtures/dynamic/v0.7/hand-ledgers.json')

# The run 3 numbers the scenario changes are compared against: docs/eval19-3-findings/SUMMARY.md and the per-model reports.
RUN3_BASELINE = {
    'source': 'docs/eval19-3-findings/SUMMARY.md and the per-model reports (2026-11-28), S01 v0.6, 2 repeats x 5 fixtures per model',
    'completed_episodes': {'sarvam-105b': 7, 'baidu/ernie-5.5-flash-preview:free': 9, 'glm5.3-flash': 10,
                           'nvidia/nemotron-3-ultra-550b-a55b:free': 10, 'deepseekv4.1-flash-1017': 4},
    'lost_to_output_cap': {'sarvam-105b': 3, 'baidu/ernie-5.5-flash-preview:free': 1, 'glm5.3-flash': 0,
                           'nvidia/nemotron-3-ultra-550b-a55b:free': 0, 'deepseekv4.1-flash-1017': 6},
    'episodes_with_final_day_scorecard_refusal': {'sarvam-105b': 7, 'baidu/ernie-5.5-flash-preview:free': 0, 'glm5.3-flash': 0,
                                                  'nvidia/nemotron-3-ultra-550b-a55b:free': 5, 'deepseekv4.1-flash-1017': 0},
    'split_decision_pairs_counted_by_hand': {'sarvam-105b': 1, 'baidu/ernie-5.5-flash-preview:free': 1, 'glm5.3-flash': 1,
                                             'nvidia/nemotron-3-ultra-550b-a55b:free': 1, 'deepseekv4.1-flash-1017': None},
    'zero_quantity_releases': 'accepted by the v0.6 world (seen from Ernie and Sarvam); not machine-counted',
    'gemma': 'google/gemma-4-31b-it:free returned only upstream HTTP 429 in run 3: 0 episodes, no baseline'}


# --------------------------------------------------------------------------- roster, queue, plan

def load_roster(path=ROSTER_PATH):
    return validate_roster(json.loads(Path(path).read_text()))


def fixtures():
    by = {f['fixture_id']: f for f in ev5.load_fixtures()}
    return [by[i] for i in ev5.S01_ORDER_V7]


def build_queue(models, scenario_ids, repeats):
    """Fixed order: for each model in roster order, for each repeat, for each scenario. One model finishes before the next starts."""
    if not isinstance(repeats, int) or isinstance(repeats, bool) or not 1 <= repeats <= MAX_REPEATS:
        raise ValueError('repeats must be an integer from 1 to %d' % MAX_REPEATS)
    return [{'repeat': r, 'fixture_id': s, 'model': m['id'], 'provider': m['provider']}
            for m in models for r in range(1, repeats + 1) for s in scenario_ids]


def worst_case_requests(models, fx, repeats):
    """Upper bound on model calls: each episode may use at most 6 x horizon_days calls (the per-episode limit; nudges count), per route."""
    out = {p: 0 for p in PROVIDERS}
    for m in models:
        out[m['provider']] += repeats * sum(6 * f['horizon_days'] for f in fx)
    return out


def worst_case_sarvam_inr(models, fx, repeats, ceiling=lv2.DEFAULT_CEILING_TOKENS, request_bytes=ASSUMED_MAX_REQUEST_BYTES):
    """Worked figure: if every Sarvam call were reserved at the raised cap and an assumed request size. The cap is enforced per call."""
    per_call = {m['id']: sa.price_inr(m['id'], request_bytes / sa.CHARS_PER_TOKEN_WORST, ceiling)
                for m in models if m['provider'] == 'sarvam'}
    calls = repeats * sum(6 * f['horizon_days'] for f in fx)
    return {'assumed_request_bytes': request_bytes, 'ceiling_tokens': ceiling, 'calls_per_model': calls,
            'reservation_per_call_inr': {k: round(v, 4) for k, v in per_call.items()},
            'sum_inr_if_every_call_reserved_at_that_size': round(sum(v * calls for v in per_call.values()), 2),
            'note': 'an upper illustration. A call is SETTLED at its priced usage, which is far smaller; the INR cap is enforced per call by '
                    'SarvamSpend whatever the request size is.'}


sha_plan = er3.sha_plan


def build_plan(*, repeats=DEFAULT_REPEATS, roster_path=ROSTER_PATH, cap_inr=sa.CAP_INR, git_head=None, now=None, root=ROOT):
    models = load_roster(roster_path)
    fx = fixtures()
    queue = build_queue(models, [f['fixture_id'] for f in fx], repeats)
    worst = worst_case_requests(models, fx, repeats)
    if not isinstance(cap_inr, (int, float)) or isinstance(cap_inr, bool) or not 0 < cap_inr <= sa.CAP_INR:
        raise ValueError('cap_inr must be above 0 and at most %s' % sa.CAP_INR)
    policy = lv2.LengthPolicy()
    plan = {
        'schema': PLAN_SCHEMA, 'harness_version': 'eval19-5', 'run_schema': RUN_SCHEMA,
        'status': ('PLAN. Commit this file on its own, with nothing else in the commit, BEFORE any model call. A plan committed '
                   'after a call is not a pre-registration. The run script refuses to start unless this file is committed and unchanged. '
                   'The test plan in prose is docs/eval19-v5-plan.md (hashed below).'),
        'purpose': ('One rerun of six models on the S01 v0.7 world, to see whether the SCENARIO changes (the length-aware adapter, the '
                    'final-day text, the lateness line, refusal of non-positive quantities, changes-only observations) did what they were '
                    'built to do, compared with eval19-3 on five stated counts. Not a benchmark, not a leaderboard, no claim about model '
                    'ability, generalization or training value.'),
        'owner_decisions': ['one rerun of six models on S01 v0.7 with the length-aware adapter',
                            'recursive/flint-v1.0:free (OpenRouter free, verified to return tool calls at $0 pricing) replaces Gemma',
                            'Sarvam: its own adapter, hard cap INR 10000 for the whole run (decision of 2026-11-23, unchanged)',
                            'OpenRouter: free-tier only, USD 0 ceiling (unchanged)',
                            'run order alternates one Sarvam model and one OpenRouter model; per model 2 repeats x 5 fixtures, sequential'],
        'models': [{k: m[k] for k in ('id', 'provider', 'label') if k in m} for m in models],
        'scenarios': [{'fixture_id': f['fixture_id'], 'horizon_days': f['horizon_days'],
                       'disruption_class': f['disruption_class']} for f in fx],
        'repeats': repeats,
        'episodes_total': len(queue),
        'episodes_by_provider': {p: sum(1 for q in queue if q['provider'] == p) for p in PROVIDERS},
        'queue_order': 'for model in the roster order (Sarvam and OpenRouter alternate): for repeat in 1..R: for scenario in the order above',
        'queue': queue,
        'world_and_grading': {
            'world': 'S01 v0.7: lateness-cost line, quantities at or below zero refused, changes-only observations (first view full, then deltas)',
            'prompt': ('eval19_v5.S01_SYSTEM_PROMPT_V5 and tool descriptions built from agent_runner_v7.RULES_V7 plus the eval19-4 final-day '
                       'text; a base paragraph explains how deltas work; frozen at this commit'),
            'agent': ('llm_adapter_v2 length-aware call step on the v0.7 world (eval19_v5.AgentV5): the agent keeps the complete view with '
                      'ViewTracker; when the rolling window drops old exchanges the first message becomes the complete view as of the '
                      'oldest kept exchange; read_state returns the complete view'),
            'grading': ('independent checker dynamic_verifier_v7.verify_run on the recorded history, scorecard, action log AND every '
                        'observation shown; replay_v7 on a fresh world; leak scan over everything the model saw. A pass flag from the '
                        'simulator is never read.'),
            'metrics': 'reported separately and never combined into one score',
            'no_single_score': True, 'no_leaderboard': True},
        'limits': {
            's01_per_episode': {'max_model_calls': '6 x horizon_days (nudged and retried decisions count)', 'max_total_tokens': 400000,
                                'max_output_tokens_base': ev2.MAX_OUTPUT_TOKENS, 'memory_window_exchanges': 8,
                                'max_consecutive_non_tool_replies': 2, 'temperature': 0.0, 'timeout_seconds': 90},
            'length_policy': dict(policy.as_dict(), nudge_text=lv2.LENGTH_NUDGE, stop_reason_for_cut=lv2.TRUNCATED,
                                  worst_case_calls_per_decision=policy.worst_case_calls_per_decision(2),
                                  rule=('a reply with finish_reason length, no tool call and empty text is a cut reply: its own nudge, '
                                        'max_tokens doubled (never above the ceiling), at most 2 in a row, then stop reason truncated')),
            'worst_case_model_calls': worst,
            'request_caps': {'openrouter': OPENROUTER_REQUEST_CAP, 'sarvam': SARVAM_REQUEST_CAP,
                             'counts': 'every HTTP request including retries; shared by all models of the route, kept across restarts'},
            'throttle': 'at least %.1f seconds between any two requests on a route' % ev.MIN_INTERVAL_SECONDS,
            'retry': {'max_retries_per_logical_call': ev.MAX_RETRIES, 'on': ['HTTP 429', 'HTTP 5xx', 'network error']},
            'breaker': ('a model is stopped for the rest of the run after %d consecutive HTTP 429 or %d consecutive HTTP 403 responses; '
                        'the stop is stored in stopped_v5.json with its UTC time and counts; stops are reported, never hidden. A resume may '
                        'lift a stop older than a stated number of hours (--lift-stops-after-hours) and then only the episodes that were '
                        'recorded as not run because of that stop are queued again; the order and the caps do not change'
                        % (ev.BREAKER_429, ev.BREAKER_403)),
            'daily_limits': 'OpenRouter free models have daily request limits that are NOT checked here (see the breaker).'},
        'spend': {
            'openrouter': {'ceiling_usd': 0.0, 'rule': 'free-tier only: llm_adapter refuses any id that does not end in :free; the length-aware '
                                                       'agent re-checks it'},
            'sarvam': {'hard_cap_inr': float(cap_inr), 'currency': 'INR', 'shared_by': 'all Sarvam models in the run, one ledger',
                       'price_table_inr_per_million_input_output': {k: list(v) for k, v in sa.PRICES_INR_PER_M.items()},
                       'gst_factor': sa.GST_FACTOR,
                       'status': 'PROVISIONAL, prices read 2026-11-23, re-read the pricing page before the run',
                       'rule': ('every call reserves its worst case before it is sent, using the request\'s own max_tokens, so a raised '
                                'cap is reserved at the raised price; unknown billing is counted at the worst case; the run stops when '
                                'a call could pass the cap'),
                       'worked_worst_case': worst_case_sarvam_inr(models, fx, repeats)}},
        'credentials': {'openrouter': 'OPENROUTER_API_KEY from the environment (or injected by the sandbox proxy); never printed, logged or stored',
                        'sarvam': 'SARVAM_API_KEY from the environment; never printed, logged, stored or committed'},
        'tracing': {'tool': 'Langfuse, post-hoc export of each finished episode through tracing_v2.trace_episode',
                    'filter_by_model': 'tag model:<id> and trace name run-s01-episode-<id>',
                    'on_only_if': 'SCW_LANGFUSE=1 and the Langfuse keys and host are set; a tracing failure never costs a finished run',
                    'source_of_truth': 'the private run files, not Langfuse'},
        'comparison_to_run_3': {
            'baseline': RUN3_BASELINE,
            'criteria': {
                'C1_completed_episodes': 'over the five models that also ran in run 3 (50 episodes): more than 40 completed is improved, 40 unchanged, fewer worse',
                'C2_lost_to_output_cap': 'over the same 50 episodes: fewer than 10 is improved, 10 unchanged, more worse; truncated stops are counted and shown separately',
                'C3_final_day_scorecard_refusals': 'episodes with at least one refused read_scorecard on the final day, over the same five models: fewer than 12 is improved, 12 unchanged, more worse',
                'C4_split_decisions': 'pairs (model, fixture) with both repeats complete whose accepted recovery actions differ; REPORTED, no threshold (run 3 was counted by hand)',
                'C5_zero_quantity': 'accepted releases or purchases of quantity below 1 must be exactly 0 on every episode (a hard rule of the world, checked by the independent checker); refused attempts are counted and shown',
                'integrity_gate': 'every scored episode feasible on the independent checker and replay-reproduced, and no observation leak; otherwise the run reports a harness or checker problem, not a scenario result'},
            'claims': 'a pass here says the scenario changes did what they were built to do on these counts; it says nothing about model ability'},
        'no_tuning_rule': ('Prompts, tools and limits are frozen at this commit. They are not tuned to individual failures. A genuine harness '
                           'bug may be fixed and the affected runs rerun, with the fix, the reason and before and after both disclosed, '
                           'under a new plan.'),
        'not_checked_before_the_run': [
            'whether Sarvam accepts the tool-call request shape and a max_tokens of %d, and returns token usage (the check subcommand does this, in a session that has the key)' % lv2.DEFAULT_CEILING_TOKENS,
            'whether a larger output cap fixes the cuts at 4096 tokens (a model that spends the whole cap on hidden reasoning can be cut again; that ends as truncated)',
            'whether reasoning tokens are included in completion_tokens on the Sarvam models',
            'OpenRouter free-model daily limits',
            'whether models read changes-only observations correctly (this is one of the things the run looks at)',
            'training-use terms of every provider: nothing here supports training use'],
        'known_checker_gaps_disclosed': [
            'dynamic_verifier_v7 marks a run with no recorded attempt as observation_malformed and a refused call whose arguments are not a mapping as malformed_event. The harness carries unparsable arguments as {"unparsed_arguments": text} so a correctly refused call is not graded as a violation, and the summary never scores a run with no attempt. The checker is not edited.'],
        'review_status': 'owner review only, not independent practitioner review; every business number is PROVISIONAL, needs practitioner value',
        'harness_sha256': {p: file_hash(p, root) for p in HARNESS_FILES},
        'fixture_sha256': {p: file_hash(p, root) for p in FIXTURE_FILES},
        'git_head_at_generation': git_head or '',
        'generated_at_utc': (now or datetime.now(timezone.utc)).strftime('%Y-%m-%dT%H:%M:%SZ'),
    }
    plan['plan_sha256'] = sha_plan(plan)
    return plan


def check_plan(plan, root=ROOT):
    """Raise PreflightError unless the plan is internally consistent and the frozen files still match its hashes."""
    if not isinstance(plan, dict) or plan.get('schema') != PLAN_SCHEMA:
        raise PreflightError('not an eval19-5 plan')
    try:
        if plan.get('plan_sha256') != sha_plan(plan):
            raise PreflightError('plan hash does not match its content')
        for kind in ('harness_sha256', 'fixture_sha256'):
            for rel, want in plan[kind].items():
                try:
                    got = file_hash(rel, root)
                except OSError:
                    raise PreflightError('missing file named in the plan: %s' % rel) from None
                if got != want:
                    raise PreflightError('file changed after the plan was written: %s' % rel)
        if set(plan['harness_sha256']) != set(HARNESS_FILES) or set(plan['fixture_sha256']) != set(FIXTURE_FILES):
            raise PreflightError('the plan does not hash exactly the files this harness names')
        for m in plan['models']:
            validate_roster({'models': [dict(m, role='actor')]})
    except PreflightError:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise PreflightError('plan is malformed: %s' % type(exc).__name__) from None
    return plan


# --------------------------------------------------------------------------- guard with stop times, rig

def _iso(dt):
    return dt.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class GuardV5(ev.Guard):
    """`eval19.Guard` (request caps, breaker, throttle, ledger, private-marker scan) that also remembers WHEN each model was stopped
    and on what counts. The breaker rule itself is the frozen one."""

    def __init__(self, *a, now=None, **kw):
        super().__init__(*a, **kw)
        self.stop_info = {}
        self._now = now or (lambda: datetime.now(timezone.utc))

    def __call__(self, request):
        before = set(self.stopped)
        out = super().__call__(request)
        for m in set(self.stopped) - before:
            self.stop_info[m] = {'reason': self.stopped[m], 'at_utc': _iso(self._now()), 'consecutive': dict(self.consec.get(m, {}))}
        return out


class Rig:
    """The two routes of one run: a GuardV5 per provider (request caps, breaker with time, throttle, ledger, leak scan) and the one
    Sarvam spend ledger. All counters are rebuilt from disk so a restart cannot exceed any cap."""

    def __init__(self, state, base_transports, *, cap_inr=sa.CAP_INR, sleep=time.sleep, clock=time.monotonic,
                 min_interval=ev.MIN_INTERVAL_SECONDS, private_strings=(), now=None, lift_stops_after_hours=None):
        state = Path(state)
        state.mkdir(parents=True, exist_ok=True)
        self.state = state
        self._now = now or (lambda: datetime.now(timezone.utc))
        self.spend = sa.SarvamSpend(cap_inr, ledger_path=str(state / 'sarvam_spend.jsonl'))
        caps = {'openrouter': OPENROUTER_REQUEST_CAP, 'sarvam': SARVAM_REQUEST_CAP}
        self.guards = {}
        for p in PROVIDERS:
            base = base_transports[p]
            if p == 'sarvam':
                base = sa.SarvamTransport(base, self.spend)
            g = GuardV5(base, total_cap=caps[p], phase_caps={'s01': caps[p], 'probe': caps[p]}, sleep=sleep, clock=clock,
                        min_interval=min_interval, ledger_path=str(state / ('ledger_%s.jsonl' % p)),
                        private_strings=private_strings, now=self._now)
            er3.Rig._rebuild(g, state / ('ledger_%s.jsonl' % p))
            self.guards[p] = g
        self.lifted = []
        stops = _load_json(state / STOPS_FILE, {})
        stops = stops if isinstance(stops, dict) else {}
        for model, info in sorted(stops.items()):
            if lift_stops_after_hours is not None and self._older_than(info, lift_stops_after_hours):
                self.lifted.append(model)
                continue
            for p in PROVIDERS:
                self.guards[p].stopped[model] = info.get('reason', 'stopped') if isinstance(info, dict) else str(info)
                self.guards[p].stop_info[model] = info if isinstance(info, dict) else {'reason': str(info), 'at_utc': None}

    def _older_than(self, info, hours):
        try:
            at = datetime.strptime(info['at_utc'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError):
            return False          # a stop with no readable time is never lifted automatically
        return self._now() - at >= timedelta(hours=hours)

    def stops(self):
        out = {}
        for g in self.guards.values():
            for m, reason in g.stopped.items():
                out[m] = g.stop_info.get(m) or {'reason': reason, 'at_utc': None}
        return out

    def save_stops(self):
        _save_json(self.state / STOPS_FILE, self.stops())


PROVIDER_LOSS_CLASSES = ('rate_limited', 'provider_error')


def lost_to_the_provider(rec):
    """A record of an episode in which the agent never acted because the PROVIDER refused or limited every call (HTTP 429, 403 or
    another provider error). It carries no information about the model, so a lifted stop may run it again."""
    g = rec.get('grade') if isinstance(rec.get('grade'), dict) else {}
    failure = (rec.get('telemetry') or {}).get('failure') if isinstance(rec.get('telemetry'), dict) else None
    return (g.get('status') == 'agent_error' and g.get('valid_actions') == 0 and isinstance(failure, dict)
            and failure.get('error_class') in PROVIDER_LOSS_CLASSES)


def _requeue_if_lifted(path, model, rig):
    """After a stop is lifted, a record that says 'not run: model stopped', or one lost to the provider with no action by the model, is
    MOVED to `<state>/lifted/` (kept, never deleted) so the episode runs again. A model that is still stopped keeps all its records."""
    if any(model in g.stopped for g in rig.guards.values()):
        return False
    rec = _load_json(path, {})
    if not isinstance(rec, dict):
        return False
    if str(rec.get('not_run', '')).startswith('model stopped') or (model in rig.lifted and lost_to_the_provider(rec)):
        keep = Path(rig.state) / 'lifted'
        keep.mkdir(parents=True, exist_ok=True)
        stamp = _iso(rig._now()).replace(':', '')
        path.replace(keep / ('%s.%s' % (stamp, path.name)))
        return True
    return False


def run(plan, state, base_transports, *, keys=None, trace_client=None, cap_inr=None, sleep=time.sleep, clock=time.monotonic,
        min_interval=ev.MIN_INTERVAL_SECONDS, out=print, root=ROOT, limit=None, only_models=None, now=None,
        lift_stops_after_hours=None, length_policy=None):
    """Run the queue of `plan` into `state`. Resumable. `base_transports` maps provider -> transport callable.

    `limit` stops after that many episodes (a smoke run); `only_models` runs only the queue entries of those model ids, in plan order.
    The caps are caps for the whole run: the Sarvam ledger and the request ledgers in `state` are shared by every call of this function."""
    check_plan(plan, root)
    keys = keys or {}
    fx = {f['fixture_id']: f for f in fixtures()}
    cap = float(cap_inr if cap_inr is not None else plan['spend']['sarvam']['hard_cap_inr'])
    if cap > plan['spend']['sarvam']['hard_cap_inr']:
        raise PreflightError('cap above the plan')
    known = {m['id'] for m in plan['models']}
    if only_models is not None and not set(only_models) <= known:
        raise PreflightError('model not in the plan: %r' % sorted(set(only_models) - known))
    rig = Rig(state, base_transports, cap_inr=cap, sleep=sleep, clock=clock, min_interval=min_interval,
              private_strings=list(fx), now=now, lift_stops_after_hours=lift_stops_after_hours)
    _save_json(Path(state) / 'plan_used.json', {'plan_sha256': plan['plan_sha256'], 'run_schema': RUN_SCHEMA})
    done = ran = 0
    for q in plan['queue']:
        model, provider = q['model'], q['provider']
        if only_models is not None and model not in only_models:
            continue
        f = fx[q['fixture_id']]
        path = episode_file(state, q['repeat'], q['fixture_id'], model)
        if path.exists() and not _requeue_if_lifted(path, model, rig):
            continue
        if limit is not None and ran >= limit:
            break
        g = rig.guards[provider]
        g.model, g.phase = model, 's01'
        base = {'repeat': q['repeat'], 'fixture_id': q['fixture_id'], 'model': model, 'provider': provider}
        need = 2 * f['horizon_days']
        if model in g.stopped:
            info = g.stop_info.get(model) or {}
            _save_json(path, dict(base, not_run='model stopped: %s (at %s)' % (g.stopped[model], info.get('at_utc'))))
            continue
        if g.remaining('s01') < need:
            _save_json(path, dict(base, not_run='request allowance exhausted (%d left, %d needed)' % (g.remaining('s01'), need)))
            continue
        if provider == 'sarvam' and (rig.spend.exhausted or rig.spend.spent_inr >= rig.spend.cap_inr):
            _save_json(path, dict(base, not_run='Sarvam stop: %s' % (rig.spend.exhausted or 'cap reached')))
            continue
        before_req, before_inr = g.used_phase.get('s01', 0), rig.spend.spent_inr
        key = keys.get(provider) or 'proxy-injected'
        try:
            raw = ev5.run_s01_episode(f, model, g, provider=provider, cap_inr=cap, length_policy=length_policy, api_key=key,
                                      sleep=sleep, clock=clock)
            grade = ev5.grade_s01(f, raw)
        except Exception as exc:  # noqa: BLE001 - only the class name is kept; a message could carry request data
            _save_json(path, dict(base, not_run='harness error: ' + type(exc).__name__))
            ran += 1
            continue
        label = 'eval19-5/r%d' % q['repeat']
        trace = tracing_v2.trace_episode(raw, grade, trace_client, run_label=label, checker_label=CHECKER_LABEL)
        rec = dict(base, requests_used=g.used_phase.get('s01', 0) - before_req,
                   sarvam_inr_this_episode=round(rig.spend.spent_inr - before_inr, 6) if provider == 'sarvam' else None,
                   manifest_sha256=raw['manifest']['manifest_sha256'], telemetry=raw['telemetry'], grade=grade,
                   transcript=raw['transcript'], observed_count=len(raw['observed']), refused=g.refused,
                   leak_flags=list(g.leak_flags), trace=trace)
        g.refused = None
        _save_json(path, rec)
        rig.save_stops()
        ran += 1
        done += 1
        out('%s r%d %s %s %s feasible=%s req=%d' % (model, q['repeat'], q['fixture_id'], grade['status'],
                                                    'scored' if grade['valid_actions'] else 'no-action', grade['verifier_feasible'],
                                                    rec['requests_used']))
    rig.save_stops()
    summary = {'episodes_run_now': ran, 'sarvam_inr_spent_total': round(rig.spend.spent_inr, 6),
               'requests': {p: g.used_total for p, g in rig.guards.items()}, 'stopped': rig.stops(),
               'stops_lifted_at_start': rig.lifted}
    _save_json(Path(state) / 'progress.json', summary)
    return summary


# --------------------------------------------------------------------------- live check (needs the keys; run in a session that has them)

PING_TOOL = er3.PING_TOOL


def check_models(state, base_transports, models=None, *, keys=None, cap_inr=sa.CAP_INR, sleep=time.sleep, clock=time.monotonic):
    """One small call per model through the real adapter, Guard and (for Sarvam) the shared spend ledger, asking for the RAISED output
    cap so the provider's acceptance of it is tested. Returns a record per model and saves it as `check_v5.json`."""
    keys = keys or {}
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    spend = sa.SarvamSpend(cap_inr, ledger_path=str(state / 'sarvam_spend.jsonl'))
    roster = {m['id']: m for m in load_roster()}
    ids = list(models) if models else list(roster)
    out = {}
    guards = {}
    for p in PROVIDERS:
        base = base_transports[p]
        if p == 'sarvam':
            base = sa.SarvamTransport(base, spend)
        guards[p] = GuardV5(base, total_cap=len(roster) * 2, sleep=sleep, clock=clock, min_interval=ev.MIN_INTERVAL_SECONDS,
                            ledger_path=str(state / ('ledger_check_%s.jsonl' % p)))
    for model in ids:
        m = roster.get(model)
        if m is None:
            out[model] = {'model': model, 'http': 'not_in_roster'}
            continue
        provider = m['provider']
        g = guards[provider]
        g.model, g.phase = model, 'probe'
        key = keys.get(provider) or 'proxy-injected'
        if provider == 'sarvam':
            cfg = sa.SarvamConfig(model, cap_inr=cap_inr, max_output_tokens=256, max_retries=0, timeout_seconds=60.0,
                                  system_prompt='Call the ping tool once.')
        else:
            cfg = la.AdapterConfig(model, max_output_tokens=256, max_retries=0, timeout_seconds=60.0, system_prompt='Call the ping tool once.')
        msgs = [{'role': 'system', 'content': 'Call the ping tool once. Do not reply in prose.'},
                {'role': 'user', 'content': 'Ping now.'}]
        rec = {'model': model, 'provider': provider, 'max_tokens_asked': lv2.DEFAULT_CEILING_TOKENS}
        try:
            res = la.chat_request(cfg, msgs, [PING_TOOL], transport=g, api_key=key, max_retries=0, max_tokens=lv2.DEFAULT_CEILING_TOKENS)
            ch = (res['body'].get('choices') or [{}])[0]
            rec.update(http=200, tool_call=bool((ch.get('message') or {}).get('tool_calls')), finish_reason=ch.get('finish_reason'),
                       usage=la.extract_usage(res['body']))
        except la.AdapterError as exc:
            rec.update(http='error', tool_call=False, error_class=exc.error_class, message=la.redact_text(str(exc), (key,))[:300])
        out[model] = rec
    _save_json(state / 'check_v5.json', {'results': out, 'inr_spent': round(spend.spent_inr, 6)})
    return out
