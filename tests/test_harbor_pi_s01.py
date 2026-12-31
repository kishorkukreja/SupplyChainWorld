"""Stock Pi inside a sealed Harbor container on S01 (generated tasks, one per fixture; harbor_tasks/pi-s01 is the template).

What is proved here, in the order the testing rule asks for:
* Property: any single value change in the recorded Pi run's world history or scorecard is rejected by the verifier code.
* Fuzz: the generated tasks never carry a hidden value into the agent-readable folder; garbage records give reward 0.
* End to end (needs `harbor` and Docker, and Pi's packages from the lockfile; skipped, and reported as skipped, otherwise): real Pi
  plays a whole episode in the container through the real model shim on the host, the verifier agrees with the checker called from
  the repository, an idle run is rejected, the agent user is refused every hidden path and has no route to the outside network,
  and the model-side key appears in no file the container or the job wrote.
The model is a scripted STAND-IN behind the real shim. Nothing here says anything about model ability. Numbers are PROVISIONAL.
"""
import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from hypothesis import given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import dynamic_demo_v7 as demo
from supplychainworld import harness_config as hc
from supplychainworld import harness_model_shim as hm
from supplychainworld.agent_runner_v8 import replay_v8

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'evidence' / 'harbor-pi-s01'
TEMPLATE = ROOT / 'harbor_tasks' / 'pi-s01'


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(path).parent))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(Path(path).parent))
    return mod


BUILD = _load(ROOT / 'scripts' / 'harbor_pi_build.py', 'scw_pi_build')
CHECK = _load(ROOT / 'harbor_tasks' / 's01-v07-warned-delayed' / 'tests' / 'check.py', 'scw_pi_check')
FIXTURES = BUILD.fixtures('v07')
FIXTURE = next(f for f in FIXTURES if f['fixture_id'] == 's07-warned-delayed-10d')
MOCK_KEY = 'mock-key-held-by-host'


def episode(run):
    return json.loads((EVIDENCE / run / 'episode.json').read_text())


def verdict_of(ep):
    with tempfile.TemporaryDirectory() as d:
        Path(d, 'episode.json').write_text(json.dumps(ep))
        return CHECK.verdict_for(d, FIXTURE)[0]


PLAY = episode('play')


class GeneratedTasks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix='scw-pi-struct-'))
        assert BUILD.main(['--out', str(cls.out), '--skip-pi-modules']) == 0
        cls.tasks = sorted(p for p in cls.out.iterdir() if p.is_dir())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_one_task_per_fixture(self):
        self.assertEqual(sorted(t.name for t in self.tasks), sorted('pi-' + f['fixture_id'] for f in FIXTURES))
        self.assertEqual(len(self.tasks), 5)

    def test_nothing_hidden_is_in_the_agent_readable_folder(self):
        hidden = [f['scenario']['scenario_id'] for f in FIXTURES] + [f['fixture_id'] for f in FIXTURES] + [
            'delayed_arrival_day', 'delay_outcome', 'fixtures/dynamic']
        for task in self.tasks:
            agent = task / 'environment' / 'agent'
            for path in agent.rglob('*'):
                if path.is_file():
                    self.assertFalse(path.suffix == '.py' and path.name.startswith(('dynamic', 'world_', 'agent_runner')), path)
                    text = path.read_text(errors='ignore')
                    for h in hidden:
                        self.assertNotIn(h, text, (task.name, path.name, h))

    def test_the_world_folder_is_root_only_and_the_agent_folder_is_not_the_world(self):
        dockerfile = (self.tasks[0] / 'environment' / 'Dockerfile').read_text()
        self.assertIn('chmod -R go-rwx /opt/scw', dockerfile)
        self.assertIn('COPY world /opt/scw', dockerfile)
        self.assertNotIn('/opt/agent', dockerfile.split('COPY world')[1].split('chmod')[0])

    def test_the_container_has_no_network_device_and_one_socket_folder(self):
        compose = (self.tasks[0] / 'environment' / 'docker-compose.yaml').read_text()
        self.assertIn('network_mode: none', compose)
        self.assertEqual(compose.count('/run/scw-host'), 1)
        self.assertIn('user = "agent"', (self.tasks[0] / 'task.toml').read_text())

    def test_the_verifier_folder_holds_only_the_independent_checker_and_its_one_fixture(self):
        for task in self.tasks:
            mods = sorted(p.name for p in (task / 'tests' / 'scw_verifier').glob('*.py'))
            self.assertTrue(all(m == '__init__.py' or m.startswith('dynamic_verifier_') for m in mods), mods)
            for path in (task / 'tests' / 'scw_verifier').glob('*.py'):
                for node in ast.walk(ast.parse(path.read_text())):
                    if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None:
                        self.assertTrue(all(a.name.startswith('dynamic_verifier_') for a in node.names), path.name)
            fixture = json.loads((task / 'tests' / 'fixture.json').read_text())
            self.assertEqual('pi-' + fixture['fixture_id'], task.name)

    def test_world_options_follow_the_harness_defaults_and_the_version_is_a_setting(self):
        opts = json.loads((self.tasks[0] / 'environment' / 'world' / 'options.json').read_text())
        self.assertEqual(opts['tool_set'], hc.validate_switches(None)['tool_set'])
        self.assertEqual((opts['hooks_before'], opts['domain_tools']), (False, False))
        self.assertIn('v07', BUILD.WORLD_VERSIONS)
        with self.assertRaises(SystemExit):
            BUILD.main(['--world-version', 'v99'])

    def test_generation_is_deterministic(self):
        other = Path(tempfile.mkdtemp(prefix='scw-pi-struct2-'))
        try:
            BUILD.main(['--out', str(other), '--skip-pi-modules', '--fixture', FIXTURE['fixture_id']])
            a, b = self.out / ('pi-' + FIXTURE['fixture_id']), other / ('pi-' + FIXTURE['fixture_id'])
            files = sorted(p.relative_to(a) for p in a.rglob('*') if p.is_file())
            self.assertEqual(files, sorted(p.relative_to(b) for p in b.rglob('*') if p.is_file()))
            for f in files:
                self.assertEqual((a / f).read_bytes(), (b / f).read_bytes(), f)
        finally:
            shutil.rmtree(other, ignore_errors=True)


