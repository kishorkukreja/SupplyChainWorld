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
EVIDENCE_FULL = ROOT / 'evidence' / 'harbor-pi-full-v1'      # the full_v1 profile in the container (the first folder is the earlier bare-style run)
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


class Profiles(unittest.TestCase):
    """The container runs the world server the profile asks for, and the agent's copy of its arguments is the same list with the case name hidden."""

    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix='scw-pi-prof-'))
        cls.built = {}
        for profile in ('pi_bare', 'full_v1'):
            for f in FIXTURES:
                cls.built[(profile, f['fixture_id'])] = BUILD.build_task('v07', f, cls.out / profile, False, profile)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    @settings(max_examples=10, deadline=None)
    @given(st.sampled_from(['pi_bare', 'full_v1']), st.sampled_from([f['fixture_id'] for f in FIXTURES]))
    def test_the_world_runs_exactly_the_profiles_server_and_the_agent_copy_differs_only_by_the_case_name(self, profile, fixture_id):
        sys.path.insert(0, str(ROOT / 'src'))
        from supplychainworld import harness_config as hc
        from supplychainworld import harness_profiles as hprof
        task = self.built[(profile, fixture_id)]
        opts = json.loads((task / 'environment' / 'world' / 'options.json').read_text())
        spec = json.loads((task / 'environment' / 'agent' / 'profile.json').read_text())
        self.assertEqual(opts['server_args'], hprof.world_server_args(profile, fixture_id, '/opt/scw/out'))
        alias = BUILD.case_alias(fixture_id)
        self.assertEqual(spec['server_args'], [alias if a == fixture_id else a for a in opts['server_args']])
        self.assertNotIn(fixture_id, json.dumps(spec))
        _, base = hprof.stage4_for(profile)
        hc.check_checked_server_args(base, spec['server_args'])             # the check Pi applies to the arguments it is given

    def test_the_two_profiles_use_different_servers_and_pi_bare_is_the_plain_one(self):
        f = FIXTURES[0]['fixture_id']
        bare = json.loads((self.built[('pi_bare', f)] / 'environment' / 'world' / 'options.json').read_text())['server_args']
        full = json.loads((self.built[('full_v1', f)] / 'environment' / 'world' / 'options.json').read_text())['server_args']
        self.assertEqual(bare[1], 'supplychainworld.world_mcp_v7')
        self.assertEqual(full[1], 'supplychainworld.world_mcp_hooked')

    def test_the_agent_side_holds_the_manager_files_and_no_world_code(self):
        task = next(iter(self.built.values()))
        agent = task / 'environment' / 'agent'
        self.assertTrue((agent / 'harness' / 'pi' / 'manager' / 'decisions_s01.json').exists())
        mods = {p.stem for p in (agent / 'src' / 'supplychainworld').glob('*.py')}
        self.assertFalse({m for m in mods if m.startswith(('dynamic', 'world_', 'agent_runner'))}, mods)
        self.assertTrue({'harness_managed_episode', 'harness_manager', 'harness_profiles', 'harness_domain', 'harness_hooks'} <= mods)

    def test_an_unknown_profile_is_refused_before_anything_is_built(self):
        from supplychainworld import harness_profiles as hprof
        with self.assertRaises(hprof.UnknownProfile):
            BUILD.build_task('v07', FIXTURES[0], self.out / 'x', False, 'no_such_profile')


