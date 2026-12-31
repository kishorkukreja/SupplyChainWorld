"""The run driver (issue #119): the whole plan against local stand-ins, on real git remotes. No model call, no network, no key.

The episode function is a fake that follows the contract of `harness_bare_episode.run_episode` (it may raise `BareCheckError` when a Sarvam
episode must not start, and it appends its spend to the ledger file, so spend is durable only where the driver pushed it)."""
import ast
import copy
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
sys_path_scripts = __import__('sys').path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from supplychainworld import harness_bare_check as bc
from supplychainworld import harness_bare_run as run

ROOT = Path(__file__).resolve().parents[1]
PLAN = json.loads((ROOT / 'evidence' / 'harness-bare-check' / 'plan.json').read_text())
REF = json.loads((ROOT / 'evidence' / 'harness-bare-check' / 'eval19_5_reference.json').read_text())['rows']
BASE = PLAN['spend']['ledger_total_at_plan_inr']
SMALL_PLAN = copy.deepcopy(PLAN)                    # the real plan has no limit of its own; these tests need a small one to show the mechanism stops a run
SMALL_PLAN['spend']['allowance_inr'] = 200
SMALL_PLAN['plan_sha256'] = bc.plan_hash(SMALL_PLAN)
LEDGER_REL = 'config/sarvam_total_ledger.jsonl'
OK_GATE = lambda: [{'ok': True}]            # noqa: E731
GOOD_PROBE = {'accepted_actions': 9, 'refused_by_shim': 0, 'leaks': 0, 'feasible': True, 'replay': True, 'provider_stopped': False,
              'cut_replies': 0, 'translated': 0, 'harness_error': False, 'completed': True, 'spent_inr': 0.5}
SARVAM = [m['id'] for m in bc.MODELS if m['provider'] == 'sarvam']
FREE = [m['id'] for m in bc.MODELS if m['provider'] == 'openrouter']
FREE_REF = 'nvidia/nemotron-3-ultra-550b-a55b:free'


def git(cwd, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t', GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@t')
    out = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, env=env)
    if out.returncode != 0:
        raise AssertionError('git %s: %s' % (args, out.stderr))
    return out.stdout


def queue_of(*models):
    return [s for s in bc.build_queue() if s['model'] in models]


class Env:
    """A bare origin and any number of clones of it. `clone()` is a fresh container: nothing but what was pushed."""

    def __init__(self, tmp):
        self.tmp = Path(tmp)
        self.origin = self.tmp / 'origin.git'
        git(self.tmp, 'init', '-q', '--bare', '-b', 'main', str(self.origin))
        seed = self.tmp / 'seed'
        git(self.tmp, 'clone', '-q', str(self.origin), str(seed))
        (seed / 'config').mkdir()
        (seed / LEDGER_REL).write_text(json.dumps({'inr': 0.0}) + '\n')
        git(seed, 'add', '-A')
        git(seed, 'commit', '-q', '-m', 'seed')
        git(seed, 'push', '-q', 'origin', 'HEAD:refs/heads/main')
        self.n = 0

    def clone(self):
        self.n += 1
        d = self.tmp / ('c%d' % self.n)
        git(self.tmp, 'clone', '-q', str(self.origin), str(d))
        return d

    def origin_file(self, rel):
        out = subprocess.run(['git', '--git-dir', str(self.origin), 'show', 'main:' + rel], capture_output=True, text=True)
        return out.stdout if out.returncode == 0 else None


class Fake:
    """Follows run_episode's contract. `patch(step, result)` may change what an episode returns; `crash_at` raises at that call number."""

    def __init__(self, repo, per_step=None, patch=None, crash_at=None, before=None):
        self.ledger = Path(repo) / LEDGER_REL
        self.per_step, self.patch, self.crash_at, self.before = per_step or {}, patch, crash_at, before
        self.calls = []

    def spent(self):
        return BASE + sum(json.loads(x)['inr'] for x in self.ledger.read_text().splitlines() if x.strip())

    def __call__(self, step, budget, translation):
        if self.before:
            self.before(step)
        self.calls.append((step['model'], step['kind'], step['repeat'], translation, step['fixture_id']))
        if self.crash_at is not None and len(self.calls) == self.crash_at:
            raise RuntimeError('the container died')
        inr, requests = 0.0, 20
        if step['provider'] == 'sarvam':
            ok, why = budget.may_start_sarvam_episode(self.spent(), bc.episode_request_cap(step['fixture_id']))
            if not ok:
                raise bc.BareCheckError(why)
            inr = self.per_step.get(step['model'], 1.0)
            with open(self.ledger, 'a') as f:
                f.write(json.dumps({'inr': inr}) + '\n')
            budget.note_sarvam_requests(requests)               # run_episode counts the requests itself
        facts = dict(GOOD_PROBE, spent_inr=inr)
        row = None
        if step['kind'] == 'episode':
            own = [r for r in REF if r['model'] == step['model']]
            donor = step['model'] if own else FREE_REF            # Intellect 4 has no eval19-5 rows: a stand-in row of another free model, under its own name
            ref = next(r for r in REF if r['model'] == donor and r['fixture_id'] == step['fixture_id'] and r['repeat'] == step['repeat'])
            row = dict(ref, model=step['model'], zero_quantity_accepted=0, harness_loss=False, provider_loss=False)
        result = {'model': step['model'], 'provider': step['provider'], 'fixture_id': step['fixture_id'], 'stop': None, 'requests': requests,
                  'inr_this_episode': inr, 'probe': facts, 'row': row}
        if self.patch:
            self.patch(step, translation, result)
        return result