class ModelRoute(unittest.TestCase):
    """The model side stays on the host and under the existing guards."""

    def test_a_paid_or_unknown_openrouter_model_cannot_be_in_the_plan(self):
        for bad in ('openai/gpt-5', 'some/model', 'nvidia/nemotron-3-ultra-550b-a55b'):
            with self.assertRaises(Exception):
                hm.Plan([{'id': bad, 'provider': 'openrouter'}], cap_inr=1.0, max_requests=10)

    def test_the_stand_in_plan_is_free_and_capped(self):
        tree = ast.parse((TEMPLATE / 'pi_harness_agent.py').read_text())      # the agent module needs Harbor to import; read its constant
        model = next(n.value.value for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == 'MODEL')
        plan = hm.Plan([{'id': model, 'provider': 'openrouter'}], cap_inr=1.0, max_requests=20, max_output_tokens=8192)
        self.assertIn(model, plan.models)
        self.assertTrue(model.endswith(':free'))

    def test_the_agent_side_files_contain_no_key_and_no_provider_url(self):
        for path in (TEMPLATE / 'agent_overlay').glob('*.py'):
            text = path.read_text()
            for word in ('API_KEY', 'openrouter.ai', 'api.sarvam.ai', 'integrate.api.nvidia.com', 'SARVAM'):
                self.assertNotIn(word, text, (path.name, word))


