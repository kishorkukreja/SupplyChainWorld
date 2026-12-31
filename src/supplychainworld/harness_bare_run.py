"""The driver of the Pi bare check run (issue #119): runs the committed queue one step at a time, and stops on anything unclear.

What it does, in order, for every step of `harness_bare_check.build_queue()`:
  * before the first spend, wins a CLAIM: a small file pushed to the remote branch (fast-forward only, never forced). A second container
    that tries to start the same run finds the claim, or loses the push race, and stops. Spend only starts after the claim is pushed;
  * runs the per-model probe first; the probe verdict decides whether the model's ten episodes run (pass), run with the text
    translator (retry_translated, OpenRouter models only), or are skipped (exclude). Nobody is substituted;
  * gives every Sarvam episode only what is left of the run allowance (`RunBudget.from_plan`: the start is the ledger total the plan
    recorded, so a crash and a restart forgive nothing), and refuses to start one when nothing is left or the run's request cap would
    pass;
  * stops the whole run on an integrity problem (a scored episode infeasible, not replayable, leaking, or with a non-positive quantity
    accepted), on more than HARNESS_LOSS_LIMIT harness losses, and pauses it after the first Sarvam model if that model spent more
    than CHECKPOINT_FACTOR times its estimate (resume then needs `ack_checkpoint=True`, given by the owner);
  * after EVERY episode writes its row and the run state, commits them with the ledger and pushes. If the push fails, or the remote's
    claim is no longer ours, the run stops. That bounds what a lost container can lose to one episode;
  * resumes after a crash from the pushed state: a step without a row is run again (any spend it made is in the ledger and counts);
  * at the end applies the rule fixed in the plan (`decide`) to the rows and pushes the result.

It never writes the owner-go file and makes no model call itself: `episode_fn` does, and in a real run that is built by the launch
script from live transports that exist only if every launch check passes. Tests pass fake or stand-in episode functions.
"""
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

from . import harness_bare_check as bc
from . import harness_bare_gate as gate
from . import harness_sarvam_total as sat

CLAIM_REL = 'config/sarvam_run_claim.json'
RUNS_REL = 'evidence/harness-bare-check/runs'
TRANSLATION = 'json_in_text'
LIMIT_WAIT_SECONDS = (300, 900, 1800)        # a rate-limited probe waits this long before each retry; after the last it is "not tested"
PROVIDER_STOP_BREAKER = 2                   # consecutive provider-stopped episodes of one model: the model is set aside (BREAKER, driver level)
STATUSES = ('active', 'paused_checkpoint', 'stopped', 'finished')


class RunStopped(RuntimeError):
    """The run stopped on purpose. `.reason` says why; the state on the remote says where."""

    def __init__(self, reason, detail=''):
        super().__init__('%s%s' % (reason, ': ' + detail if detail else ''))
        self.reason, self.detail = reason, detail


class PushFailed(RunStopped):
    def __init__(self, detail=''):
        super().__init__('push_failed', detail)