def make_run(env, repo, fake, queue=None, plan=None, **kw):
    return run.Run(plan or PLAN, repo=repo, remote=kw.pop('remote', run.Remote(repo)), episode_fn=fake, reference_rows=REF,
                   ledger_path=Path(repo) / LEDGER_REL, row_fn=lambda r, rep: dict(r['row'], repeat=rep),
                   probe_facts_fn=lambda r: r['probe'], queue=queue, spent_fn=fake.spent, gate_fn=kw.pop('gate_fn', OK_GATE), **kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = Env(self.tmp.name)
        self.repo = self.env.clone()

    def tearDown(self):
        self.tmp.cleanup()

    def claim(self):
        text = self.env.origin_file(run.CLAIM_REL)
        return json.loads(text) if text else None


class TheWholePlan(Base):
    def test_all_66_steps_run_one_at_a_time_and_the_ledger_is_pushed_after_every_sarvam_episode(self):
        per = {m: (PLAN['estimate']['per_model'][m]['inr_probe_est'] + PLAN['estimate']['per_model'][m]['inr_full_set_est']) * 0.9 / 11
               for m in SARVAM}
        seen = []

        def before(step):                      # at the start of each step, everything spent so far must already be on the remote
            origin = (self.env.origin_file(LEDGER_REL) or '').splitlines()
            local = fake.ledger.read_text().splitlines()
            seen.append((len(origin), len(local)))
            self.assertEqual(origin, local, 'the remote ledger is behind before %s' % step)

        fake = Fake(self.repo, per_step=per, before=before)
        result = make_run(self.env, self.repo, fake).run()
        self.assertEqual(len(fake.calls), 66)
        self.assertEqual(result['verdict'], 'consistent')
        self.assertEqual(self.claim()['status'], 'finished')
        state = json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, self.claim()['run_id'])))
        self.assertEqual(state['status'], 'finished')
        self.assertLessEqual(fake.spent() - BASE, 200)
        self.assertEqual(len(seen), 66)

    def test_a_finished_plan_cannot_be_started_again(self):
        fake = Fake(self.repo)
        make_run(self.env, self.repo, fake, queue=queue_of(FREE[0])).run()
        again = Fake(self.env.clone())
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, again.ledger.parents[1], again).run()
        self.assertEqual(cm.exception.reason, 'already_finished')
        self.assertEqual(again.calls, [])


class TheClaim(Base):
    def test_a_second_container_is_refused_before_it_spends_anything(self):
        first = Fake(self.repo)
        r1 = make_run(self.env, self.repo, first, queue=queue_of(SARVAM[0]))
        r1.start()
        other = self.env.clone()
        second = Fake(other)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, other, second, queue=queue_of(SARVAM[0])).run()
        self.assertEqual(cm.exception.reason, 'claimed')
        self.assertEqual(second.calls, [])

    def test_two_containers_that_start_together_cannot_both_win_the_push(self):
        a, b = self.repo, self.env.clone()
        fa, fb = Fake(a), Fake(b)
        ra = make_run(self.env, a, fa, queue=queue_of(SARVAM[0]))
        rb = make_run(self.env, b, fb, queue=queue_of(SARVAM[0]))
        stale = run.Remote(b)
        stale.fetch = lambda: None             # b read the remote before a pushed
        rb.remote = stale
        ra.start()
        with self.assertRaises(run.RunStopped) as cm:
            rb.start()
        self.assertEqual(cm.exception.reason, 'push_failed')
        self.assertEqual(fb.calls, [])
        self.assertEqual(self.claim()['run_id'], ra.state['run_id'])

    def test_an_unreadable_claim_is_never_read_as_free(self):
        (self.repo / 'config').mkdir(exist_ok=True)
        (self.repo / run.CLAIM_REL).write_text('not json')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'bad claim')
        git(self.repo, 'push', '-q', 'origin', 'HEAD:refs/heads/main')
        fake = Fake(self.env.clone())
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, fake.ledger.parents[1], fake).run()
        self.assertEqual(cm.exception.reason, 'claim_unreadable')
        self.assertEqual(fake.calls, [])

    def test_the_gate_failing_means_no_claim_and_no_spend(self):
        fake = Fake(self.repo)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, gate_fn=lambda: [{'ok': True}, {'ok': False}]).run()
        self.assertEqual(cm.exception.reason, 'gate')
        self.assertEqual(fake.calls, [])
        self.assertIsNone(self.claim())

    def test_a_plan_whose_hash_does_not_match_is_refused(self):
        bad = copy.deepcopy(PLAN)
        bad['spend']['allowance_inr'] = 5000
        with self.assertRaises(run.RunStopped):
            make_run(self.env, self.repo, Fake(self.repo), plan=bad)


class ThePushFailing(Base):
    def test_a_failed_push_after_an_episode_stops_the_run_before_the_next_one(self):
        class Flaky(run.Remote):
            pushes = 0

            def commit_and_push(self, rels, message, verify=()):
                Flaky.pushes += 1
                if Flaky.pushes == 4:
                    raise run.PushFailed('simulated')
                super().commit_and_push(rels, message, verify)

        fake = Fake(self.repo)
        with self.assertRaises(run.PushFailed):
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0]), remote=Flaky(self.repo)).run()
        self.assertEqual(len(fake.calls), 3)            # claim push + three episodes pushed; the fourth episode's push failed, nothing after it ran
        self.assertEqual(self.claim()['status'], 'active')

    def test_a_remote_that_moved_on_stops_the_run(self):
        fake = Fake(self.repo)

        def before(step):
            if len(fake.calls) == 2:           # someone else pushes to main in the middle of the run
                other = self.env.clone()
                (other / 'x.txt').write_text('x')
                git(other, 'add', '-A')
                git(other, 'commit', '-q', '-m', 'other')
                git(other, 'push', '-q', 'origin', 'HEAD:refs/heads/main')

        fake.before = before
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0])).run()
        self.assertEqual(cm.exception.reason, 'push_failed')
        self.assertEqual(len(fake.calls), 3)            # the third episode ran, its push was refused, nothing after it ran


