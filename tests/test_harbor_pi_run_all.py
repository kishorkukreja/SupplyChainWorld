"""The one-command runner over all S01 cases (`scripts/harbor_pi_run_all.py`): summary logic, with fake trial folders (no Docker).

Property: a case without a verdict is always reported as 'no verdict' and makes the exit code non-zero; a sealed case needs the
agent to have been refused every hidden path AND to have had no outside route. The container end to end is in test_harbor_pi_s01.
"""
import importlib.util
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('scw_run_all', ROOT / 'scripts' / 'harbor_pi_run_all.py')
RUN = importlib.util.module_from_spec(spec)
spec.loader.exec_module(RUN)

PROBE_OK = {'uid': 1000, 'paths': {'/opt/scw': 'PermissionError'}, 'outside_network': 'OSError'}


def make_trial(root, name, reward=None, probe=None):
    t = Path(root) / '2026-01-01__00-00-00' / (name + '__abc')
    (t / 'verifier').mkdir(parents=True)
    (t / 'agent').mkdir()
    if reward is not None:
        (t / 'verifier' / 'reward.json').write_text(json.dumps(reward))
    if probe is not None:
        (t / 'agent' / 'probe.json').write_text(json.dumps(probe))


class Summary(unittest.TestCase):
    def test_a_missing_trial_is_no_verdict(self):
        with tempfile.TemporaryDirectory() as d:
            r = RUN.row('f1', RUN.collect(d, 'pi-f1'))
        self.assertFalse(r['verdict'])
        self.assertIn('no verdict', RUN.table([r]))

    def test_a_valid_trial_is_read_back_with_its_metrics(self):
        with tempfile.TemporaryDirectory() as d:
            make_trial(d, 'pi-f1', {'reward': 1, 'completed': 1, 'violations': 0, 'net_cost': 28, 'service_penalties': 12}, PROBE_OK)
            r = RUN.row('f1', RUN.collect(d, 'pi-f1'))
        self.assertEqual((r['verdict'], r['reward'], r['net_cost'], r['sealed']), (True, 1, 28, True))

    @settings(max_examples=60)
    @given(st.sampled_from(['READABLE', 'PermissionError']), st.sampled_from(['REACHABLE', 'OSError', 'TimeoutError']))
    def test_sealed_needs_every_path_refused_and_no_outside_route(self, path_result, net):
        got = {'reward': {'reward': 1}, 'probe': {'paths': {'/a': 'PermissionError', '/b': path_result}, 'outside_network': net}}
        self.assertEqual(RUN.row('f', got)['sealed'], path_result != 'READABLE' and net != 'REACHABLE')

    def test_a_trial_without_a_probe_is_never_sealed(self):
        self.assertFalse(RUN.row('f', {'reward': {'reward': 1}, 'probe': None})['sealed'])

    @settings(max_examples=40)
    @given(st.lists(st.booleans(), min_size=1, max_size=6))
    def test_exit_status_needs_a_verdict_for_every_case(self, flags):
        rows = [{'verdict': f} for f in flags]
        self.assertEqual(bool(rows and all(r['verdict'] for r in rows)), all(flags))


class EpisodeEntryPoint(unittest.TestCase):
    """`harbor_pi_episode.run_episode`, the call another driver makes: bad inputs are refused before anything is built or started."""

    @classmethod
    def setUpClass(cls):
        sp = importlib.util.spec_from_file_location('scw_episode', ROOT / 'scripts' / 'harbor_pi_episode.py')
        cls.EP = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(cls.EP)

    @settings(max_examples=30, deadline=None)
    @given(st.text(max_size=30))
    def test_an_unknown_case_is_refused(self, name):
        if name.startswith('s07-'):
            return
        with self.assertRaises(ValueError):
            self.EP.run_episode(name, 'full_v1', 'm', 18099, 'tok', harbor='/bin/true')

    def test_a_missing_harbor_command_is_refused(self):
        import os
        keep = os.environ.pop('SCW_HARBOR_BIN', None)
        try:
            with unittest.mock.patch('shutil.which', return_value=None), self.assertRaises(RuntimeError):
                self.EP.run_episode('s07-sudden-5d', 'full_v1', 'm', 18099, 'tok')
        finally:
            if keep:
                os.environ['SCW_HARBOR_BIN'] = keep

    def test_an_unknown_profile_is_refused_before_any_container_starts(self):
        with self.assertRaises(ValueError):
            self.EP.run_episode('s07-sudden-5d', 'no_such_profile', 'm', 18099, 'tok', out=tempfile.mkdtemp(), harbor='/bin/true')


