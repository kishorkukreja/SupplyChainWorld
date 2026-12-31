"""The stage 4 pilot: arms, queue, plan, driver and summary (issue #60, design doc 5.1, 5.3, 5.6 and docs/harness-stage4.md).

Question: does the manager, the plan or the skills change what a model does on S01, compared with Pi bare, and is any change from the
manager's cadence or from our own wording and hints? Five arms, same world, checker and fixtures. A small pilot, not a benchmark: it
reports differences as counts and means beside each other and gives no verdict. It says nothing about model ability or about training value.

This file holds the rules (pure, no model call, no network, no key) and `PilotRun`, which reuses the committed driver
`harness_bare_run.Run` for the claim, the per-episode push, the resume, the probe and the stops. What it adds: the arm in every step and row,
its own cap of INR `PILOT_CAP_INR` on what the run may spend (the committed total ledger still holds the INR 10000 across all runs), and
a descriptive summary in place of the bare-check verdict.

All business numbers are PROVISIONAL, needs practitioner value. Review so far is owner review only.
"""
import json
import math

from . import harness_bare_check as bc
from . import harness_bare_run as hbr

SCHEMA = 'harness-pilot-plan-1'
PILOT_CAP_INR = 100.0                      # the standing yes covers a run expected to cost under INR 100; the run stops itself at this much
MANAGED_REQUESTS_PER_DAY = 16              # a decision costs at least two requests (the call and "done"); the bare arm keeps 6 per day
PLAN_EXTRA_REQUESTS = 6                    # plan and replans, per episode
COST_FACTOR_MANAGED = 3.5                  # ASSUMPTION, to be measured: a managed episode costs this many times a bare one (more requests, more prompt)
FIXTURES_ALL = ('s07-sudden-5d', 's07-warned-delayed-10d', 's07-multitier-cancel-10d')
PROBE_FIXTURE = bc.PROBE_FIXTURE

# arm -> what it is. `stage4` are the switches handed to harness_manager; `decisions` is the decision list file name under harness/pi/manager.
ARMS = {
    'bare': {'stage4': {}, 'decisions': None, 'what': 'Pi bare (the baseline, the same path as the earlier bare runs)'},
    'mgr_neutral': {'stage4': {'manager': 'on'}, 'decisions': 'decisions_s01_neutral.json',
                    'what': 'manager with the control list: same cadence, generic wording, no facts, no skills'},
    'mgr_s01': {'stage4': {'manager': 'on'}, 'decisions': 'decisions_s01.json', 'what': 'manager with the S01 decision list'},
    'mgr_s01_plan': {'stage4': {'manager': 'on', 'plan': 'start_only'}, 'decisions': 'decisions_s01.json', 'what': 'S01 list plus a start plan'},
    'mgr_s01_skills': {'stage4': {'manager': 'on', 'skills': 'on'}, 'decisions': 'decisions_s01.json', 'what': 'S01 list plus the skill notes'},
}
ARM_ORDER = tuple(ARMS)
# the comparisons the plan commits to before any result exists: (arm, against, what the difference shows)
COMPARISONS = (('mgr_neutral', 'bare', 'asking one thing at a time, with no domain wording'),
               ('mgr_s01', 'mgr_neutral', 'the domain wording of the list'),
               ('mgr_s01_plan', 'mgr_s01', 'the plan'),
               ('mgr_s01_skills', 'mgr_s01', 'the skills as written'))
# model -> cells. Sarvam is paid: fewer cells. The free model gets repeats.
PILOT_MODELS = (
    {'id': 'glm5.3-flash', 'provider': 'sarvam', 'label': 'GLM 5.3 flash', 'fixtures': ('s07-sudden-5d', 's07-multitier-cancel-10d'), 'repeats': 1},
    {'id': 'nvidia/nemotron-3-ultra-550b-a55b:free', 'provider': 'openrouter', 'label': 'Nemotron 3 Ultra', 'fixtures': FIXTURES_ALL, 'repeats': 2},
)
# measured INR per bare episode in committed run 3ed5391d2b8b (glm5.3-flash: 25.22 over 10 episodes, probe 1.91)
BARE_INR_PER_EPISODE = {'glm5.3-flash': 2.522}
PROBE_INR = {'glm5.3-flash': 1.91}