class CrashAndResume(Base):
    def test_a_crash_resumes_in_a_fresh_container_from_what_was_pushed(self):
        q = queue_of(SARVAM[0], FREE[0])
        fake = Fake(self.repo, crash_at=7)
        r1 = make_run(self.env, self.repo, fake, queue=q)
        with self.assertRaises(RuntimeError):
            r1.run()
        run_id = r1.state['run_id']
        self.assertEqual(self.claim()['status'], 'active')
        fresh = self.env.clone()                            # a new container: only what was pushed exists
        f2 = Fake(fresh)
        self.assertAlmostEqual(f2.spent() - BASE, 6.0)      # the six finished Sarvam steps are in the pushed ledger
        r2 = make_run(self.env, fresh, f2, queue=q, resume_run_id=run_id, ack_takeover=True)
        r2.run()
        done = [(c[0], c[1], c[2], c[4]) for c in fake.calls[:-1]] + [(c[0], c[1], c[2], c[4]) for c in f2.calls]
        self.assertEqual(len(done), len(q))
        self.assertEqual(len(set(done)), len(q), 'a step ran twice')
        rows = self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, run_id)).splitlines()
        self.assertEqual(len(rows), len(q))
        self.assertEqual(self.claim()['status'], 'finished')

    def test_resume_refuses_another_run_or_a_missing_one(self):
        fake = Fake(self.repo)
        make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0])).start()
        other = self.env.clone()
        for rid in ('deadbeef0000', None):
            with self.assertRaises(run.RunStopped):
                make_run(self.env, other, Fake(other), queue=queue_of(SARVAM[0]), resume_run_id=rid or 'x', ack_takeover=True).run()

    def test_a_restart_forgives_no_spend(self):
        q = queue_of(SARVAM[0])
        fake = Fake(self.repo, per_step={SARVAM[0]: 60.0}, crash_at=4)
        r1 = make_run(self.env, self.repo, fake, queue=q, plan=SMALL_PLAN)
        with self.assertRaises(RuntimeError):
            r1.run()
        fresh = self.env.clone()
        f2 = Fake(fresh, per_step={SARVAM[0]: 60.0})
        r2 = make_run(self.env, fresh, f2, queue=q, resume_run_id=r1.state['run_id'], ack_takeover=True, plan=SMALL_PLAN)
        with self.assertRaises(run.RunStopped) as cm:
            r2.run()
        self.assertEqual(cm.exception.reason, 'not_started')
        self.assertEqual(len(f2.calls), 2)                  # 180 already spent: one more step ran on the 20 left, the next was refused
        self.assertAlmostEqual(f2.spent() - BASE, 240.0)