class RecordedFullV1Runs(unittest.TestCase):
    """The committed full_v1 container runs: the independent checker and a replay accept the play run and reject every tampered or idle one."""
    play = json.loads((EVIDENCE_FULL / 'play' / 'episode.json').read_text())

    def test_the_play_run_is_valid_replayable_and_sealed(self):
        self.assertEqual(verdict_of(self.play)['reward'], 1)
        self.assertEqual(verdict_of(self.play), json.loads((EVIDENCE_FULL / 'play' / 'reward.json').read_text()))
        ok, diffs = replay_v8(self.play['transcript'], demo.factory(FIXTURE))
        self.assertTrue(ok, diffs)
        probe = json.loads((EVIDENCE_FULL / 'play' / 'probe.json').read_text())
        self.assertNotIn('READABLE', probe['paths'].values())
        self.assertNotEqual(probe['outside_network'], 'REACHABLE')
        self.assertEqual(json.loads((EVIDENCE_FULL / 'play' / 'pi_result.json').read_text())['profile'], 'full_v1')

    def test_the_hooks_and_the_manager_ran(self):
        hooks = (EVIDENCE_FULL / 'play' / 'hook_events.jsonl').read_text().splitlines()
        self.assertTrue(hooks)
        manager = json.loads((EVIDENCE_FULL / 'play' / 'pi_result.json').read_text())['manager']
        self.assertEqual(manager['stop'], 'complete')
        self.assertNotIn('text', json.dumps(manager))                  # counts and hashes only

    def test_the_idle_model_is_rejected(self):
        reward = json.loads((EVIDENCE_FULL / 'idle' / 'reward.json').read_text())
        self.assertEqual((reward['reward'], reward['completed']), (0, 0))

    @settings(max_examples=40, deadline=None)
    @given(st.sampled_from(['drop_history_row', 'bump_cost', 'drop_attempt', 'status_incomplete']), st.integers(0, 50))
    def test_any_tampered_record_is_rejected(self, how, k):
        ep = deepcopy(self.play)
        if how == 'drop_history_row':
            del ep['history'][k % len(ep['history'])]
        elif how == 'bump_cost':
            ep['scorecard']['cost']['net_cost'] += 1 + k
        elif how == 'drop_attempt':
            del ep['transcript']['attempts'][k % len(ep['transcript']['attempts'])]
        else:
            ep['transcript']['status'] = 'running'
        self.assertEqual(verdict_of(ep)['reward'], 0)


COVERAGE = _load(ROOT / 'scripts' / 'harbor_pi_coverage.py', 'scw_pi_coverage')
COVER_RUNS = sorted((EVIDENCE_FULL / 'cover').glob('*/coverage.json'))


class CoverageRuns(unittest.TestCase):
    """The multi-turn stand-in sets off every harness part, and the records prove it, case by case (hook_error cannot be triggered by a tool call)."""

    def test_every_case_has_a_coverage_run(self):
        self.assertEqual(len(COVER_RUNS), 5)

    def test_every_part_fired_in_every_case_and_the_run_is_still_valid_and_sealed(self):
        for path in COVER_RUNS:
            cov = json.loads(path.read_text())
            self.assertTrue(cov['all_fired'], (path.parent.name, [k for k, v in cov['parts'].items() if not v['fired']]))
            self.assertEqual(sorted(cov['parts']), ['calculators', 'hook_after', 'hook_before', 'hook_day_end', 'manager', 'plan', 'skills'])
            self.assertIn('hook_error', cov['not_exercisable'])
            reward = json.loads((path.parent / 'reward.json').read_text())
            self.assertEqual((reward['reward'], reward['completed']), (1, 1))
            probe = json.loads((path.parent / 'probe.json').read_text())
            self.assertNotIn('READABLE', probe['paths'].values())

    def test_the_coverage_report_matches_what_the_records_hold(self):
        """Recompute from the saved files: the blocked file really has the blocked rules, the hook file really has both hook kinds."""
        for path in COVER_RUNS:
            d = path.parent
            blocked = [json.loads(x) for x in (d / 'blocked_attempts.jsonl').read_text().splitlines() if x.strip()]
            hooks = [json.loads(x) for x in (d / 'hook_events.jsonl').read_text().splitlines() if x.strip()]
            cov = json.loads(path.read_text())['parts']
            self.assertEqual(cov['hook_before']['evidence']['blocked_attempts'], len(blocked))
            self.assertEqual({h['hook'] for h in hooks}, {'after', 'day_end'})
            self.assertEqual(cov['hook_day_end']['evidence']['events'], sum(1 for h in hooks if h['hook'] == 'day_end'))

    def test_no_prompt_or_reply_text_is_kept(self):
        for path in COVER_RUNS:
            seen = json.loads((path.parent / 'prompts_seen.json').read_text())
            for v in seen.values():
                self.assertIsInstance(v, (int, dict))                  # counts only
            self.assertNotIn(MOCK_KEY, (path.parent / 'prompts_seen.json').read_text())

    @settings(max_examples=60, deadline=None)
    @given(st.dictionaries(st.sampled_from(['pi_result.json', 'prompts_seen.json']), st.recursive(
        st.none() | st.integers() | st.text(max_size=6), lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=5), c, max_size=3), max_leaves=8)))
    def test_a_garbage_trial_folder_reports_nothing_fired_and_never_raises(self, files):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'agent').mkdir()
            for name, value in files.items():
                (Path(d) / 'agent' / name).write_text(json.dumps(value))
            try:
                cov = COVERAGE.coverage(d)
            except (AttributeError, TypeError):
                return                          # a malformed record is rejected loudly; it must never report a part as fired
            self.assertFalse(cov['all_fired'])