class PilotError(ValueError):
    pass


def managed_request_cap(fixture_id, plan_on):
    return MANAGED_REQUESTS_PER_DAY * bc.HORIZON_DAYS[fixture_id] + (PLAN_EXTRA_REQUESTS if plan_on else 0)


def build_queue(models=PILOT_MODELS):
    """Per model: the probe (the bare arm on the probe fixture, repeat 0), then repeat by repeat, fixture by fixture, every arm in ARM_ORDER.
    Models run in order, one episode at a time. The arm runs inside one fixture and repeat so that a stop leaves comparable cells."""
    queue = []
    for m in models:
        queue.append({'kind': 'probe', 'model': m['id'], 'provider': m['provider'], 'fixture_id': PROBE_FIXTURE, 'repeat': 0, 'arm': 'bare'})
        for r in range(1, m['repeats'] + 1):
            for f in m['fixtures']:
                for a in ARM_ORDER:
                    queue.append({'kind': 'episode', 'model': m['id'], 'provider': m['provider'], 'fixture_id': f, 'repeat': r, 'arm': a})
    return queue


def estimate(models=PILOT_MODELS):
    """Expected Sarvam INR per model and in all, from measured bare costs and the stated factor. An estimate, not a promise: the checkpoint
    pauses the run if the first Sarvam model spends more than 1.5 times it."""
    per, total = {}, 0.0
    for m in models:
        if m['provider'] != 'sarvam':
            per[m['id']] = {'inr_probe_est': 0.0, 'inr_full_set_est': 0.0, 'episodes': m['repeats'] * len(m['fixtures']) * len(ARM_ORDER)}
            continue
        bare = BARE_INR_PER_EPISODE[m['id']]
        full = 0.0
        for a in ARM_ORDER:
            full += m['repeats'] * len(m['fixtures']) * bare * (1.0 if a == 'bare' else COST_FACTOR_MANAGED)
        per[m['id']] = {'inr_probe_est': PROBE_INR[m['id']], 'inr_full_set_est': round(full, 2), 'episodes': m['repeats'] * len(m['fixtures']) * len(ARM_ORDER)}
        total += PROBE_INR[m['id']] + full
    return {'per_model': per, 'expected_sarvam_inr': round(total, 2), 'cost_factor_managed': COST_FACTOR_MANAGED,
            'basis': 'bare INR per episode measured in committed run 3ed5391d2b8b; the managed factor is an assumption'}


