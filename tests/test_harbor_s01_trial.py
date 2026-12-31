"""Harbor trial around S01 v0.7 (issue #90): the task folder, the recorded runs, and the real container run.

Layers, in the order the testing rule asks for:

* Property tests (Hypothesis): any mutation of a recorded valid run's world history or scorecard, or of what the agent
  was shown, is rejected by the container verdict code (`tests/check.py` in the task), or is a no-op.
* Fuzz tests: missing, empty, non-JSON and arbitrary-JSON run records give reward 0 and never raise.
* End-to-end (needs the `harbor` command and Docker; skipped, and reported as skipped, when either is missing): the real
  task runs in containers with a scripted stand-in agent, the agent cannot read the hidden files, a run that does nothing
  is rejected, a tampered record is rejected in the verifier container, and the container verdict equals the checker
  called straight from the repository on the same record.
* Example tests: the task folder is in sync with the repository sources, the copied checker imports no simulator code,
  nothing agent-visible names a hidden value.

Scripted agents are not models. Nothing here says anything about model ability. Numbers are PROVISIONAL.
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
from support.fuzz import json_blobs
from supplychainworld import dynamic_demo_v7 as demo
from supplychainworld import dynamic_verifier_v7 as vf7
from supplychainworld.agent_runner_v7 import replay_v7

ROOT = Path(__file__).resolve().parents[1]
TASK = ROOT / 'harbor_tasks' / 's01-v07-warned-delayed'
EVIDENCE = ROOT / 'evidence' / 'harbor-s01-trial'
FIXTURE = json.loads((TASK / 'tests' / 'fixture.json').read_text())


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(path).parent))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(Path(path).parent))
    return mod


CHECK = _load(TASK / 'tests' / 'check.py', 'scw_harbor_check')
BUILD = _load(ROOT / 'scripts' / 'harbor_s01_build.py', 'scw_harbor_build')


def record(run):
    return {n: json.loads((EVIDENCE / run / 'world' / (n + '.json')).read_text()) for n in ('transcript', 'history', 'scorecard')}


def verdict_of(rec):
    with tempfile.TemporaryDirectory() as d:
        for n, obj in rec.items():
            Path(d, n + '.json').write_text(json.dumps(obj))
        return CHECK.verdict_for(d, FIXTURE)[0]


ORACLE = record('oracle')


class TaskFolder(unittest.TestCase):
    def test_copies_in_the_task_equal_the_repository_sources(self):
        self.assertEqual(BUILD.main(['--check']), 0)

    def test_the_copied_checker_imports_no_simulator_code(self):
        for path in (TASK / 'tests' / 'scw_verifier').glob('*.py'):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and node.level == 1:
                    names = [a.name for a in node.names] if node.module is None else [node.module]
                    for n in names:
                        self.assertTrue(n.startswith('dynamic_verifier_'), (path.name, n))
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn('supplychainworld', node.module or '', path.name)
                elif isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertNotIn('supplychainworld', a.name, path.name)

    def test_nothing_the_agent_can_see_names_a_hidden_value(self):
        hidden = [FIXTURE['scenario']['scenario_id'], 'delayed_arrival_day', 'delay_outcome', 'fixture.json']
        visible = [TASK / 'instruction.md', TASK / 'environment' / 'scw', *(TASK / 'solution').glob('*')]
        for path in visible:
            text = path.read_text()
            for h in hidden:
                if path.name == 'policy.py' and h == 'fixture.json':
                    continue    # the probe lists /tests/fixture.json to show it is unreadable
                self.assertNotIn(h, text, (path.name, h))

    def test_the_task_does_not_give_the_agent_network_or_root(self):
        toml = (TASK / 'task.toml').read_text()
        self.assertIn('user = "agent"', toml)
        self.assertEqual(toml.count('network_mode = "no-network"'), 3)
        dockerfile = (TASK / 'environment' / 'Dockerfile').read_text()
        self.assertIn('chmod -R go-rwx /opt/scw', dockerfile)

    def test_the_hidden_fixture_is_only_in_the_world_and_verifier_folders(self):
        holders = sorted(p.relative_to(TASK).as_posix() for p in TASK.rglob('*') if p.is_file()
                         and FIXTURE['scenario']['scenario_id'] in p.read_text(errors='ignore'))
        self.assertEqual(holders, ['environment/scenario.json', 'tests/fixture.json'])


class RecordedRuns(unittest.TestCase):
    def test_the_recorded_container_verdict_is_the_one_the_verifier_code_gives_now(self):
        out = verdict_of(ORACLE)
        recorded = json.loads((EVIDENCE / 'oracle' / 'reward.json').read_text())
        self.assertEqual(out, recorded)
        self.assertEqual(out['reward'], 1)

    def test_container_verdict_matches_the_checker_called_from_the_repository(self):
        t = ORACLE['transcript']
        report = vf7.verify_run(FIXTURE['scenario'], ORACLE['history'], t, horizon_days=FIXTURE['horizon_days'],
                                scorecard=ORACLE['scorecard'])
        self.assertTrue(report.feasible, report.codes())
        out = verdict_of(ORACLE)
        self.assertEqual(out['net_cost'], report.scorecard['cost']['net_cost'])
        self.assertEqual(out['service_penalties'], report.scorecard['cost']['service_penalties'])
        self.assertEqual(out['delivered_total'], report.scorecard['service']['delivered_total'])
        self.assertEqual(out['on_time_units'], report.scorecard['service']['on_time_units'])

    def test_the_recorded_run_replays_exactly_on_a_fresh_world(self):
        ok, diffs = replay_v7(ORACLE['transcript'], demo.factory(FIXTURE))
        self.assertTrue(ok, diffs)

    def test_the_run_that_did_nothing_is_rejected(self):
        out = verdict_of(record('nop'))
        self.assertEqual((out['reward'], out['completed']), (0, 0))
        self.assertEqual(out, json.loads((EVIDENCE / 'nop' / 'reward.json').read_text()))

    def test_a_forged_pass_flag_is_ignored(self):
        rec = deepcopy(ORACLE)
        rec['transcript']['passed'] = True
        rec['scorecard']['verified'] = True
        self.assertEqual(verdict_of(rec)['reward'], 1)         # ignored, not trusted (and not needed)
        bad = deepcopy(rec)
        bad['scorecard']['cost']['net_cost'] += 1
        self.assertEqual(verdict_of(bad)['reward'], 0)

    def test_the_agent_could_read_none_of_the_hidden_files(self):
        probe = json.loads((EVIDENCE / 'oracle' / 'probe.json').read_text())
        self.assertNotEqual(probe['uid'], 0)
        self.assertNotIn('READABLE', probe['paths'].values())
        self.assertGreaterEqual(len(probe['paths']), 6)
        self.assertNotEqual(probe['outside_network'], 'REACHABLE')

    def test_the_container_has_no_network_device_whatever_harbor_does(self):
        self.assertIn('network_mode: none', (TASK / 'environment' / 'docker-compose.yaml').read_text())


def _leaf_paths(node, prefix=()):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _leaf_paths(v, prefix + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _leaf_paths(v, prefix + (i,))
    else:
        yield prefix


LEAVES = {n: sorted(set(_leaf_paths(ORACLE[n])), key=repr) for n in ORACLE}


def _set(node, path, value):
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


def _mutation(n, path, rec):
    node = rec[n]
    for key in path:
        node = node[key]
    if isinstance(node, bool):
        return not node
    if isinstance(node, (int, float)):
        return node + 1
    if isinstance(node, str):
        return node + 'x'
    return 1


class TamperedRuns(unittest.TestCase):
    """Property: change any single value in the world history or the scorecard of a valid run and the verdict is 0."""

    @settings(max_examples=150)
    @given(st.sampled_from(['history', 'scorecard']), st.data())
    def test_every_single_value_change_in_history_or_scorecard_is_rejected(self, name, data):
        path = data.draw(st.sampled_from(LEAVES[name]))
        rec = deepcopy(ORACLE)
        _set(rec[name], path, _mutation(name, path, rec) if name != 'x' else None)
        self.assertEqual(verdict_of(rec)['reward'], 0, (name, path))

    @settings(max_examples=100)
    @given(st.sampled_from(sorted(['history', 'scorecard', 'transcript'])), st.integers(min_value=0, max_value=5000))
    def test_truncating_a_record_is_rejected(self, name, cut):
        rec = deepcopy(ORACLE)
        node = rec[name]
        if name == 'transcript':
            attempts = node['attempts']
            node['attempts'] = attempts[:min(cut % len(attempts), len(attempts) - 1)]
        elif isinstance(node, list):
            rec[name] = node[:min(cut % len(node), len(node) - 1)]
        else:
            keys = sorted(node)
            del node[keys[cut % len(keys)]]
        self.assertEqual(verdict_of(rec)['reward'], 0, (name, cut))

    @settings(max_examples=60)
    @given(st.data())
    def test_changing_what_the_agent_was_shown_is_rejected(self, data):
        i = data.draw(st.integers(min_value=0, max_value=len(ORACLE['transcript']['attempts']) - 1))
        key = data.draw(st.sampled_from(['view_before', 'observation']))
        paths = sorted(set(_leaf_paths(ORACLE['transcript']['attempts'][i][key])), key=repr)
        path = data.draw(st.sampled_from(paths))
        rec = deepcopy(ORACLE)
        target = {'t': rec['transcript']['attempts'][i][key]}
        _set(target, ('t',) + path, _mutation('transcript', ('attempts', i, key) + path, rec))
        self.assertEqual(verdict_of(rec)['reward'], 0, (i, key, path))


class FuzzedRecords(unittest.TestCase):
    @settings(max_examples=120)
    @given(st.dictionaries(st.sampled_from(['transcript', 'history', 'scorecard']), json_blobs, max_size=3))
    def test_arbitrary_json_records_give_zero_and_never_raise(self, blobs):
        with tempfile.TemporaryDirectory() as d:
            for n, obj in blobs.items():
                Path(d, n + '.json').write_text(json.dumps(obj))
            out, verdict = CHECK.verdict_for(d, FIXTURE)
        self.assertEqual(out['reward'], 0)

    @settings(max_examples=60)
    @given(st.sampled_from(['transcript', 'history', 'scorecard']), st.binary(max_size=200))
    def test_non_json_bytes_in_any_file_give_zero_and_never_raise(self, name, junk):
        with tempfile.TemporaryDirectory() as d:
            for n, obj in ORACLE.items():
                Path(d, n + '.json').write_text(json.dumps(obj))
            Path(d, name + '.json').write_bytes(junk)
            out, _ = CHECK.verdict_for(d, FIXTURE)
        self.assertEqual(out['reward'], 0)

    def test_missing_directory_or_files_give_zero(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(CHECK.verdict_for(d, FIXTURE)[0]['reward'], 0)
            self.assertEqual(CHECK.verdict_for(os.path.join(d, 'nope'), FIXTURE)[0]['reward'], 0)


HARBOR = os.environ.get('SCW_HARBOR_BIN') or shutil.which('harbor')


def _docker_up():
    try:
        return subprocess.run(['docker', 'info'], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@unittest.skipUnless(HARBOR and _docker_up(), 'needs the harbor command (or SCW_HARBOR_BIN) and a running Docker')
class RealContainerRun(unittest.TestCase):
    """The real task in real containers. Slow (about a minute each); uses no model and no network."""

    @classmethod
    def setUpClass(cls):
        cls.jobs = tempfile.mkdtemp(prefix='scw-harbor-')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.jobs, ignore_errors=True)

    def run_agent(self, agent):
        before = set(Path(self.jobs).glob('*/*/verifier'))
        proc = subprocess.run([HARBOR, 'run', '-p', str(TASK), '-a', agent, '-o', self.jobs], capture_output=True,
                              text=True, timeout=900)
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-2000:])
        new = sorted(set(Path(self.jobs).glob('*/*/verifier')) - before)
        self.assertEqual(len(new), 1)
        trial = new[0].parent
        return trial, json.loads((trial / 'verifier' / 'reward.json').read_text())

    def test_oracle_agent_gets_a_valid_verdict_equal_to_the_recorded_one_and_sees_no_hidden_file(self):
        trial, reward = self.run_agent('oracle')
        self.assertEqual(reward, json.loads((EVIDENCE / 'oracle' / 'reward.json').read_text()))
        probe = json.loads((trial / 'agent' / 'probe.json').read_text())
        self.assertNotIn('READABLE', probe['paths'].values())
        rec = {n: json.loads((trial / 'artifacts' / 'logs' / 'artifacts' / 'world' / (n + '.json')).read_text())
               for n in ('transcript', 'history', 'scorecard')}
        self.assertEqual(verdict_of(rec), reward)                 # container verdict == checker from the repository
        ok, diffs = replay_v7(rec['transcript'], demo.factory(FIXTURE))
        self.assertTrue(ok, diffs)
        self.assertEqual(rec['history'], ORACLE['history'])       # the same scripted agent reproduces the same world

    def test_an_agent_that_does_nothing_is_rejected(self):
        _, reward = self.run_agent('nop')
        self.assertEqual((reward['reward'], reward['completed']), (0, 0))

    def test_a_tampered_record_is_rejected_by_the_verifier_container(self):
        image = 'scw-harbor-verifier-test'
        subprocess.run(['docker', 'build', '-q', '-t', image, str(TASK / 'tests')], check=True, capture_output=True)
        rec = deepcopy(ORACLE)
        rec['history'][3]['state']['penalties'] = rec['history'][3]['state'].get('penalties', 0) + 5
        with tempfile.TemporaryDirectory() as d:
            rec_dir, out_dir = Path(d, 'rec'), Path(d, 'out')
            rec_dir.mkdir(), out_dir.mkdir()
            out_dir.chmod(0o777)
            for n, obj in rec.items():
                (rec_dir / (n + '.json')).write_text(json.dumps(obj))
            subprocess.run(['docker', 'run', '--rm', '--network', 'none', '-v', f'{rec_dir}:/logs/artifacts/world:ro',
                            '-v', f'{out_dir}:/logs/verifier', image, 'bash', '/tests/test.sh'], check=True,
                           capture_output=True)
            self.assertEqual(json.loads((out_dir / 'reward.json').read_text())['reward'], 0)


if __name__ == '__main__':
    unittest.main()