def _leaf_paths(node, prefix=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _leaf_paths(v, prefix + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _leaf_paths(v, prefix + (i,))
    else:
        yield prefix


LEAVES = {n: sorted(set(_leaf_paths(PLAY[n])), key=repr) for n in ('history', 'scorecard')}


def _bump(node):
    return (not node) if isinstance(node, bool) else node + 1 if isinstance(node, (int, float)) else node + 'x' if isinstance(node, str) else 1


class RecordedPiRuns(unittest.TestCase):
    def test_the_recorded_verdict_is_the_one_the_verifier_code_gives_now(self):
        self.assertEqual(verdict_of(PLAY), json.loads((EVIDENCE / 'play' / 'reward.json').read_text()))
        self.assertEqual(verdict_of(PLAY)['reward'], 1)

    def test_the_pi_run_replays_on_a_fresh_world_and_matches_the_scripted_baseline_numbers(self):
        ok, diffs = replay_v8(PLAY['transcript'], demo.factory(FIXTURE))
        self.assertTrue(ok, diffs)
        harbor_s01 = json.loads((ROOT / 'evidence' / 'harbor-s01-trial' / 'oracle' / 'reward.json').read_text())
        out = verdict_of(PLAY)
        for k in ('net_cost', 'service_penalties', 'delivered_total', 'on_time_units'):
            self.assertEqual(out[k], harbor_s01[k], k)       # same calls, same world, whether through Pi or the plain CLI

    def test_the_idle_run_is_rejected(self):
        out = verdict_of(episode('idle'))
        self.assertEqual((out['reward'], out['completed']), (0, 0))

    def test_the_agent_user_was_refused_every_hidden_path_and_had_no_outside_route(self):
        for run in ('play', 'idle'):
            probe = json.loads((EVIDENCE / run / 'probe.json').read_text())
            self.assertNotEqual(probe['uid'], 0)
            self.assertNotIn('READABLE', probe['paths'].values())
            self.assertNotEqual(probe['outside_network'], 'REACHABLE')
            self.assertGreaterEqual(len(probe['paths']), 8)

    def test_the_shim_on_the_host_saw_every_model_request_and_refused_none_at_zero_cost(self):
        acc = json.loads((EVIDENCE / 'play' / 'shim_accounting.json').read_text())
        self.assertGreater(acc['openrouter']['requests'], 20)
        self.assertEqual((acc['openrouter']['refused'], acc['openrouter']['usd_ceiling']), (0, 0.0))
        self.assertEqual(acc['sarvam']['requests'], 0)

    def test_no_record_in_the_evidence_holds_the_model_side_key(self):
        for path in EVIDENCE.rglob('*'):
            if path.is_file():
                self.assertNotIn(MOCK_KEY, path.read_text(errors='ignore'), path)

    @settings(max_examples=120)
    @given(st.sampled_from(['history', 'scorecard']), st.data())
    def test_any_single_value_change_in_the_world_record_is_rejected(self, name, data):
        path = data.draw(st.sampled_from(LEAVES[name]))
        ep = deepcopy(PLAY)
        node = ep[name]
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = _bump(node[path[-1]])
        self.assertEqual(verdict_of(ep)['reward'], 0, (name, path))

    @settings(max_examples=40)
    @given(st.dictionaries(st.sampled_from(['transcript', 'history', 'scorecard', 'fixture_id']), st.none() | st.integers() | st.text(max_size=5), max_size=4))
    def test_a_garbage_episode_file_gives_zero_and_never_raises(self, blob):
        self.assertEqual(verdict_of(blob)['reward'], 0)


HARBOR = os.environ.get('SCW_HARBOR_BIN') or shutil.which('harbor')


def _docker_up():
    try:
        return subprocess.run(['docker', 'info'], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(HARBOR and _docker_up() and shutil.which('npm'), 'needs the harbor command (or SCW_HARBOR_BIN), Docker and npm')
class RealContainerRun(unittest.TestCase):
    """Real Pi in a real sealed container, through the real shim on the host, with a scripted stand-in model. Slow (about a minute each)."""

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix='scw-pi-e2e-'))
        cls.sock = cls.work / 'sock'
        cls.sock.mkdir()
        cls.sock.chmod(0o777)
        assert BUILD.main(['--out', str(cls.work / 'tasks'), '--fixture', FIXTURE['fixture_id']]) == 0
        cls.task = cls.work / 'tasks' / ('pi-' + FIXTURE['fixture_id'])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def run_mode(self, mode):
        env = dict(os.environ, SCW_STANDIN=mode, SCW_REPO_ROOT=str(ROOT), SCW_SOCKET_DIR=str(self.sock),
                   PYTHONPATH=os.pathsep.join([str(self.task), str(ROOT / 'src')]))
        before = set((self.work / 'jobs').glob('*/*/verifier')) if (self.work / 'jobs').exists() else set()
        proc = subprocess.run([HARBOR, 'run', '-p', str(self.task), '--agent', 'pi_harness_agent:PiHarnessAgent', '-o',
                               str(self.work / 'jobs')], env=env, capture_output=True, text=True, timeout=1500)
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-2000:])
        trial = sorted(set((self.work / 'jobs').glob('*/*/verifier')) - before)[0].parent
        return trial, json.loads((trial / 'verifier' / 'reward.json').read_text())

    def test_real_pi_plays_a_valid_episode_and_idle_is_rejected(self):
        trial, reward = self.run_mode('play')
        self.assertEqual(reward, json.loads((EVIDENCE / 'play' / 'reward.json').read_text()))
        ep = json.loads((trial / 'artifacts' / 'logs' / 'artifacts' / 'world' / 'episode.json').read_text())
        self.assertEqual(verdict_of(ep), reward)                  # container verdict == checker called from the repository
        self.assertEqual(ep['history'], PLAY['history'])           # the same scripted calls reproduce the same world through Pi
        probe = json.loads((trial / 'agent' / 'probe.json').read_text())
        self.assertNotIn('READABLE', probe['paths'].values())
        self.assertNotEqual(probe['outside_network'], 'REACHABLE')
        for path in trial.rglob('*'):                              # the model-side key never reached anything the container or job wrote
            if path.is_file() and path.stat().st_size < 5_000_000:
                self.assertNotIn(MOCK_KEY, path.read_text(errors='ignore'), path)
        _, idle = self.run_mode('idle')
        self.assertEqual((idle['reward'], idle['completed']), (0, 0))


if __name__ == '__main__':
    unittest.main()