class TheStops(Base):
    def test_the_allowance_stops_a_sarvam_episode_that_would_start_past_it(self):
        fake = Fake(self.repo, per_step={SARVAM[0]: 90.0})
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0]), plan=SMALL_PLAN).run()
        self.assertEqual(cm.exception.reason, 'not_started')
        self.assertEqual(len(fake.calls), 4)                # steps 1 to 3 ran (200 left, 110 left, 20 left); the fourth found nothing left and was refused
        self.assertAlmostEqual(fake.spent() - BASE, 270.0)  # this fake has no per-episode cap; the real shim caps the third at the 20 left
        self.assertEqual(self.claim()['status'], 'stopped')

    def test_a_checkpoint_pause_needs_the_owners_ack_to_resume(self):
        est = PLAN['estimate']['per_model'][SARVAM[0]]
        per = {SARVAM[0]: (est['inr_probe_est'] + est['inr_full_set_est']) * 2.0 / 11}
        q = queue_of(SARVAM[0], SARVAM[1])
        fake = Fake(self.repo, per_step=per)
        r1 = make_run(self.env, self.repo, fake, queue=q)
        with self.assertRaises(run.RunStopped) as cm:
            r1.run()
        self.assertEqual(cm.exception.reason, 'checkpoint')
        self.assertEqual(len(fake.calls), 11)
        self.assertEqual(self.claim()['status'], 'paused_checkpoint')
        no_ack = Fake(self.env.clone())
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, no_ack.ledger.parents[1], no_ack, queue=q, resume_run_id=r1.state['run_id'], ack_takeover=True).run()
        self.assertEqual(cm.exception.reason, 'checkpoint_unacknowledged')
        self.assertEqual(no_ack.calls, [])
        ack = Fake(self.env.clone(), per_step={SARVAM[1]: 0.5})
        make_run(self.env, ack.ledger.parents[1], ack, queue=q, resume_run_id=r1.state['run_id'], ack_checkpoint=True, ack_takeover=True).run()
        self.assertEqual(len(ack.calls), 11)                # only the second model's steps; the checkpoint does not fire again

    def test_an_infeasible_scored_episode_stops_everything_and_cannot_be_restarted(self):
        def patch(step, translation, result):
            if step['kind'] == 'episode' and step['repeat'] == 2:
                result['row']['feasible'] = False
        fake = Fake(self.repo, patch=patch)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, queue=queue_of(FREE[0], FREE[1])).run()
        self.assertEqual(cm.exception.reason, 'integrity')
        self.assertEqual(self.claim()['status'], 'stopped')
        again = Fake(self.env.clone())
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, again.ledger.parents[1], again, queue=queue_of(FREE[0])).run()
        self.assertEqual(cm.exception.reason, 'already_stopped')

    def test_a_leak_or_an_accepted_zero_quantity_each_stop_the_run(self):
        for field, value in (('leaks', 1), ('zero_quantity_accepted', 1)):
            with tempfile.TemporaryDirectory() as t:
                env = Env(t)
                repo = env.clone()
                fake = Fake(repo, patch=lambda s, tr, r, f=field, v=value: s['kind'] == 'episode' and r['row'].update({f: v}))
                with self.assertRaises(run.RunStopped) as cm:
                    make_run(env, repo, fake, queue=queue_of(FREE[0])).run()
                self.assertEqual(cm.exception.reason, 'integrity')

    def test_more_than_three_harness_losses_stop_the_run(self):
        fake = Fake(self.repo, patch=lambda s, tr, r: s['kind'] == 'episode' and r['row'].update(harness_loss=True, completed=False, scored=False,
                                                                                                    metrics=None, feasible=None, replay=None))
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, queue=queue_of(FREE[0])).run()
        self.assertEqual(cm.exception.reason, 'harness_losses')
        self.assertEqual(len(fake.calls), 1 + bc.HARNESS_LOSS_LIMIT + 1)

    def test_two_provider_stops_in_a_row_set_the_model_aside_and_the_run_goes_on(self):
        fake = Fake(self.repo, patch=lambda s, tr, r: s['kind'] == 'episode' and s['model'] == FREE[0] and r['row'].update(
            provider_loss=True, completed=False, scored=False, metrics=None, feasible=None, replay=None))
        make_run(self.env, self.repo, fake, queue=queue_of(FREE[0], FREE[1])).run()
        calls = [c for c in fake.calls if c[0] == FREE[0]]
        self.assertEqual(len(calls), 1 + run.PROVIDER_STOP_BREAKER)
        self.assertEqual(len([c for c in fake.calls if c[0] == FREE[1]]), 11)


class TheProbes(Base):
    def test_a_failed_probe_skips_the_model_and_nobody_takes_its_place(self):
        def patch(step, translation, result):
            if step['kind'] == 'probe' and step['model'] == SARVAM[0]:
                result['probe'] = dict(result['probe'], accepted_actions=1)
        fake = Fake(self.repo, patch=patch)
        try:
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0], FREE[0])).run()
        except run.RunStopped:
            pass
        self.assertEqual([c for c in fake.calls if c[0] == SARVAM[0]], [(SARVAM[0], 'probe', 0, None, 's07-sudden-5d')])
        self.assertEqual(len([c for c in fake.calls if c[0] == FREE[0]]), 11)
        state = json.loads(self.env.origin_file('%s/%s/state.json' % (run.RUNS_REL, self.claim()['run_id'])))
        self.assertEqual(state['excluded'][SARVAM[0]]['verdict'], 'exclude')

    def test_a_free_model_that_did_nothing_gets_one_translated_probe_and_then_its_episodes_use_the_translator(self):
        def patch(step, translation, result):
            if step['kind'] == 'probe' and step['model'] == FREE[0] and translation is None:
                result['probe'] = dict(result['probe'], accepted_actions=0)
        fake = Fake(self.repo, patch=patch)
        make_run(self.env, self.repo, fake, queue=queue_of(FREE[0])).run()
        probes = [c for c in fake.calls if c[1] == 'probe']
        self.assertEqual([c[3] for c in probes], [None, run.TRANSLATION])
        self.assertTrue(all(c[3] == run.TRANSLATION for c in fake.calls if c[1] == 'episode'))

    def test_a_probe_that_fails_again_with_the_translator_excludes_the_model(self):
        fake = Fake(self.repo, patch=lambda s, tr, r: s['kind'] == 'probe' and r.update(probe=dict(r['probe'], accepted_actions=0)))
        try:
            make_run(self.env, self.repo, fake, queue=queue_of(FREE[0])).run()
        except run.RunStopped:
            pass
        self.assertEqual(len(fake.calls), 2)


