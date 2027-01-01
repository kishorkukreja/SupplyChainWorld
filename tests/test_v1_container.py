"""The v1 manager as it runs inside a sealed container, without Docker: the world behind a unix socket (as the root daemon serves it), the
manager, the propose-only server and real stock Pi on the agent side, a stand-in model (spec docs/harness-next-version-spec.md 10.3).

Needs Node and `npm ci --ignore-scripts` in harness/pi for the Pi parts (they skip without them; fail under SCW_REQUIRE_PI=1). The Docker rehearsal
(the real daemon, the model relay and the shim through a unix socket) is the Harbor thread's. Nothing here says anything about model ability."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import support  # noqa: F401
from supplychainworld import episode_grade as eg
from supplychainworld import harness_standin as hs
from supplychainworld import v1_cases as vcases
from supplychainworld import v1_container as vc
from supplychainworld import v1_livelog as ll
from supplychainworld import v1_ledger as lg
from supplychainworld import v1_relay_port as rp
from test_harness_pi_runtime import need_pi
from test_v1_episode import reading_policy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import harbor_pi_build as build  # noqa: E402
import v1_harbor_build as v1b  # noqa: E402

FIXTURE = 's09-warned-delayed-10d'


class FakeDaemon:
    """What the root world daemon does, in a temp folder: one world server child for the whole episode, lines bridged to a unix socket."""

    def __init__(self, fixture_id, world_dir, module='supplychainworld.world_mcp_v9'):
        self.dir = tempfile.mkdtemp(prefix='scw-d-')
        self.path = os.path.join(self.dir, 'mcp.sock')
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'src'))
        self.proc = subprocess.Popen([sys.executable, '-m', module, '--fixture', fixture_id, '--dir', str(world_dir)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8', env=env)
        self.lock, self.conn_w = threading.Lock(), [None]
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(self.path)
        self.srv.listen(4)
        threading.Thread(target=self._pump_out, daemon=True).start()
        threading.Thread(target=self._accept, daemon=True).start()

    def _pump_out(self):
        for line in self.proc.stdout:
            with self.lock:
                w = self.conn_w[0]
                if w is not None:
                    try:
                        w.write(line)
                        w.flush()
                    except (OSError, ValueError):
                        self.conn_w[0] = None

    def _accept(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c):
        r, w = c.makefile('r', encoding='utf-8', newline='\n'), c.makefile('w', encoding='utf-8', newline='\n')
        with self.lock:
            self.conn_w[0] = w
        try:
            for line in r:
                with self.lock:
                    self.proc.stdin.write(line)
                    self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        try:
            self.srv.close()
        finally:
            self.proc.kill()
            self.proc.wait(5)
            shutil.rmtree(self.dir, ignore_errors=True)


def advice_or_reading(req):
    if not req.get('tools'):
        return hs.text_step('Advice: compare the earliest order date with the lot arrival day before buying.')
    return reading_policy(req)


def play(profile, fixture=FIXTURE, policy=reading_policy, max_requests=None, advisor_model=None):
    module = 'supplychainworld.v1_world_server' if fixture == 's09-alt-cheaper-winnable-10d' else 'supplychainworld.world_mcp_v9'
    world = Path(tempfile.mkdtemp(prefix='scw-w-'))
    logs = Path(tempfile.mkdtemp(prefix='scw-l-'))
    work = Path(tempfile.mkdtemp(prefix='scw-k-'))
    daemon = FakeDaemon(fixture, world, module)
    try:
        with hs.StandinServer(policy=policy) as srv:
            spec = {'profile': profile, 'fixture_id': 'case-alias', 'max_requests': max_requests, 'advisor_model': advisor_model}
            summary = vc.run(spec, base_url=srv.base_url, token='tok-for-the-test', model_id=hs.MODEL_ID, log_dir=logs, work_dir=work,
                             world_socket=daemon.path, pi_timeout=120)
            requests = list(srv.requests)
    finally:
        daemon.close()
    return summary, world, logs, work, requests


class NoWorldCodeInTheAgent(unittest.TestCase):
    def test_the_container_entry_imports_no_world_or_checker_code(self):
        mods = build.lazy_imports(set(build.closure('v1_container')))
        forbidden = [m for m in mods if m.startswith(('world_mcp_v', 'dynamic_', 'episode_grade', 'eval19', 'sim')) or m in ('v1_episode', 'world_core')]
        self.assertEqual(forbidden, [])
        self.assertIn('v1_play', mods)
        self.assertIn('v1_relay_port', mods)


class RelayAgainstTheWorld(unittest.TestCase):
    def test_reads_and_an_unknown_tool_and_a_closed_world(self):
        world = Path(tempfile.mkdtemp(prefix='scw-w-'))
        daemon = FakeDaemon(FIXTURE, world)
        try:
            s = rp.RelaySession(daemon.path, timeout=20)
            view = json.loads(s.call('read_state', {}))
            self.assertEqual(view['data']['clock']['phase'], 'action')
            self.assertFalse(json.loads(s.call('no_such_tool', {}))['accepted'])
            s.close()
            again = rp.RelaySession(daemon.path, timeout=20)         # a second connection sees the same world
            self.assertEqual(json.loads(again.call('read_state', {}))['data']['clock']['current_day'], view['data']['clock']['current_day'])
            again.close()
        finally:
            daemon.close()
        with self.assertRaises(rp.RelayError):
            rp.RelaySession(os.path.join(tempfile.gettempdir(), 'scw-no-such.sock'), timeout=2).call('read_state', {})


@need_pi
class InsideTheContainerShape(unittest.TestCase):
    def test_a_planned_game_through_the_relay_is_complete_and_the_world_record_grades(self):
        s, world, logs, work, requests = play('planned_v9')
        self.assertEqual(s['stats']['stop'], 'complete')
        for key in ('live_log_problems', 'ledger_problems', 'audit_problems'):
            self.assertEqual(s[key], [], key)
        vdir = logs / 'v1'
        for name in ('live_log.jsonl', 'ledger.jsonl', 'summary.json'):
            self.assertTrue((vdir / name).exists(), name)
        self.assertEqual(ll.verify(ll.FileSink(vdir / 'live_log.jsonl').load()), [])
        self.assertEqual(lg.verify(ll.FileSink(vdir / 'ledger.jsonl').load()), [])
        self.assertTrue((work / 'sessions').exists() and any((work / 'sessions').rglob('*')))
        grade = eg.grade_episode(FIXTURE, world / 'episode.json')
        self.assertTrue(grade['completed'])
        self.assertEqual(grade['violations'], [])

    def test_the_request_cap_reaches_the_container_loop(self):
        s, world, logs, work, requests = play('planned_v9', max_requests=6)
        self.assertEqual(s['stats']['stop'], 'request_cap')
        self.assertLessEqual(len(requests), 6)
        self.assertEqual(s['live_log_problems'] + s['ledger_problems'] + s['audit_problems'], [])

    def test_the_adviser_goes_through_the_model_route_and_is_counted(self):
        s, world, logs, work, requests = play('full_v5_v9', policy=advice_or_reading, advisor_model='glm5.3')
        self.assertEqual(s['stats']['stop'], 'complete')
        self.assertGreaterEqual(s['stats']['advisor_calls'], 1)
        self.assertLessEqual(s['stats']['advisor_calls'], 3)
        self.assertEqual(s['live_log_problems'] + s['ledger_problems'] + s['audit_problems'], [])
        self.assertEqual(sum(1 for r in requests if not r['body'].get('tools')), s['stats']['advisor_calls'])      # each adviser call is one tool-less request on the model route

    def test_the_replacement_case_plays_to_the_end_and_grades_through_the_wider_lookup(self):
        self.addCleanup(vcases.uninstall)
        vcases.install()
        s, world, logs, work, requests = play('planned_v9', fixture='s09-alt-cheaper-winnable-10d')
        self.assertEqual(s['stats']['stop'], 'complete')
        grade = eg.grade_episode('s09-alt-cheaper-winnable-10d', world / 'episode.json')
        self.assertTrue(grade['completed'])

    def test_a_profile_that_needs_an_adviser_refuses_without_one(self):
        with self.assertRaises(ValueError):
            play('full_v5_v9', advisor_model=None)

    def test_an_unknown_profile_is_refused(self):
        with self.assertRaises(ValueError):
            play('onestep_v8')


class TheTask(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(tempfile.mkdtemp(prefix='scw-t-'))
        fixture = vcases.fixture_by_id(FIXTURE)
        cls.task = v1b.build_v1_task(fixture, cls.out, 'full_v5_v9', 'glm5.3', with_pi_modules=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out, ignore_errors=True)

    def test_the_agent_runs_the_v1_script_and_the_profile_names_the_cap_and_the_adviser(self):
        agent = self.task / 'environment' / 'agent'
        self.assertTrue((agent / 'run_v1_episode.py').exists())
        prof = json.loads((agent / 'profile.json').read_text())
        self.assertEqual((prof['profile'], prof['harness'], prof['advisor_model'], prof['max_tokens']), ('full_v5_v9', 'v1', 'glm5.3', 16384))
        self.assertEqual(prof['max_requests'], 6 * 10)
        shim = (self.task / 'pi_harness_agent.py').read_text()
        self.assertIn('run_v1_episode.py', shim)
        self.assertNotIn('run_pi_episode.py', shim)

    def test_the_world_is_the_plain_one_and_the_agent_folder_holds_no_world_code_or_case_name(self):
        opts = json.loads((self.task / 'environment' / 'world' / 'options.json').read_text())
        self.assertFalse(opts['advisor'])
        self.assertEqual(opts['server_args'][:2], ['-m', 'supplychainworld.world_mcp_v9'])
        agent = self.task / 'environment' / 'agent'
        held = {p.stem for p in (agent / 'src' / 'supplychainworld').glob('*.py')}
        self.assertEqual([m for m in held if m.startswith(('world_mcp_v', 'dynamic_', 'episode_grade'))], [])
        for p in agent.rglob('*'):
            if p.is_file() and p.suffix in ('.py', '.json', '.txt'):
                self.assertNotIn(FIXTURE, p.read_text(errors='replace'), str(p))

    def test_the_replacement_case_and_the_basic_arm_build_with_the_wider_server(self):
        out = Path(tempfile.mkdtemp(prefix='scw-t2-'))
        for profile in ('pi_bare_v9', 'onestep_v9'):
            task = v1b.build_v1_task(vcases.fixture_by_id('s09-alt-cheaper-winnable-10d'), out / profile, profile, with_pi_modules=False)
            opts = json.loads((task / 'environment' / 'world' / 'options.json').read_text())
            self.assertEqual(opts['server_args'][:2], ['-m', 'supplychainworld.v1_world_server'])
            self.assertTrue((task / 'environment' / 'world' / 'fixtures' / 'dynamic' / 'v0.9-replacement' / 'cases.json').exists())
            self.assertEqual((task / 'environment' / 'agent' / 'run_v1_episode.py').exists(), profile != 'pi_bare_v9')
        shutil.rmtree(out, ignore_errors=True)

    def test_a_bad_profile_or_adviser_is_refused_before_a_task_is_built(self):
        fixture = vcases.fixture_by_id(FIXTURE)
        for profile, adv in (('nope_v9', None), ('full_v5_v9', None), ('planned_v9', 'glm5.3')):
            with self.assertRaises(ValueError):
                v1b.build_v1_task(fixture, self.out / 'x', profile, adv, with_pi_modules=False)


if __name__ == '__main__':
    unittest.main()