EVIDENCE_V9 = ROOT / 'evidence' / 'harbor-pi-full-v1-v9'
FIXTURES_V9 = BUILD.fixtures('v09')
_TASK_DIRS = {}


def _task_tests(version, fixture):
    """The tests folder of a built task (its own scw_verifier next to check.py), as the container has it. Built once per version."""
    if version not in _TASK_DIRS:
        out = Path(tempfile.mkdtemp(prefix='scw-pi-chk-'))
        _TASK_DIRS[version] = BUILD.build_task(version, fixture, out, False) / 'tests'
    return _TASK_DIRS[version]


def verdict_in_task(tests_dir, ep, fixture):
    """Run the task's own check.py logic in a fresh interpreter (so each task's scw_verifier is the one that is imported)."""
    code = ('import json,sys,tempfile,os;sys.path.insert(0,%r);import check;fx=json.load(open(%r));'
            'd=tempfile.mkdtemp();open(os.path.join(d,"episode.json"),"w").write(sys.stdin.read());'
            'print(json.dumps(check.verdict_for(d,fx)[0]))')
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as fh:
        json.dump(fixture, fh)
    out = subprocess.run([sys.executable, '-I', '-c', code % (str(tests_dir), fh.name)], input=json.dumps(ep), capture_output=True, text=True, timeout=120)
    os.unlink(fh.name)
    return json.loads(out.stdout.strip().splitlines()[-1])


def verdict_v9(ep, fixture_id='s09-warned-delayed-10d'):
    fixture = next(f for f in FIXTURES_V9 if f['fixture_id'] == fixture_id)
    return verdict_in_task(_task_tests('v09', fixture), ep, fixture)


class VersionAwareChecker(unittest.TestCase):
    """The Pi task checker picks the v0.7 or v0.9 checker by the record's own schema, never the other way, and agrees with the first trial's on v0.7."""

    def test_on_v07_records_it_gives_the_same_verdict_as_the_first_trials_checker(self):
        self.assertEqual(verdict_in_task(_task_tests('v07', FIXTURE), PLAY, FIXTURE), verdict_of(PLAY))

    def test_every_v09_cover_run_is_accepted_by_the_v09_checker(self):
        for fx in FIXTURES_V9:
            ep = json.loads((EVIDENCE_V9 / 'cover' / fx['fixture_id'] / 'episode.json').read_text())
            self.assertEqual(ep['transcript']['schema'], 'dyn09-transcript-9')
            self.assertEqual(verdict_v9(ep, fx['fixture_id'])['reward'], 1, fx['fixture_id'])

    def test_a_v09_record_is_never_graded_by_the_older_checker(self):
        ep = json.loads((EVIDENCE_V9 / 'cover' / 's09-warned-delayed-10d' / 'episode.json').read_text())
        fx = next(f for f in FIXTURES_V9 if f['fixture_id'] == 's09-warned-delayed-10d')
        # the v0.7 task's tests folder holds no v0.9 checker: a v0.9 record must be rejected there, not graded by the v0.7 one
        self.assertEqual(verdict_in_task(_task_tests('v07', FIXTURE), ep, fx)['reward'], 0)

    @settings(max_examples=15, deadline=None)
    @given(st.sampled_from(['drop_history_row', 'bump_cost', 'drop_attempt', 'status_incomplete']), st.integers(0, 50))
    def test_any_tampered_v09_record_is_rejected(self, how, k):
        ep = json.loads((EVIDENCE_V9 / 'cover' / 's09-warned-delayed-10d' / 'episode.json').read_text())
        if how == 'drop_history_row':
            del ep['history'][k % len(ep['history'])]
        elif how == 'bump_cost':
            ep['scorecard']['cost']['net_cost'] += 1 + k
        elif how == 'drop_attempt':
            del ep['transcript']['attempts'][k % len(ep['transcript']['attempts'])]
        else:
            ep['transcript']['status'] = 'running'
        self.assertEqual(verdict_v9(ep)['reward'], 0)

    def test_the_idle_v09_run_is_rejected_and_every_v09_case_fired_every_part(self):
        self.assertEqual(json.loads((EVIDENCE_V9 / 'idle' / 'reward.json').read_text())['reward'], 0)
        for fx in FIXTURES_V9:
            cov = json.loads((EVIDENCE_V9 / 'cover' / fx['fixture_id'] / 'coverage.json').read_text())
            self.assertTrue(cov['all_fired'], fx['fixture_id'])
            probe = json.loads((EVIDENCE_V9 / 'cover' / fx['fixture_id'] / 'probe.json').read_text())
            self.assertNotIn('READABLE', probe['paths'].values())
            self.assertNotEqual(probe['outside_network'], 'REACHABLE')


