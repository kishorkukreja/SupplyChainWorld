"""The v1 case loader: every old v0.9 case comes back exactly as `world_mcp_v9` returns it, the replacement case is found, nothing else is (property and example)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401
from hypothesis import given, settings, strategies as st
from supplychainworld import episode_grade as eg
from supplychainworld import v1_cases as vc
from supplychainworld import world_mcp_v9 as w9

ROOT = Path(__file__).resolve().parents[1]
OLD = [f['fixture_id'] for f in w9.load_fixtures_v9()]
NEW = 's09-alt-cheaper-winnable-10d'


class Loader(unittest.TestCase):
    def test_every_old_case_is_identical_through_the_loader(self):
        for fid in OLD:
            self.assertEqual(vc.fixture_by_id(fid), w9.fixture_by_id(fid), fid)
        self.assertEqual([f['fixture_id'] for f in vc.all_fixtures()], OLD + [NEW])

    def test_the_replacement_is_found_and_the_old_server_still_does_not_know_it(self):
        self.assertEqual(vc.fixture_by_id(NEW)['horizon_days'], 10)
        self.assertEqual(vc.extra_ids(), [NEW])
        with self.assertRaises(KeyError):
            vc._ORIGINAL(NEW)

    @settings(max_examples=60, derandomize=True, deadline=None)
    @given(st.one_of(st.text(max_size=40), st.sampled_from(OLD + [NEW]).map(lambda s: s + ' '), st.sampled_from(OLD).map(str.upper)))
    def test_an_id_that_is_not_exactly_a_case_is_refused(self, fid):
        if fid in OLD or fid == NEW:
            return
        with self.assertRaises(KeyError):
            vc.fixture_by_id(fid)

    def test_install_widens_the_grader_lookup_and_keeps_old_answers(self):
        self.addCleanup(vc.uninstall)
        vc.install()
        vc.install()
        self.assertEqual(eg.fixture_for(NEW)['fixture_id'], NEW)
        for fid in OLD:
            self.assertEqual(w9.fixture_by_id(fid), json.loads(json.dumps(vc._ORIGINAL(fid))))

    def test_the_v9x_server_plays_the_replacement_and_refuses_an_unknown_case(self):
        d = tempfile.mkdtemp(prefix='scw-x-')
        msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'read_state', 'arguments': {}}}]
        out = subprocess.run([sys.executable, '-m', 'supplychainworld.v1_world_server', '--fixture', NEW, '--dir', d], input='\n'.join(json.dumps(m) for m in msgs) + '\n',
                             capture_output=True, text=True, env={'PYTHONPATH': str(ROOT / 'src'), 'PATH': '/usr/bin:/bin'}, timeout=60)
        answers = [json.loads(x) for x in out.stdout.splitlines()]
        self.assertEqual(json.loads(answers[1]['result']['content'][0]['text'])['data']['clock']['phase'], 'action')
        bad = subprocess.run([sys.executable, '-m', 'supplychainworld.v1_world_server', '--fixture', 'nope', '--dir', d], input='', capture_output=True, text=True,
                             env={'PYTHONPATH': str(ROOT / 'src'), 'PATH': '/usr/bin:/bin'}, timeout=60)
        self.assertNotEqual(bad.returncode, 0)


if __name__ == '__main__':
    unittest.main()
