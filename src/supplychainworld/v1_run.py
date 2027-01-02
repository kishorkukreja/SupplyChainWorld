"""The run driver for the v1 plans: `harness_pilot.PilotRun` (claim, per-episode push, safe resume, probe, stops, ledger) with three arms and its own stop.

What it keeps from the old driver is all of its protections: the launch gate before the first request, the owner's go tied to the exact plan hash, the
project-wide Sarvam ledger with its INR 10000 cap, the claim and resume, the one-run-at-a-time lock, the per-episode push. What it adds: the arm table of the v1
plan, a run stop of its own (the trial stops at INR 40 and reports), a before-every-episode check that the v1 files are unchanged, and the v1 result
(descriptive for a trial, the fixed decision rules for the full test). `run` is PilotRun's; a later change to it must be mirrored."""
import json

from . import harness_bare_check as bc
from . import harness_bare_run as hbr
from . import harness_pilot as hp
from . import v1_analysis as va
from . import v1_plan as vp


class V1Run(hp.PilotRun):
    def __init__(self, plan, step_check=None, **kw):
        if plan.get('schema') != vp.SCHEMA:
            raise hbr.RunStopped('plan_schema', 'not a v1 plan')
        self._step_check = step_check
        hbr.Run.__init__(self, plan, **kw)
        stops = plan.get('stops') or {}
        if isinstance(stops.get('run_stop_inr'), (int, float)) and not isinstance(stops['run_stop_inr'], bool) and stops['run_stop_inr'] > 0:
            # the run's own stop, below the project allowance: each episode is given only what is left of it, and an episode that cannot start is a stop, not a guess
            self.budget = bc.RunBudget(float(stops['run_stop_inr']), plan['spend']['ledger_total_at_plan_inr'])
        cap = stops.get('provider_request_cap')
        if isinstance(cap, int) and not isinstance(cap, bool) and cap > 0:
            self.budget.request_cap = cap

    def _record(self, step, result, extra):
        row = super()._record(step, result, extra)
        if step['kind'] == 'probe' and 'row' not in row:          # a probe is a real game: the trial's one basic game is its probe
            try:
                row['row'] = self.row_fn(result, step['repeat'])
            except Exception:  # noqa: BLE001 - a probe that could not be graded has no row, and is shown as such
                row['row'] = None
        row['request_bytes_total'] = sum(result.get('request_bytes') or [])
        for k in ('advisor_requests', 'advisor_answered', 'advisor_inr', 'model_request_cap', 'shim_request_cap', 'seconds', 'accounting'):
            if k in result:
                row[k] = result[k]
        return row

    def _finish(self):
        kind = self.plan.get('kind')
        summary = {'kind': kind, 'per_model_arm': va.describe(self.rows, self.plan)}
        if kind == 'full':
            summary['decision'] = va.decide(self.rows, self.plan)
        passed = [m['id'] for m in self.plan['models'] if m['id'] not in self.state['excluded']]
        self.state['result'] = {'verdict': None, 'kind': 'descriptive' if kind in vp.TRIALS else 'v1', 'models': passed, 'excluded': self.state['excluded'],
                                'spent_inr_this_run': round(self._spent() - self.budget.spent_at_start, 4)}
        hbr._write(self.run_dir / 'result.json', json.dumps(dict(summary, run_id=self.state['run_id'], plan_sha256=self.plan['plan_sha256'], models=passed,
                                                                 excluded=self.state['excluded']), indent=1, sort_keys=True, default=str) + '\n')
        self._persist('finished', 'finished: v1 result')
        return {'verdict': 'descriptive' if kind in vp.TRIALS else (summary.get('decision') or {}).get('comparisons', [{}])[0].get('delivery'), 'summary': summary}