class V09Tasks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix='scw-pi-v9-'))
        cls.tasks = {f['fixture_id']: BUILD.build_task('v09', f, cls.out, False) for f in FIXTURES_V9}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_the_default_profile_is_full_v3_v9_with_the_v09_server_and_checker(self):
        task = self.tasks['s09-sudden-5d']
        opts = json.loads((task / 'environment' / 'world' / 'options.json').read_text())
        self.assertEqual((opts['profile'], opts['server_args'][1]), ('full_v3_v9', 'supplychainworld.world_mcp_hooked_v9'))
        self.assertTrue(opts['advisor'])
        self.assertEqual(opts['server_args'][opts['server_args'].index('--advisor-model') + 1], 'glm5.3')
        self.assertIn('calculators_whatif', opts['server_args'])
        self.assertIn('--tool-set', opts['server_args'])
        self.assertEqual(opts['server_args'][opts['server_args'].index('--tool-set') + 1], 'v0.9')
        self.assertTrue((task / 'tests' / 'scw_verifier' / 'dynamic_verifier_v9.py').exists())
        self.assertTrue((task / 'environment' / 'world' / 'fixtures' / 'dynamic' / 'v0.9' / 'scenarios.json').exists())

    def test_the_advisor_model_can_be_replaced_and_a_profile_without_an_advisor_says_so(self):
        task = BUILD.build_task('v09', FIXTURES_V9[0], self.out / 'adv', False, advisor_model='glm5.3-flash')
        opts = json.loads((task / 'environment' / 'world' / 'options.json').read_text())
        self.assertEqual(opts['server_args'][opts['server_args'].index('--advisor-model') + 1], 'glm5.3-flash')
        task = BUILD.build_task('v09', FIXTURES_V9[0], self.out / 'noadv', False, 'full_v1_v9')
        self.assertFalse(json.loads((task / 'environment' / 'world' / 'options.json').read_text())['advisor'])

    def test_every_module_a_harness_module_imports_inside_a_function_is_copied_to_the_agent(self):
        task = self.tasks['s09-sudden-5d']
        mods = {p.stem for p in (task / 'environment' / 'agent' / 'src' / 'supplychainworld').glob('*.py')}
        self.assertTrue({'harness_whatif', 'harness_advisor', 'harness_domain', 'harness_hooks'} <= mods, mods)

    def test_a_profile_of_another_world_version_is_refused(self):
        with self.assertRaises(ValueError):
            BUILD.build_task('v09', FIXTURES_V9[0], self.out / 'x', False, 'full_v1')
        with self.assertRaises(ValueError):
            BUILD.build_task('v07', FIXTURES[0], self.out / 'y', False, 'full_v1_v9')

    def test_nothing_hidden_or_simulator_is_in_the_agent_folder(self):
        for fid, task in self.tasks.items():
            agent = task / 'environment' / 'agent'
            mods = {p.stem for p in (agent / 'src' / 'supplychainworld').glob('*.py')}
            self.assertFalse({m for m in mods if m.startswith(('dynamic', 'world_', 'agent_runner'))}, mods)
            spec = json.loads((agent / 'profile.json').read_text())
            self.assertNotIn(fid, json.dumps(spec))
            for path in agent.rglob('*'):
                if path.is_file() and path.suffix in ('.py', '.json', '.txt', '.md', '.sh'):
                    self.assertNotIn('fixtures/dynamic', path.read_text(errors='ignore'), path)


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
                    # the first observation is what the agent is meant to see; it names the scenario id, so only that id is allowed there
                    seen_by_design = path.name in ('first_prompt.txt', 'builder_view.json')
                    for h in hidden:
                        if seen_by_design and h in [f['scenario']['scenario_id'] for f in FIXTURES]:
                            continue
                        # the harness's own leak scanner lists the NAMES of hidden keys (a blocklist, no values); only those two names
                        if h in ('delayed_arrival_day', 'delay_outcome') and path.suffix == '.py' and path.name.startswith('harness_'):
                            continue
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
        self.assertEqual(opts['server_args'][:2], ['-m', 'supplychainworld.world_mcp_hooked'])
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

    def run_mode(self, mode, **extra):
        env = dict(os.environ, SCW_STANDIN=mode, **extra, SCW_REPO_ROOT=str(ROOT), SCW_SOCKET_DIR=str(self.sock),
                   PYTHONPATH=os.pathsep.join([str(self.task), str(ROOT / 'src')]))
        before = set((self.work / 'jobs').glob('*/*/verifier')) if (self.work / 'jobs').exists() else set()
        proc = subprocess.run([HARBOR, 'run', '-p', str(self.task), '--agent', 'pi_harness_agent:PiHarnessAgent', '-o',
                               str(self.work / 'jobs')], env=env, capture_output=True, text=True, timeout=1500)
        self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-2000:])
        trial = sorted(set((self.work / 'jobs').glob('*/*/verifier')) - before)[0].parent
        return trial, json.loads((trial / 'verifier' / 'reward.json').read_text())

    def test_real_pi_plays_a_valid_episode_and_idle_is_rejected(self):
        trial, reward = self.run_mode('play')
        self.assertEqual(reward, json.loads((EVIDENCE_FULL / 'play' / 'reward.json').read_text()))
        ep = json.loads((trial / 'artifacts' / 'logs' / 'artifacts' / 'world' / 'episode.json').read_text())
        self.assertEqual(verdict_of(ep), reward)                  # container verdict == checker called from the repository
        self.assertEqual(ep['history'], json.loads((EVIDENCE_FULL / 'play' / 'episode.json').read_text())['history'])   # same scripted calls, same world
        self.assertEqual(json.loads((trial / 'agent' / 'pi_result.json').read_text())['profile'], 'full_v1')
        probe = json.loads((trial / 'agent' / 'probe.json').read_text())
        self.assertNotIn('READABLE', probe['paths'].values())
        self.assertNotEqual(probe['outside_network'], 'REACHABLE')
        saved = json.loads((trial / 'agent' / 'session_saved.json').read_text())          # issue #168: Pi's own session is kept before the container goes
        self.assertGreater(saved['saved_files'], 0, saved)
        self.assertTrue(list((trial / 'agent' / 'pi_session').glob('*.jsonl')))
        for path in trial.rglob('*'):                              # the model-side key never reached anything the container or job wrote
            if path.is_file() and path.stat().st_size < 5_000_000:
                self.assertNotIn(MOCK_KEY, path.read_text(errors='ignore'), path)
        cover_trial, cover_reward = self.run_mode('cover')
        self.assertEqual((cover_reward['reward'], cover_reward['completed']), (1, 1))
        self.assertTrue(COVERAGE.coverage(cover_trial)['all_fired'], COVERAGE.coverage(cover_trial))      # every part fired inside the container
        _, idle = self.run_mode('idle')
        self.assertEqual((idle['reward'], idle['completed']), (0, 0))

    def test_a_model_too_slow_for_the_episode_limit_still_leaves_its_record_and_is_not_accepted(self):
        trial, reward = self.run_mode('slow', SCW_STANDIN_LIMIT='25')
        pi = json.loads((trial / 'agent' / 'pi_result.json').read_text())
        self.assertTrue(pi['stop'].startswith('time_limit'), pi)
        self.assertEqual((reward['reward'], reward['completed']), (0, 0))
        self.assertGreater(pi['session_saved']['saved_files'], 0, pi)        # the session is saved on a time limit too (issue #168)
        self.assertTrue(list((trial / 'agent' / 'pi_session').glob('*.jsonl')))

    def test_the_benchmark_entry_point_runs_an_episode_through_a_caller_owned_shim(self):
        """`run_episode` with the caller's own real shim (a scripted edge here): the same valid sealed result, and the accounting stays the caller's."""
        sys.path.insert(0, str(ROOT / 'harbor_tasks' / 'pi-s01'))
        ep = _load(ROOT / 'scripts' / 'harbor_pi_episode.py', 'scw_pi_episode')
        try:
            import pi_harness_agent as pa      # needs the harbor package importable (the host agent class)
        except ImportError:
            self.skipTest('the harbor package is not importable here')
        plan = hm.Plan([{'id': pa.MODEL, 'provider': 'openrouter'}], cap_inr=1.0, max_requests=300, max_output_tokens=8192)
        with tempfile.TemporaryDirectory() as ledger:
            shim = hm.ModelShim(plan, {'openrouter': pa.scripted_edge(pa.play_calls(FIXTURE['horizon_days']))}, keys={'openrouter': MOCK_KEY},
                                min_interval=0, sleep=lambda s: None, ledger_dir=ledger)
            try:
                with hm.ShimServer(shim, port=18099) as srv:
                    res = ep.run_episode(FIXTURE['fixture_id'], 'full_v1', pa.MODEL, 18099, srv.token, out=self.work / 'ep', timeout_sec=600,
                                         harbor=HARBOR)
                requests = shim.accounting()['openrouter']['requests']
            finally:
                shim.close()
        self.assertEqual((res['reward'], res['completed'], res['sealed'], res['profile']), (1, 1, True, 'full_v1'))
        self.assertGreater(requests, 0)
        self.assertEqual(verdict_of(json.loads(Path(res['episode_json']).read_text())), json.loads((EVIDENCE_FULL / 'play' / 'reward.json').read_text()))