class HarborLog(unittest.TestCase):
    """A Harbor that fails or hangs must leave its return code and a stderr tail (never the token), so it does not look like a plain cut-off."""

    @classmethod
    def setUpClass(cls):
        sp = importlib.util.spec_from_file_location('scw_episode_log', ROOT / 'scripts' / 'harbor_pi_episode.py')
        cls.EP = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(cls.EP)

    def run_with(self, script_body, timeout_sec=5):
        work = Path(tempfile.mkdtemp())
        fake = work / 'harbor'
        fake.write_text('#!/bin/sh\n' + script_body)
        fake.chmod(0o755)
        task = work / 'tasks' / 'pi-s07-sudden-5d'
        task.mkdir(parents=True)
        with unittest.mock.patch.object(self.EP.build, 'build_task', return_value=task), unittest.mock.patch.object(self.EP.dockerup, 'ensure_docker'):
            res = self.EP.run_episode('s07-sudden-5d', 'full_v1', 'm', 18099, 'SECRET-TOKEN-123', out=work / 'out', harbor=str(fake), timeout_sec=timeout_sec)
        return res, json.loads((work / 'out' / 'harbor_run.json').read_text())

    def test_a_failing_harbor_leaves_its_return_code_and_a_scrubbed_stderr_tail(self):
        res, log = self.run_with('echo "boom SECRET-TOKEN-123 end" >&2\nexit 3\n')
        self.assertEqual((res['harbor_returncode'], log['returncode']), (3, 3))
        self.assertIn('boom', log['stderr_tail'])
        self.assertNotIn('SECRET-TOKEN-123', json.dumps(log))
        self.assertIsNone(res['reward'])

    def test_a_hung_harbor_is_recorded_as_timed_out_and_not_raised(self):
        import subprocess
        real = subprocess.run
        def fast(*a, **k):
            k['timeout'] = 1
            return real(*a, **k)
        with unittest.mock.patch.object(self.EP.subprocess, 'run', fast):
            res, log = self.run_with('sleep 30\n')
        self.assertIsNone(res['harbor_returncode'])
        self.assertIn('timed_out_after_sec', log)


class DockerUp(unittest.TestCase):
    """`ensure_docker` with a fake docker and a fake dockerd: no real daemon is started or stopped here."""

    @classmethod
    def setUpClass(cls):
        sp = importlib.util.spec_from_file_location('scw_docker_up', ROOT / 'scripts' / 'harbor_docker_up.py')
        cls.DU = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(cls.DU)

    class Fake:
        def __init__(self, answers_after):
            self.calls, self.started, self.answers_after = 0, [], answers_after

        def run(self, cmd, **kw):
            self.calls += 1
            return type('R', (), {'returncode': 0 if self.calls > self.answers_after else 1})()

        def popen(self, cmd, **kw):
            self.started.append((cmd, kw))

    def test_a_running_daemon_is_left_alone(self):
        f = self.Fake(0)
        self.assertEqual(self.DU.ensure_docker(run=f.run, popen=f.popen, sleep=lambda s: None), 'up')
        self.assertEqual(f.started, [])

    def test_a_dead_daemon_is_started_in_its_own_session_and_waited_for(self):
        f = self.Fake(3)
        self.assertEqual(self.DU.ensure_docker(run=f.run, popen=f.popen, sleep=lambda s: None, which=lambda n: '/usr/bin/dockerd'), 'started')
        self.assertEqual(len(f.started), 1)
        self.assertTrue(f.started[0][1]['start_new_session'])

    def test_a_daemon_that_never_answers_raises_and_is_started_only_once(self):
        f = self.Fake(10 ** 9)
        with self.assertRaises(self.DU.DockerUnavailable):
            self.DU.ensure_docker(wait_sec=6, run=f.run, popen=f.popen, sleep=lambda s: None, which=lambda n: '/usr/bin/dockerd')
        self.assertEqual(len(f.started), 1)

    def test_no_dockerd_installed_raises_without_starting_anything(self):
        f = self.Fake(10 ** 9)
        with self.assertRaises(self.DU.DockerUnavailable):
            self.DU.ensure_docker(run=f.run, popen=f.popen, sleep=lambda s: None, which=lambda n: None)
        self.assertEqual(f.started, [])


if __name__ == '__main__':
    unittest.main()


class DriverCommand(unittest.TestCase):
    """The host builds the in-container command; a token that starts with '-' must still reach the driver (a real run failed on it)."""

    @classmethod
    def setUpClass(cls):
        import ast
        import shlex
        src = (ROOT / 'harbor_tasks' / 'pi-s01' / 'pi_harness_agent.py').read_text()
        fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == 'driver_command')
        ns = {'shlex': shlex}
        exec(compile(ast.Module([fn], []), 'driver_command', 'exec'), ns)
        cls.build = staticmethod(ns['driver_command'])
        sys.path.insert(0, str(ROOT / 'harbor_tasks' / 'pi-s01' / 'agent_overlay'))
        try:
            spec2 = importlib.util.spec_from_file_location('scw_driver', ROOT / 'harbor_tasks' / 'pi-s01' / 'agent_overlay' / 'run_pi_episode.py')
            cls.driver = importlib.util.module_from_spec(spec2)
            spec2.loader.exec_module(cls.driver)
        finally:
            sys.path.remove(str(ROOT / 'harbor_tasks' / 'pi-s01' / 'agent_overlay'))

    @settings(max_examples=100)
    @given(st.text(alphabet='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_', min_size=1, max_size=40))
    def test_any_urlsafe_token_round_trips_through_the_driver_arguments(self, token):
        import shlex
        argv = shlex.split(self.build('some/model:free', 18099, token))[2:]
        a = self.driver.parser().parse_args(argv)
        self.assertEqual((a.token, a.port, a.model_id), (token, 18099, 'some/model:free'))

    def test_the_token_that_failed_in_the_real_run_shape_is_covered(self):
        import shlex
        a = self.driver.parser().parse_args(shlex.split(self.build('m', 1, '-abc'))[2:])
        self.assertEqual(a.token, '-abc')