def build_plan(*, pilot_bound, ledger_total_at_plan_inr, rule_files_sha256, price_table_sha256, reference_sha256, dry_run_sha256, configs,
               models=PILOT_MODELS):
    """The machine-readable pilot plan. `pilot_bound` maps file path to sha256 for the decision lists, skills and code the arms use; `configs` maps arm
    to its configuration hash. Same hash rule and same spend fields as the bare-check plan, so the committed driver and the launch gate read it."""
    est = estimate(models)
    if est['expected_sarvam_inr'] >= PILOT_CAP_INR:
        raise PilotError('the expected Sarvam spend INR %.2f is not under the INR %.0f of the standing yes' % (est['expected_sarvam_inr'], PILOT_CAP_INR))
    queue = build_queue(models)
    allowance = bc.allowance_for(ledger_total_at_plan_inr)
    plan = {
        'schema': SCHEMA,
        'status': 'PLAN. Commit this file on its own before any model call. Merging the plan does not start the run.',
        'review_status': 'owner review only, not independent practitioner review; every business number is PROVISIONAL, needs practitioner value',
        'purpose': 'Pilot of the stage 4 parts (manager, plan, skills) against Pi bare on S01, with a control list that keeps the manager cadence but '
                   'drops our wording and hints. A screen for large effects, not a benchmark and not a verdict; no claim about model ability or training value.',
        'models': [{k: m[k] for k in ('id', 'provider', 'label')} for m in models],
        'cells': {m['id']: {'fixtures': list(m['fixtures']), 'repeats': m['repeats']} for m in models},
        'arms': {a: {'what': v['what'], 'stage4': v['stage4'], 'decisions': v['decisions'], 'config_sha256': configs.get(a)} for a, v in ARMS.items()},
        'arm_order': list(ARM_ORDER), 'comparisons': [list(c) for c in COMPARISONS],
        'probe_fixture': PROBE_FIXTURE, 'queue_length': len(queue), 'queue': queue,
        'per_episode_request_cap': {'bare': {f: bc.episode_request_cap(f) for f in bc.FIXTURES},
                                    'managed': {f: managed_request_cap(f, True) for f in bc.FIXTURES}},
        'stops': {'provider_request_cap': bc.PROVIDER_REQUEST_CAP, 'breaker': bc.BREAKER, 'episode_stops': list(bc.EPISODE_STOPS),
                  'pilot_cap_inr': PILOT_CAP_INR,
                  'checkpoint': 'after the first Sarvam model finishes, if its spend is above %.1f x its estimate the run pauses and the owner decides' % bc.CHECKPOINT_FACTOR,
                  'integrity': 'the first scored episode the checker finds infeasible, not replayable or leaking stops the whole run',
                  'harness_loss_limit': bc.HARNESS_LOSS_LIMIT},
        'spend': {'currency': 'INR', 'rule': 'the INR 10000 total across all runs, committed ledger config/sarvam_total_ledger.jsonl',
                  'expected_sarvam_inr': est['expected_sarvam_inr'], 'allowance_inr': allowance, 'ledger_total_at_plan_inr': ledger_total_at_plan_inr,
                  'pilot_cap_inr': PILOT_CAP_INR,
                  'run_cap': 'the run stops itself when it has spent INR %.0f (the standing yes covers runs expected to cost under that); allowance_inr is '
                             'what was left of the INR 10000 total when the plan was made' % PILOT_CAP_INR,
                  'openrouter': 'free-tier models only, USD 0 ceiling, through the existing adapter'},
        'reporting': {'kind': 'descriptive', 'verdict': None,
                      'note': 'per arm and model: completed episodes, invalid actions, mean net cost, unit-days late and OTIF orders met, plus the paired '
                              'difference for each committed comparison. Too few cells for a test; differences are shown, not declared.'},
        'estimate': est,
        'inputs': {'eval19_5_reference_sha256': reference_sha256, 'dry_run_sha256': dry_run_sha256},
        'bound': {'rule_files_sha256': dict(rule_files_sha256), 'price_table_sha256': price_table_sha256, 'pilot_files_sha256': dict(pilot_bound)},
    }
    plan['plan_sha256'] = bc.plan_hash(plan)
    return plan


# ---- the summary: descriptive, never a verdict
METRICS = (('net_cost', 'lower'), ('unit_days_late', 'lower'), ('otif_orders_met', 'higher'))


def _mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)]
    return round(sum(xs) / len(xs), 4) if xs else None


def episode_rows(rows):
    return [r for r in rows if r.get('kind') == 'episode' and isinstance(r.get('row'), dict) and r.get('arm') in ARMS]