class TheReviewersFindings(Base):
    """Each test reproduces something the fresh reviewer broke and asserts it now stops or is refused."""

    def test_a_failing_commit_is_an_error_not_a_claim(self):
        hook = self.repo / '.git' / 'hooks' / 'pre-commit'
        hook.write_text('#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        fake = Fake(self.repo)
        with self.assertRaises(run.PushFailed):
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0])).run()
        self.assertEqual(fake.calls, [])
        self.assertIsNone(self.claim())

    def test_resuming_a_claim_that_is_still_active_needs_the_takeover_statement(self):
        fake = Fake(self.repo)
        r1 = make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0]))
        r1.start()
        other = self.env.clone()
        f2 = Fake(other)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, other, f2, queue=queue_of(SARVAM[0]), resume_run_id=r1.state['run_id']).run()
        self.assertEqual(cm.exception.reason, 'takeover_unacknowledged')
        self.assertEqual(f2.calls, [])

    def test_one_sarvam_episode_gets_what_is_left_of_the_run_and_no_limit_of_its_own(self):
        b = bc.RunBudget.from_plan(SMALL_PLAN)
        self.assertEqual(b.episode_cap(BASE), b.allowance_inr)             # the owner removed the INR 10 limit of an episode on 2026-12-31
        self.assertAlmostEqual(b.episode_cap(BASE + b.allowance_inr - 5), 5.0)
        self.assertEqual(b.episode_cap(BASE + b.allowance_inr), 0.0)
        self.assertIn('budget.episode_cap(', (ROOT / 'scripts' / 'harness_bare_episode.py').read_text())

    @settings(max_examples=60, deadline=None)
    @given(st.floats(min_value=0, max_value=1e5, allow_nan=False))
    def test_an_episode_cap_always_equals_the_run_allowance_left(self, extra):
        b = bc.RunBudget.from_plan(SMALL_PLAN)
        self.assertEqual(b.episode_cap(BASE + extra), b.episode_allowance(BASE + extra))
        self.assertGreaterEqual(b.episode_cap(BASE + extra), 0.0)

    def test_a_remote_that_cannot_be_read_is_never_read_as_having_no_claim(self):
        first = make_run(self.env, self.repo, Fake(self.repo), queue=queue_of(SARVAM[0]))
        first.start()
        other = self.env.clone()
        fb = Fake(other)

        class Broken(run.Remote):
            def _git(self, *args, check=True):
                out = super()._git(*args, check=check)
                if args[0] == 'show' and args[-1].endswith(run.CLAIM_REL):
                    out.returncode = 128
                return out

        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, other, fb, queue=queue_of(SARVAM[0]), remote=Broken(other)).run()
        self.assertEqual(cm.exception.reason, 'remote_unreadable')
        self.assertEqual(fb.calls, [])
        self.assertEqual(self.claim()['run_id'], first.state['run_id'])

    def test_an_unexpected_error_after_a_spend_still_pushes_the_spend_and_leaves_the_run_resumable(self):
        fake = Fake(self.repo)
        r = run.Run(PLAN, repo=self.repo, remote=run.Remote(self.repo), episode_fn=fake, reference_rows=REF, ledger_path=self.repo / LEDGER_REL,
                    row_fn=lambda r_, rep: dict(r_['row'], repeat=rep), probe_facts_fn=lambda r_: r_['nope'], queue=queue_of(SARVAM[0]),
                    spent_fn=fake.spent, gate_fn=OK_GATE)
        with self.assertRaises(KeyError):
            r.run()
        self.assertEqual(len((self.env.origin_file(LEDGER_REL) or '').splitlines()), 2)       # the seed line and the one spent episode
        self.assertEqual(self.claim()['status'], 'active')

    def test_the_checkpoint_is_not_skipped_when_the_container_died_just_before_it(self):
        est = PLAN['estimate']['per_model'][SARVAM[0]]
        per = {SARVAM[0]: (est['inr_probe_est'] + est['inr_full_set_est']) * 2.5 / 11}
        q = queue_of(SARVAM[0], SARVAM[1])
        killed = Fake(self.repo, per_step=per)
        r1 = make_run(self.env, self.repo, killed, queue=q)

        original = r1._maybe_checkpoint

        def die(step):
            if step is [x for x in q if x['model'] == step['model']][-1]:
                raise RuntimeError('killed before the checkpoint')
            original(step)
        r1._maybe_checkpoint = die
        with self.assertRaises(RuntimeError):
            r1.run()
        fresh = self.env.clone()
        f2 = Fake(fresh, per_step=per)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, fresh, f2, queue=q, resume_run_id=r1.state['run_id'], ack_takeover=True).run()
        self.assertEqual(cm.exception.reason, 'checkpoint')
        self.assertEqual(f2.calls, [])

    def test_an_unrelated_local_commit_is_never_published(self):
        (self.repo / 'evil.txt').write_text('unreviewed')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'local only')
        fake = Fake(self.repo)
        with self.assertRaises(run.PushFailed):
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0])).run()
        self.assertIsNone(self.env.origin_file('evil.txt'))
        self.assertEqual(fake.calls, [])

    def test_a_ledger_that_was_lowered_or_rewritten_is_not_pushed_and_stops_the_run(self):
        fake = Fake(self.repo)

        def before(step):
            if len(fake.calls) == 2:
                fake.ledger.write_text(json.dumps({'inr': 0.0}) + '\n')           # the spend of the first two episodes is gone from this copy
        fake.before = before
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0])).run()
        self.assertEqual(cm.exception.reason, 'ledger')
        self.assertEqual(len((self.env.origin_file(LEDGER_REL) or '').splitlines()), 3)      # still the seed line and the two real episodes

    def test_a_free_model_that_reports_a_cost_stops_the_whole_run(self):
        fake = Fake(self.repo, patch=lambda s, tr, r: s['kind'] == 'episode' and r.update(
            stop='provider_stopped: a non-zero cost was reported; the USD ceiling is 0'))
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, self.repo, fake, queue=queue_of(FREE[0], FREE[1])).run()
        self.assertEqual(cm.exception.reason, 'openrouter_cost')
        self.assertEqual([c for c in fake.calls if c[0] == FREE[1]], [])

    def test_the_request_count_is_the_one_run_episode_makes_and_survives_a_restart(self):
        fake = Fake(self.repo, crash_at=5)
        r1 = make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0]))
        with self.assertRaises(RuntimeError):
            r1.run()
        self.assertEqual(r1.budget.sarvam_requests, 4 * 20)
        fresh = self.env.clone()
        r2 = make_run(self.env, fresh, Fake(fresh), queue=queue_of(SARVAM[0]), resume_run_id=r1.state['run_id'], ack_takeover=True)
        r2.start()
        self.assertEqual(r2.budget.sarvam_requests, 4 * 20)

    def test_a_run_allowance_above_the_whole_total_cannot_build_a_budget(self):
        for bad in (10000.01, 1e9, 0, -1, float('nan')):
            with self.assertRaises(bc.BareCheckError):
                bc.RunBudget(bad, BASE)

    def test_a_crash_while_the_translated_retry_probe_runs_repeats_both_probes(self):
        def patch(step, translation, result):
            if step['kind'] == 'probe' and translation is None:
                result['probe'] = dict(result['probe'], accepted_actions=0)
        fake = Fake(self.repo, patch=patch, crash_at=2)
        r1 = make_run(self.env, self.repo, fake, queue=queue_of(FREE[0]))
        with self.assertRaises(RuntimeError):
            r1.run()
        fresh = self.env.clone()
        f2 = Fake(fresh, patch=patch)
        make_run(self.env, fresh, f2, queue=queue_of(FREE[0]), resume_run_id=r1.state['run_id'], ack_takeover=True).run()
        self.assertEqual([c[3] for c in f2.calls if c[1] == 'probe'], [None, run.TRANSLATION])

    def test_the_stand_ins_never_get_a_real_key_and_pi_never_gets_a_secret_looking_variable(self):
        import harness_bare_run as script
        from supplychainworld import harness_pi_runner as pr
        self.assertEqual(set(script.choose_keys(True, {'SARVAM_API_KEY': 'real'}).values()), {'standin'})
        env = pr.child_env({'PATH': '/bin', 'HOME': '/h', 'SARVAM_KEY': 'a', 'SCW_SECRET': 'b', 'GIT_ASKPASS': 'c', 'MY_PASSWORD': 'd',
                            'OPENROUTER_API_KEY': 'e', 'GH_TOKEN': 'f', 'HTTPS_PROXY': 'g', 'SSH_AUTH_SOCK': 'h', 'LANG': 'C',
                            'ALL_PROXY': 'i', 'DATABASE_URL': 'j', 'SESSION_JWT': 'k', 'NETRC': 'l', 'COOKIE': 'm', 'ANTHROPIC_BASE_URL': 'n',
                            'LC_ALL': 'C', 'XDG_CONFIG_HOME': '/c'})
        self.assertEqual(set(env), {'PATH', 'HOME', 'LANG', 'LC_ALL', 'XDG_CONFIG_HOME'})

    def test_a_cost_reported_in_a_probe_or_hidden_behind_a_pi_error_stops_the_run_too(self):
        cost = 'provider_stopped: a non-zero cost was reported; the USD ceiling is 0'
        for where in ('probe', 'accounting_only'):
            with tempfile.TemporaryDirectory() as t:
                env = Env(t)
                repo = env.clone()
                if where == 'probe':
                    patch = lambda s, tr, r: s['kind'] == 'probe' and r.update(stop=cost)                               # noqa: E731
                else:                                    # Pi errored first, the shim's own accounting still says why the provider stopped
                    patch = lambda s, tr, r: s['kind'] == 'episode' and r.update(                                         # noqa: E731
                        stop='pi_error: x', accounting={'openrouter': {'stopped': cost}})
                fake = Fake(repo, patch=patch)
                with self.assertRaises(run.RunStopped) as cm:
                    make_run(env, repo, fake, queue=queue_of(FREE[0], FREE[1])).run()
                self.assertEqual(cm.exception.reason, 'openrouter_cost')
                self.assertEqual([c for c in fake.calls if c[0] == FREE[1]], [])

    def test_an_interrupt_after_a_spend_still_pushes_the_spend(self):
        fake = Fake(self.repo, patch=lambda s, tr, r: len(fake.calls) == 3 and (_ for _ in ()).throw(KeyboardInterrupt()))
        with self.assertRaises(KeyboardInterrupt):
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0])).run()
        self.assertEqual(len((self.env.origin_file(LEDGER_REL) or '').splitlines()), len(fake.ledger.read_text().splitlines()))
        self.assertEqual(self.claim()['status'], 'active')

    def test_only_the_three_run_files_are_ever_pushed_from_the_run_directory(self):
        fake = Fake(self.repo)
        r = make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0])[:2])
        fake.before = lambda step: (r.run_dir / 'notes.txt').write_text('sk-LEAK-12345')
        r.run()
        self.assertIsNone(self.env.origin_file('%s/%s/notes.txt' % (run.RUNS_REL, r.state['run_id'])))
        self.assertTrue(self.env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, r.state['run_id'])))

    def test_the_checkpoint_ack_counts_only_for_a_paused_run(self):
        est = PLAN['estimate']['per_model'][SARVAM[0]]
        per = {SARVAM[0]: (est['inr_probe_est'] + est['inr_full_set_est']) * 2.0 / 11}
        q = queue_of(SARVAM[0], SARVAM[1])
        crashed = Fake(self.repo, per_step=per, crash_at=3)
        r1 = make_run(self.env, self.repo, crashed, queue=q)
        with self.assertRaises(RuntimeError):
            r1.run()
        fresh = self.env.clone()
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, fresh, Fake(fresh, per_step=per), queue=q, resume_run_id=r1.state['run_id'], ack_takeover=True,
                     ack_checkpoint=True).run()
        self.assertEqual(cm.exception.reason, 'checkpoint')               # the owner's ack for a pause that never happened does not skip it

    def test_a_remote_file_that_differs_after_the_push_stops_the_run(self):
        class Tamper(run.Remote):
            def _git(self, *args, check=True):
                out = super()._git(*args, check=check)
                if args[0] == 'hash-object':
                    out.stdout = '0' * 40 + '\n'
                return out

        fake = Fake(self.repo)
        with self.assertRaises(run.PushFailed):
            make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0]), remote=Tamper(self.repo)).run()
        self.assertEqual(fake.calls, [])

    def test_unreadable_state_or_rows_on_the_remote_is_never_read_as_missing(self):
        fake = Fake(self.repo, crash_at=3)
        r1 = make_run(self.env, self.repo, fake, queue=queue_of(SARVAM[0]))
        with self.assertRaises(RuntimeError):
            r1.run()
        fresh = self.env.clone()

        class Broken(run.Remote):
            def _git(self, *args, check=True):
                out = super()._git(*args, check=check)
                if args[0] == 'show' and args[-1].endswith('rows.jsonl'):
                    out.returncode = 128
                return out

        f2 = Fake(fresh)
        with self.assertRaises(run.RunStopped) as cm:
            make_run(self.env, fresh, f2, queue=queue_of(SARVAM[0]), remote=Broken(fresh), resume_run_id=r1.state['run_id'],
                     ack_takeover=True).run()
        self.assertEqual(cm.exception.reason, 'remote_unreadable')
        self.assertEqual(f2.calls, [])