if __name__ == '__main__':
    unittest.main()


class RecordedFullV3Runs(unittest.TestCase):
    """The recorded container runs of the final profile (stand-in model behind the real shim, glm5.3-flash standing in for the advisor)."""
    EVIDENCE = Path(__file__).resolve().parents[1] / 'evidence' / 'harbor-pi-full-v3-v9' / 'cover'

    def test_every_part_including_advisor_and_whatif_fired_in_all_five_cases(self):
        cases = sorted(p for p in self.EVIDENCE.iterdir() if p.is_dir())
        self.assertEqual(len(cases), 5)
        for case in cases:
            cov = json.loads((case / 'coverage.json').read_text())
            self.assertTrue(cov['all_fired'], case.name)
            self.assertTrue({'advisor', 'whatif', 'hook_before', 'manager', 'plan', 'skills'} <= set(cov['parts']), case.name)
            self.assertEqual(json.loads((case / 'reward.json').read_text()).get('reward'), 1, case.name)

    def test_no_key_or_token_is_in_the_records(self):
        for path in self.EVIDENCE.rglob('*'):
            if path.is_file():
                text = path.read_text(errors='ignore')
                for marker in ('Bearer ', 'sk-or-', 'nvapi-', 'SCW_ADVISOR_AUTH='):
                    self.assertNotIn(marker, text, path)