def summarize(rows, comparisons=COMPARISONS):
    """Per (model, arm): episodes, completed, scored, invalid actions, manager counts, mean metrics. Then for each committed comparison the mean paired
    difference over the cells (model, fixture, repeat) where both arms were scored. No test and no verdict: the sample is a pilot."""
    eps = episode_rows(rows)
    cells = {}
    for r in eps:
        cells.setdefault((r['model'], r['arm']), []).append(r)
    per = {}
    for (model, arm), rs in sorted(cells.items()):
        body = {'episodes': len(rs), 'completed': sum(1 for r in rs if r['row'].get('completed')), 'scored': sum(1 for r in rs if r['row'].get('scored')),
                'invalid_actions': sum(r['row'].get('invalid_actions') or 0 for r in rs), 'requests': sum(r.get('requests') or 0 for r in rs),
                'inr': round(sum(r.get('inr') or 0.0 for r in rs), 4)}
        for m, _ in METRICS:
            body['mean_' + m] = _mean([(r['row'].get('metrics') or {}).get(m) for r in rs if r['row'].get('scored')])
        mg = [r.get('manager') for r in rs if isinstance(r.get('manager'), dict)]
        if mg:
            body['off_decision_calls'] = sum(x.get('off_decision_calls') or 0 for x in mg)
            body['no_call_decisions'] = sum(x.get('no_call_decisions') or 0 for x in mg)
            body['manager_stops'] = {}
            for x in mg:
                body['manager_stops'][str(x.get('stop'))] = body['manager_stops'].get(str(x.get('stop')), 0) + 1
        per.setdefault(model, {})[arm] = body
    paired = []
    for arm, against, what in comparisons:
        for model in sorted({r['model'] for r in eps}):
            key = lambda r: (r['fixture_id'], r['repeat'])
            a = {key(r): r for r in eps if r['model'] == model and r['arm'] == arm and r['row'].get('scored')}
            b = {key(r): r for r in eps if r['model'] == model and r['arm'] == against and r['row'].get('scored')}
            common = sorted(set(a) & set(b))
            entry = {'model': model, 'arm': arm, 'against': against, 'shows': what, 'cells': len(common)}
            for m, better in METRICS:
                d = [(a[c]['row']['metrics'] or {}).get(m) - (b[c]['row']['metrics'] or {}).get(m) for c in common
                     if isinstance((a[c]['row']['metrics'] or {}).get(m), (int, float)) and isinstance((b[c]['row']['metrics'] or {}).get(m), (int, float))]
                entry['mean_diff_' + m] = _mean(d)
                entry['better_is_' + m] = better
            paired.append(entry)
    return {'kind': 'descriptive', 'verdict': None, 'per_model_arm': per, 'paired': paired,
            'note': 'a pilot: a handful of cells per model. Differences are shown, not declared. Nothing here is a claim about model ability.'}


# ---- the driver
class PilotRun(hbr.Run):
    """`harness_bare_run.Run` with the arm in every step and row, a cap on what this run spends, and a descriptive result."""

    def __init__(self, plan, *, cap_inr=None, **kw):
        if plan.get('schema') != SCHEMA:
            raise hbr.RunStopped('plan_schema', 'not a pilot plan')
        super().__init__(plan, **kw)
        self.cap_inr = float(cap_inr if cap_inr is not None else (plan.get('spend') or {}).get('pilot_cap_inr') or PILOT_CAP_INR)

    @staticmethod
    def _key(step):
        return (step['model'], step['fixture_id'], step['repeat'], step['kind'], step.get('arm'))

    def run(self):
        run_id = self.start()
        done = {self._key(r) for r in self.rows}
        try:
            for step in self.queue:
                if step['model'] in self.state['excluded']:
                    continue
                if self._key(step) in done:
                    self._maybe_checkpoint(step)
                    continue
                self._step(step)
                done.add(self._key(step))
                self._maybe_checkpoint(step)
            return self._finish()
        except hbr.RunStopped as exc:
            if exc.reason not in ('push_failed', 'claim_lost'):
                self._stop(exc)
            raise
        except BaseException:
            try:
                self._persist('active', 'interrupted by an unexpected error')
            except hbr.RunStopped:
                pass
            raise

    def _step(self, step):
        spent = self._spent() - self.budget.spent_at_start
        if spent >= self.cap_inr:
            raise hbr.RunStopped('pilot_cap', 'this run has spent INR %.2f, the pilot cap is INR %.0f' % (spent, self.cap_inr))
        super()._step(step)

    def _record(self, step, result, extra):
        row = super()._record(step, result, extra)
        row['arm'] = step.get('arm')
        if isinstance(result.get('manager'), dict):
            row['manager'] = result['manager']
        return row

    def _finish(self):
        summary = summarize(self.rows)
        passed = [m['id'] for m in self.plan['models'] if m['id'] not in self.state['excluded']]
        self.state['result'] = {'verdict': None, 'kind': 'descriptive', 'models': passed, 'excluded': self.state['excluded'],
                                'spent_inr_this_run': round(self._spent() - self.budget.spent_at_start, 4)}
        hbr._write(self.run_dir / 'result.json', json.dumps(dict(summary, run_id=self.state['run_id'], plan_sha256=self.plan['plan_sha256'],
                                                                 models=passed, excluded=self.state['excluded']), indent=1, sort_keys=True) + '\n')
        self._persist('finished', 'finished: pilot summary')
        return {'verdict': 'descriptive', 'summary': summary}