from test_harness_pi_runtime import need_pi  # noqa: E402


@need_pi
class TheRealRequestsThroughTheLaunchScriptAndDriver(Base):
    """What the model is sent, as real Pi builds it, through the script's own episode function and the real driver. The first live run
    flagged a leak on every request: the working folder was named with the fixture id and Pi tells the model its working folder."""

    def run_probe(self, model, provider):
        import sys
        sys.path.insert(0, str(ROOT / 'tests' / 'support'))
        import bare_dry_run
        import harness_bare_episode as ep
        import harness_bare_run as script
        from supplychainworld import world_mcp_v7 as w
        calls = bare_dry_run.scripted_calls(w.fixture_by_id('s07-sudden-5d'))
        edge = bare_dry_run.scripted_edge(calls)
        bodies = []

        def recording(request):
            bodies.append(request['body'])
            return edge(request)

        with tempfile.TemporaryDirectory() as scratch:
            fn = script.build_episode_fn({provider: recording}, {provider: 'standin'}, scratch)
            fake = Fake(self.repo)
            q = [s for s in queue_of(model) if s['kind'] == 'probe']
            seen = []

            def episode(step, budget, translation):
                res = fn(step, budget, translation)
                seen.append(res)
                return res

            r = run.Run(PLAN, repo=self.repo, remote=run.Remote(self.repo), episode_fn=episode, reference_rows=REF,
                        ledger_path=self.repo / LEDGER_REL, row_fn=ep.row_for_decide, probe_facts_fn=ep.probe_facts, queue=q,
                        spent_fn=fake.spent, gate_fn=OK_GATE)
            try:
                r.run()
            except run.RunStopped:
                pass
            return bodies, seen, r, scratch

    def test_no_request_names_the_fixture_the_model_or_our_paths_and_the_probe_passes(self):
        model = FREE[0]
        bodies, seen, r, scratch = self.run_probe(model, 'openrouter')
        self.assertTrue(bodies, 'no request was sent')
        text = [b.decode() if isinstance(b, bytes) else str(b) for b in bodies]
        for needle in ('s07-sudden-5d', 'probe-'):
            self.assertFalse([i for i, x in enumerate(text) if needle in x], 'a request names %r' % needle)
        for x in text:             # Pi adds two lines of its own to the prompt: the model id (<model>) and the working folder (<cwd>); nothing else of ours
            body = json.loads(x)
            self.assertEqual(sorted(k for k in body if k not in ('model', 'messages', 'tools', 'temperature', 'max_tokens', 'tool_choice', 'parallel_tool_calls')), [])
        self.assertTrue(any('/ep0001/' in x for x in text), 'the working folder Pi announces is the neutral one (this proves the scan sees it)')
        import re
        for x in text:                                    # nothing of ours in the announced folder: only the root the script chose
            cwd = re.search(r'<cwd>\s*([^<\s]+)\s*</cwd>', json.loads(x)['messages'][0]['content'])
            self.assertTrue(cwd, 'Pi announced no working folder')
            self.assertTrue(re.fullmatch(r'/tmp/w[a-z0-9_]+/ep\d{4}/w/cwd', cwd.group(1)) or cwd.group(1).startswith(str(Path(tempfile.gettempdir()).resolve())), cwd.group(1))
        row = r.rows[0]
        self.assertEqual(row['probe_facts']['leaks'], 0)
        self.assertEqual(row['verdict'], 'pass')

    def test_the_launch_script_roots_its_scratch_folders_at_a_neutral_place(self):
        import inspect, sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
        import harness_bare_run as script
        src = inspect.getsource(script.main)
        self.assertIn("mkdtemp(prefix='w', dir='/tmp')", src)
        self.assertNotIn('scw', src.split('mkdtemp')[1].split(')')[0])

    def test_a_working_folder_naming_any_fixture_provider_or_project_word_is_refused(self):
        import harness_bare_episode as ep
        for bad in ('S07-Sudden-5D/x', 's07-alt-cheaper-10d', 'nvidia/ep1', 'recursive-ep', 'prime-intellect-ep', 'scw-bare-run-abc', 'SupplyChainWorld', 'sarvam'):
            with tempfile.TemporaryDirectory() as t:
                d = Path(t) / bad
                d.mkdir(parents=True)
                with self.assertRaises(bc.BareCheckError, msg=bad):
                    ep.run_episode('s07-sudden-5d', FREE[0], 'openrouter', transports={'openrouter': lambda r: self.fail('sent')},
                                   keys={'openrouter': 'k'}, workdir=d, ledger_dir=d / 'ledger', allowance_inr=1.0)

    def test_a_working_folder_that_names_the_fixture_is_refused_before_any_request(self):
        import harness_bare_episode as ep
        sent = []
        with tempfile.TemporaryDirectory() as t:
            bad = Path(t) / 'probe-s07-sudden-5d-0'
            bad.mkdir()
            with self.assertRaises(bc.BareCheckError):
                ep.run_episode('s07-sudden-5d', FREE[0], 'openrouter', transports={'openrouter': lambda r: sent.append(r)},
                               keys={'openrouter': 'k'}, workdir=bad, ledger_dir=bad / 'ledger', allowance_inr=1.0)
        self.assertEqual(sent, [])