class Remote:
    """The git remote the claim, the ledger and the run state are pushed to. Only fast-forward pushes; nothing is forced or rebased."""

    def __init__(self, repo, remote='origin', branch='main', runner=None):
        self.repo, self.remote, self.branch = Path(repo), remote, branch
        self._run = runner or self._git

    def _git(self, *args, check=True):
        try:
            out = subprocess.run(['git', *args], cwd=self.repo, capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            raise PushFailed('git %s could not run (%s)' % (args[0], exc.__class__.__name__)) from exc
        if check and out.returncode != 0:
            raise PushFailed('git %s failed' % args[0])              # only the sub-command: never output that could carry a URL or a token
        return out

    def fetch(self):
        self._run('fetch', self.remote, self.branch)

    def remote_file(self, rel):
        """The file's text on the remote branch, or None if the path is absent there. Any failure to LIST or READ is an error, never 'absent'."""
        self.fetch()
        ref = '%s/%s' % (self.remote, self.branch)
        tree = self._run('ls-tree', ref, '--', rel, check=False)
        if tree.returncode != 0:
            raise RunStopped('remote_unreadable', 'cannot list %s on the remote; not assuming it is absent' % rel)
        if not tree.stdout.strip():
            return None
        out = self._run('show', '%s:%s' % (ref, rel), check=False)
        if out.returncode != 0:
            raise RunStopped('remote_unreadable', 'cannot read %s on the remote; not assuming it is absent' % rel)
        return out.stdout

    def commit_and_push(self, rels, message, verify=()):
        """Commit exactly `rels` on top of the remote's tip and push. This copy must BE the remote tip first (so no unrelated local commit
        or branch is published), a failing commit is an error, and after the push the files in `verify` must read back from the remote
        exactly as they are here. Raises PushFailed."""
        self.fetch()
        ref = '%s/%s' % (self.remote, self.branch)
        head = self._run('rev-parse', 'HEAD').stdout.strip()
        tip = self._run('rev-parse', ref).stdout.strip()
        if not head or head != tip:
            raise PushFailed('this copy is not at the remote tip (the remote moved, or this copy has commits of its own)')
        self._run('add', '--', *rels)
        staged = self._run('diff', '--cached', '--quiet', '--', *rels, check=False)
        if staged.returncode == 1:
            self._run('-c', 'user.name=pi-bare-check', '-c', 'user.email=pi-bare-check@invalid', 'commit', '-q', '-m', message, '--', *rels)
        elif staged.returncode != 0:
            raise PushFailed('git diff could not tell whether there is anything to commit')
        self._run('push', '-q', self.remote, 'HEAD:refs/heads/%s' % self.branch)
        for rel in verify:
            try:
                theirs = self.remote_file(rel)
            except RunStopped as exc:
                raise PushFailed('the pushed file cannot be read back') from exc
            if theirs is None:
                raise PushFailed('the remote does not hold what was just pushed (%s)' % rel)
            remote_blob = self._run('rev-parse', '%s/%s:%s' % (self.remote, self.branch, rel), check=False).stdout.strip()
            local_blob = self._run('hash-object', '--', rel, check=False).stdout.strip()
            if not remote_blob or remote_blob != local_blob:                  # compared as bytes: the same blob, not just the same text
                raise PushFailed('the remote does not hold what was just pushed (%s)' % rel)


def _utc():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def _write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(data)
    os.replace(tmp, path)


def _cost_reported(result):
    """True when a free model's reply carried a non-zero cost. Read from the shim's own accounting first, and from the stop text too, so a
    Pi error that came first cannot hide it."""
    acc = result.get('accounting') if isinstance(result.get('accounting'), dict) else {}
    seen = [str(result.get('stop') or '')] + [str((v or {}).get('stopped') or '') for v in acc.values() if isinstance(v, dict)]
    return any('non-zero cost' in x for x in seen)


def _hard(row):
    z = row.get('zero_quantity_accepted')
    return bool(bc._leaks(row) or z or (row['scored'] and (row['feasible'] is not True or row['replay'] is not True)))


class Run:
    """One run of the plan. `episode_fn(step, budget, translation) -> result` runs one episode (see `harness_bare_episode.run_episode`)
    and may raise `bc.BareCheckError` for a Sarvam step that must not start. `reference_rows` are the eval19-5 rows."""

    def __init__(self, plan, *, repo, remote, episode_fn, reference_rows, ledger_path, row_fn, probe_facts_fn, queue=None, spent_fn=None,
                 resume_run_id=None, ack_checkpoint=False, ack_takeover=False, gate_fn=None, sleep=time.sleep, limit_waits=LIMIT_WAIT_SECONDS):
        if plan.get('plan_sha256') != bc.plan_hash(plan):
            raise RunStopped('plan_hash', 'the plan hash does not match its content')
        self.plan, self.repo, self.remote, self.episode_fn = plan, Path(repo), remote, episode_fn
        self.reference_rows, self.ledger_rel = reference_rows, str(Path(ledger_path).resolve().relative_to(Path(repo).resolve()))
        self.queue = list(queue) if queue is not None else list(plan.get('queue') or bc.build_queue())
        self.spent_fn = spent_fn or (lambda: sat.status()['spent_inr'])
        self.row_fn, self.probe_facts_fn = row_fn, probe_facts_fn
        self.resume_run_id, self.ack_checkpoint, self._gate = resume_run_id, bool(ack_checkpoint), gate_fn
        self.ack_takeover = bool(ack_takeover)
        self._sleep, self.limit_waits = sleep, tuple(limit_waits)
        self.budget = bc.RunBudget.from_plan(plan)
        self.state, self.rows, self.run_dir, self.claimed, self._max_spent = None, [], None, False, 0.0

    # ------------------------------------------------------------------ claim and state
    def _claim_doc(self, status):
        return {'run_id': self.state['run_id'], 'plan_sha256': self.plan['plan_sha256'], 'epoch': self.state['epoch'], 'status': status,
                'updated_utc': _utc()}

    def _read_claim(self):
        text = self.remote.remote_file(CLAIM_REL)
        if text is None:
            return None
        try:
            doc = json.loads(text)
        except ValueError as exc:
            raise RunStopped('claim_unreadable', 'the claim on the remote is not valid JSON; not assuming it is free') from exc
        if not isinstance(doc, dict) or doc.get('status') not in STATUSES:
            raise RunStopped('claim_unreadable', 'the claim on the remote has an unknown shape; not assuming it is free')
        return doc

    def start(self):
        """Pass the gate, win the claim (pushed), and load or create the run state. No spend before this returns."""
        checks = (self._gate or gate.check)()
        if not isinstance(checks, list) or not checks or not all(isinstance(c, dict) and c.get('ok') is True for c in checks):
            raise RunStopped('gate', 'the launch checks do not all hold')
        self.remote.fetch()
        claim = self._read_claim()
        if claim and claim['plan_sha256'] == self.plan['plan_sha256'] and claim['status'] in ('finished', 'stopped'):
            raise RunStopped('already_%s' % claim['status'], 'this plan\'s run is %s; another run needs the owner and a new plan' % claim['status'])
        if self.resume_run_id is None:
            if claim and claim['status'] in ('active', 'paused_checkpoint'):
                raise RunStopped('claimed', 'another run holds the claim (run %s, epoch %s); resume it by name or wait' % (claim['run_id'], claim['epoch']))
            run_id, epoch = uuid.uuid4().hex[:12], 1
        else:
            if not claim or claim['run_id'] != self.resume_run_id or claim['plan_sha256'] != self.plan['plan_sha256']:
                raise RunStopped('resume_mismatch', 'the claim on the remote is not this run of this plan')
            if claim['status'] not in ('active', 'paused_checkpoint'):
                raise RunStopped('resume_mismatch', 'the claim says the run is %s' % claim['status'])
            if claim['status'] == 'active' and not self.ack_takeover:
                raise RunStopped('takeover_unacknowledged', 'the claim is active: the container holding it may still be running. Resuming needs the '
                                 'owner\'s statement that it is gone (--takeover), because it can still finish an episode that spends')
            if claim['status'] == 'paused_checkpoint' and not self.ack_checkpoint:
                raise RunStopped('checkpoint_unacknowledged', 'the run paused at the checkpoint; resuming needs the owner\'s decision')
            run_id, epoch = claim['run_id'], claim['epoch'] + 1
        self.run_dir = self.repo / RUNS_REL / run_id
        self.state = {'run_id': run_id, 'epoch': epoch, 'plan_sha256': self.plan['plan_sha256'], 'status': 'active', 'excluded': {},
                      'translated_models': [], 'checkpoint_done': False, 'model_start_spent': {}, 'provider_stops': {}, 'harness_losses': 0}
        self.rows = []
        if self.resume_run_id is not None:
            text = self.remote.remote_file('%s/%s/state.json' % (RUNS_REL, run_id))
            rows = self.remote.remote_file('%s/%s/rows.jsonl' % (RUNS_REL, run_id))
            if text is None or rows is None:
                raise RunStopped('resume_mismatch', 'the run state is not on the remote')
            old = json.loads(text)
            self.state.update({k: old[k] for k in ('excluded', 'translated_models', 'checkpoint_done', 'model_start_spent', 'provider_stops',
                                                   'harness_losses') if k in old})
            self.rows = [json.loads(x) for x in rows.splitlines() if x.strip()]
            self.state['checkpoint_done'] = self.state['checkpoint_done'] or (self.ack_checkpoint and claim['status'] == 'paused_checkpoint')
            self.budget.sarvam_requests = sum(r.get('requests', 0) for r in self.rows if r['provider'] == 'sarvam')
        self._persist('active', 'claim run %s epoch %d' % (run_id, epoch))      # the claim push: spend may start only after this succeeds
        return run_id

    def _persist(self, status, message):
        """Write the state, rows and claim, commit them with the ledger and push. A failed push raises PushFailed and the run stops: the
        spend since the last good push is then only on this disk. The remote claim must still be ours."""
        self.state['status'] = status
        _write(self.run_dir / 'state.json', json.dumps(self.state, indent=1, sort_keys=True) + '\n')
        _write(self.run_dir / 'rows.jsonl', ''.join(json.dumps(r, sort_keys=True) + '\n' for r in self.rows))
        _write(self.repo / CLAIM_REL, json.dumps(self._claim_doc(status), indent=1, sort_keys=True) + '\n')
        if self.claimed:
            claim = self._read_claim()
            if claim is None or claim['run_id'] != self.state['run_id'] or claim['epoch'] != self.state['epoch']:
                raise RunStopped('claim_lost', 'the claim on the remote is no longer ours')
        theirs = self.remote.remote_file(self.ledger_rel)
        mine = (self.repo / self.ledger_rel).read_text().splitlines()
        if theirs is None or mine[:len(theirs.splitlines())] != theirs.splitlines():
            raise RunStopped('ledger', 'the ledger here is not an extension of the remote one (it was lowered or rewritten); not pushing it')
        files = [self.run_dir / n for n in ('state.json', 'rows.jsonl', 'result.json') if (self.run_dir / n).exists()]
        rels = [CLAIM_REL, self.ledger_rel] + [str(f.relative_to(self.repo)) for f in files]       # exactly these files; nothing else in the directory
        verify = [CLAIM_REL, self.ledger_rel, str((self.run_dir / 'state.json').relative_to(self.repo)),
                  str((self.run_dir / 'rows.jsonl').relative_to(self.repo))]
        self.remote.commit_and_push(rels, 'Pi bare check run %s: %s' % (self.state['run_id'], message), verify=verify)
        self.claimed = True

    # ------------------------------------------------------------------ the loop
    def run(self):
        run_id = self.start()
        done = {(r['model'], r['fixture_id'], r['repeat'], r['kind']) for r in self.rows}
        try:
            for step in self.queue:
                key = (step['model'], step['fixture_id'], step['repeat'], step['kind'])
                if step['model'] in self.state['excluded']:
                    continue
                if key in done:
                    self._maybe_checkpoint(step)                        # a crash between a model's last push and its checkpoint must not skip it
                    continue
                self._step(step)
                done.add(key)
                self._maybe_checkpoint(step)
            return self._finish()
        except RunStopped as exc:
            if exc.reason not in ('push_failed', 'claim_lost'):                 # a failed push cannot be pushed again
                self._stop(exc)
            raise
        except BaseException:                                                   # anything else, an interrupt too: save what was spent, leave it resumable
            try:
                self._persist('active', 'interrupted by an unexpected error')
            except RunStopped:
                pass
            raise

    def _stop(self, exc):
        status = 'paused_checkpoint' if exc.reason == 'checkpoint' else 'stopped'
        self.state['stop'] = {'reason': exc.reason, 'detail': exc.detail}
        try:
            self._persist(status, 'stop: %s' % exc.reason)
        except RunStopped:
            pass

    def _spent(self):
        v = self.spent_fn()
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v or v < 0 or v == float('inf'):
            raise RunStopped('ledger', 'the ledger total cannot be read; not assuming zero')
        if v < self._max_spent:
            raise RunStopped('ledger', 'the ledger total went down during the run; not forgiving spend')
        self._max_spent = v
        return v

    def _step(self, step):
        provider, model = step['provider'], step['model']
        if model not in {m['id'] for m in self.plan['models']} or provider not in {m['provider'] for m in self.plan['models'] if m['id'] == model}:
            raise RunStopped('not_started', '%s on %s is not one of the models of this plan' % (model, provider))
        if model not in self.state['model_start_spent']:
            self.state['model_start_spent'][model] = self._spent()
        translation = TRANSLATION if model in self.state['translated_models'] else None
        try:
            result = self.episode_fn(step, self.budget, translation)
        except bc.BareCheckError as exc:
            raise RunStopped('not_started', str(exc)) from exc
        if step['kind'] == 'probe':
            self._probe(step, result, translation)
        else:
            self._episode(step, result)
        if provider == 'sarvam':
            try:                                                        # (run_episode counts the Sarvam requests itself; not counted twice here)
                self.budget.used(self._spent())                         # the ledger went down or cannot be read: the run stops
            except bc.BareCheckError as exc:
                raise RunStopped('ledger', str(exc)) from exc

    def _record(self, step, result, extra):
        row = {'kind': step['kind'], 'model': step['model'], 'provider': step['provider'], 'fixture_id': step['fixture_id'],
               'repeat': step['repeat'], 'stop': result.get('stop'), 'requests': result.get('requests', 0),
               'inr': result.get('inr_this_episode', 0.0), 'utc': _utc(),
               'request_log': result.get('request_log') if isinstance(result.get('request_log'), list) else None}
        row.update(extra)
        return row

    def _cost_stop(self, result, model):
        if _cost_reported(result):
            self._persist('stopped', 'a free model reported a cost')
            raise RunStopped('openrouter_cost', '%s reported a non-zero cost; the USD ceiling is 0, so the whole run stops' % model)

    def _probe(self, step, result, translation):
        """A probe is one or two episodes. Its rows and the model's translator setting are added together, after the last of them, so a
        crash between the two probes repeats both."""
        model = step['model']
        self._cost_stop(result, model)
        facts = self.probe_facts_fn(result)
        verdict, reasons = bc.probe_verdict(facts, step['provider'])
        rows = [self._record(step, result, {'probe_facts': facts, 'verdict': verdict, 'reasons': reasons, 'translation': translation})]
        for attempt, wait in enumerate(self.limit_waits, 1):          # a rate limit says nothing about the model: wait, then probe again
            if verdict != 'not_tested':
                break
            self._persist('active', 'probe %s rate-limited; waiting %d s before try %d' % (model, wait, attempt + 1))
            self._sleep(wait)
            result = self.episode_fn(step, self.budget, translation)
            self._cost_stop(result, model)
            facts = self.probe_facts_fn(result)
            verdict, reasons = bc.probe_verdict(facts, step['provider'])
            rows.append(self._record(step, result, {'probe_facts': facts, 'verdict': verdict, 'reasons': reasons, 'translation': translation,
                                                    'attempt': attempt + 1, 'waited_s': wait}))
        translated = False
        if verdict == 'retry_translated' and translation is None:
            retry = {'kind': 'probe', 'model': model, 'provider': step['provider'], 'fixture_id': step['fixture_id'], 'repeat': 0}
            result = self.episode_fn(retry, self.budget, TRANSLATION)
            self._cost_stop(result, model)
            facts = self.probe_facts_fn(result)
            verdict, reasons = bc.probe_verdict(facts, step['provider'])
            rows.append(self._record(retry, result, {'probe_facts': facts, 'verdict': verdict, 'reasons': reasons, 'translation': TRANSLATION,
                                                     'second_probe': True}))
            translated = verdict == 'pass'
        self.rows.extend(rows)
        if translated:
            self.state['translated_models'].append(model)
        if verdict != 'pass':
            self.state['excluded'][model] = {'verdict': verdict, 'reasons': reasons}
        self._persist('active', 'probe %s: %s' % (model, verdict))

    def _episode(self, step, result):
        row = self.row_fn(result, step['repeat'])
        self.rows.append(self._record(step, result, {'row': row}))
        model = step['model']
        if row.get('harness_loss'):
            self.state['harness_losses'] += 1
        stops = self.state['provider_stops']
        stops[model] = stops.get(model, 0) + 1 if row.get('provider_loss') else 0
        self._cost_stop(result, model)
        if _hard(row):
            self._persist('stopped', 'integrity stop on %s %s' % (model, step['fixture_id']))
            raise RunStopped('integrity', '%s on %s repeat %d is infeasible, not replayable, leaking, or accepted a non-positive quantity'
                             % (model, step['fixture_id'], step['repeat']))
        if self.state['harness_losses'] > bc.HARNESS_LOSS_LIMIT:
            self._persist('stopped', 'harness losses over the limit')
            raise RunStopped('harness_losses', '%d episodes lost to the harness (limit %d)' % (self.state['harness_losses'], bc.HARNESS_LOSS_LIMIT))
        if stops[model] >= PROVIDER_STOP_BREAKER:
            limited = bool(row.get('provider_limited'))
            self.state['excluded'][model] = {'verdict': 'not_tested' if limited else 'provider_breaker',
                                             'reasons': ['%d episodes in a row %s' % (stops[model], 'rate-limited by the provider (not tested)' if limited
                                                                                      else 'stopped by the provider')]}
        self._persist('active', 'episode %s %s repeat %d' % (model, step['fixture_id'], step['repeat']))

    def _maybe_checkpoint(self, step):
        """After the first Sarvam model's last step: pause when it spent more than CHECKPOINT_FACTOR x its estimate."""
        if self.state['checkpoint_done'] or step['provider'] != 'sarvam':
            return
        mine = [s for s in self.queue if s['model'] == step['model']]
        if step is not mine[-1]:
            return
        est = self.plan['estimate']['per_model'][step['model']]
        spent = self._spent() - self.state['model_start_spent'][step['model']]
        self.state['checkpoint_done'] = True
        if not bc.checkpoint_ok(spent, est['inr_probe_est'] + est['inr_full_set_est']):
            self.state['checkpoint'] = {'model': step['model'], 'spent_inr': round(spent, 4), 'estimate_inr': est['inr_probe_est'] + est['inr_full_set_est']}
            raise RunStopped('checkpoint', '%s spent INR %.2f against an estimate of INR %.2f (limit %.1fx)'
                             % (step['model'], spent, est['inr_probe_est'] + est['inr_full_set_est'], bc.CHECKPOINT_FACTOR))

    def _finish(self):
        passed = [m['id'] for m in (self.plan.get('models') or bc.MODELS) if m['id'] not in self.state['excluded']]
        pi_rows = [r['row'] for r in self.rows if r['kind'] == 'episode' and r['model'] in passed]
        result = bc.decide(self.reference_rows, pi_rows, models=passed) if pi_rows else {'verdict': 'incomplete', 'reasons': ['no episodes ran']}
        self.state['result'] = {'verdict': result['verdict'], 'reasons': result.get('reasons', []), 'models': passed,
                                'excluded': self.state['excluded'], 'not_tested': sorted(m for m, v in self.state['excluded'].items() if v.get('verdict') == 'not_tested'),
                                'spent_inr_this_run': round(self._spent() - self.budget.spent_at_start, 4)}
        _write(self.run_dir / 'result.json', json.dumps(dict(result, run_id=self.state['run_id'], plan_sha256=self.plan['plan_sha256']),
                                                         indent=1, sort_keys=True) + '\n')
        self._persist('finished', 'finished: %s' % result['verdict'])
        return result