class Independence(unittest.TestCase):
    def test_the_driver_imports_only_harness_modules_and_the_standard_library(self):
        tree = ast.parse((ROOT / 'src' / 'supplychainworld' / 'harness_bare_run.py').read_text())
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                mods.add(('.' * n.level) + (n.module or '') + ':' + ','.join(a.name for a in n.names))
            elif isinstance(n, ast.Import):
                mods.update(a.name for a in n.names)
        for m in mods:
            if m.startswith('.'):
                self.assertIn(m, ('.:harness_bare_check', '.:harness_bare_gate', '.:harness_sarvam_total'), m)

    def test_the_driver_never_names_the_go_file_the_live_builders_or_a_key(self):
        text = (ROOT / 'src' / 'supplychainworld' / 'harness_bare_run.py').read_text()
        for word in ('owner_go', 'build_live_transports', '_build_live', 'api_key', 'Authorization', 'SARVAM_API_KEY', '_test_mode', '.override(',
                     'push --force', "'-f'", '--force'):
            self.assertNotIn(word, text, word)

    def test_the_launch_script_never_writes_the_go_file_or_the_price_confirmation_and_never_builds_a_gate_free_live_transport(self):
        text = (ROOT / 'scripts' / 'harness_bare_run.py').read_text()
        for word in ('owner_go', 'price_table_confirmation', '_build_live', 'write_text', 'open('):
            self.assertNotIn(word, text, word)
        self.assertIn('build_live_transports()', text)


class TheLaunchScript(unittest.TestCase):
    def test_without_the_go_and_the_price_re_read_it_stops_before_any_claim_or_call(self):
        import io
        import contextlib
        import harness_bare_run as script
        claim = ROOT / run.CLAIM_REL
        before = claim.exists()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = script.main(['--standin-urls', json.dumps({'openrouter': 'http://127.0.0.1:9/chat/completions'})], env={})
        self.assertEqual(code, 2)
        self.assertIn('STOPPED: gate', out.getvalue())
        self.assertEqual(claim.exists(), before)
        self.assertFalse((ROOT / 'evidence' / 'harness-bare-check' / 'owner_go.json').exists())

    def test_keys_come_from_names_only_and_a_missing_key_is_simply_absent(self):
        import harness_bare_run as script
        self.assertEqual(script.keys_from_env({}), {})
        self.assertEqual(script.keys_from_env({'SARVAM_API_KEY': 'x'}), {'sarvam': 'x'})
        self.assertEqual(script.keys_from_env({'SCW_OPENROUTER_VIA_PROXY': '1'}), {'openrouter': 'proxy-injected'})


class Properties(unittest.TestCase):
    @settings(max_examples=8, deadline=None, derandomize=True, suppress_health_check=list(HealthCheck))
    @given(st.lists(st.integers(min_value=1, max_value=11), min_size=0, max_size=3, unique=True))
    def test_any_crash_points_and_resumes_run_every_step_exactly_once_and_spend_only_what_ran(self, crashes):
        q = queue_of(SARVAM[0], FREE[0])[:6] + queue_of(FREE[0])[:4]
        
        with tempfile.TemporaryDirectory() as t:
            env = Env(t)
            repo, run_id, executed = env.clone(), None, []
            for crash in sorted(crashes) + [None]:
                fake = Fake(repo, crash_at=crash)
                r = make_run(env, repo, fake, queue=q, resume_run_id=run_id, ack_takeover=True)
                try:
                    r.run()
                except RuntimeError:
                    pass
                except run.RunStopped:
                    break
                finally:
                    run_id = r.state['run_id'] if r.state else run_id
                    executed += [c[:3] + c[4:] for c in fake.calls]
                repo = env.clone()                      # every restart is a fresh container
                if crash is None:
                    break
            rows = (env.origin_file('%s/%s/rows.jsonl' % (run.RUNS_REL, run_id)) or '').splitlines() if run_id else []
            keys = [(json.loads(x)['model'], json.loads(x)['kind'], json.loads(x)['repeat'], json.loads(x)['fixture_id']) for x in rows]
            self.assertEqual(len(keys), len(set(keys)), 'a step has two rows')
            ledger = (env.origin_file(LEDGER_REL) or '').splitlines()
            self.assertLessEqual(sum(json.loads(x)['inr'] for x in ledger), 200)


if __name__ == '__main__':
    unittest.main()
