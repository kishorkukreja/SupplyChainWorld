"""Issue #168: Pi's own session files are saved out of the container before it is removed, with the token and key shapes removed.
Property tests (no saved file holds the token or a key shape; size limits hold), fuzz tests (odd folders, links, binary, huge,
missing), and a driver test that every way out of the driver saves the session."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

ROOT = Path(__file__).resolve().parent.parent
OVERLAY = ROOT / 'harbor_tasks' / 'pi-s01' / 'agent_overlay'
sys.path.insert(0, str(OVERLAY))
import save_session as ss  # noqa: E402

TOKENS = st.text(alphabet='abcdefghijklmnopqrstuvwxyz0123456789-_', min_size=8, max_size=40)
KEYS = st.one_of(st.text(alphabet='abcXYZ0123456789_-', min_size=16, max_size=30).map(lambda s: 'sk-' + s),
                 st.text(alphabet='abcXYZ0123456789_-', min_size=8, max_size=30).map(lambda s: 'nvapi-' + s),
                 st.text(alphabet='abcXYZ0123456789._', min_size=12, max_size=30).map(lambda s: 'Bearer ' + s))
FILLER = st.text(alphabet=st.characters(blacklist_categories=('Cs',), blacklist_characters='\x00'), max_size=80)


def _all_text(folder):
    out = []
    for base, _, files in os.walk(folder):
        for f in files:
            out.append(Path(base, f).read_text())
    return '\n'.join(out)


class SavedSessionProperties(unittest.TestCase):
    @settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(token=TOKENS, key=KEYS, pre=FILLER, post=FILLER)
    def test_no_saved_file_holds_the_token_or_a_key_shape(self, token, key, pre, post):
        with tempfile.TemporaryDirectory() as d:
            src, out = Path(d, 's'), Path(d, 'logs', 'pi_session')
            (src / 'a').mkdir(parents=True)
            (src / 'a' / 'x.jsonl').write_text('%s%s%s %s%s\n' % (pre, token, post, key, pre))
            (src / 'y.jsonl').write_text('{"role":"user","text":"%s"}\n' % token)
            res = ss.save_session(str(src), str(out), token)
            saved = _all_text(out)
            self.assertIsNone(res['error'])
            self.assertEqual(res['saved_files'], 2)
            self.assertNotIn(token, saved)
            self.assertNotIn(key, saved)
            self.assertNotRegex(saved, r'sk-[A-Za-z0-9_-]{16,}|nvapi-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._~+/=-]{12,}')

    @settings(max_examples=30, deadline=None)
    @given(st.lists(st.integers(min_value=0, max_value=3000), min_size=0, max_size=12))
    def test_limits_hold_whatever_the_folder_holds(self, sizes):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, 's'); src.mkdir()
            for i, n in enumerate(sizes):
                (src / ('f%02d.txt' % i)).write_text('a' * n)
            old = (ss.MAX_FILES, ss.MAX_BYTES, ss.MAX_FILE_BYTES)
            ss.MAX_FILES, ss.MAX_BYTES, ss.MAX_FILE_BYTES = 5, 6000, 2500
            try:
                res = ss.save_session(str(src), str(Path(d, 'o')), 'tok-tok-tok')
            finally:
                ss.MAX_FILES, ss.MAX_BYTES, ss.MAX_FILE_BYTES = old
            self.assertLessEqual(res['saved_files'], 5)
            self.assertLessEqual(res['saved_bytes'], 6000)
            self.assertEqual(res['saved_files'] + len(res['skipped']), len(sizes))


class SavedSessionFuzz(unittest.TestCase):
    def test_a_missing_or_empty_folder_is_a_summary_not_a_crash(self):
        with tempfile.TemporaryDirectory() as d:
            for src in (None, '', str(Path(d, 'nope')), str(Path(d))):
                res = ss.save_session(src, str(Path(d, 'out', 'pi_session')), 'token-12345')
                self.assertIn('error', res)
            empty = Path(d, 'empty'); empty.mkdir()
            self.assertEqual(ss.save_session(str(empty), str(Path(d, 'out2', 'pi_session')), 'x')['saved_files'], 0)

    def test_links_binary_and_oversized_files_are_skipped_and_never_read_out_of_the_folder(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, 's'); src.mkdir()
            secret = Path(d, 'secret.txt'); secret.write_text('HIDDEN-SCENARIO-DETAIL')
            os.symlink(secret, src / 'link.txt')
            (src / 'bin.dat').write_bytes(b'\xff\xfe\x00\x81')
            (src / 'ok.jsonl').write_text('fine')
            old = ss.MAX_FILE_BYTES
            ss.MAX_FILE_BYTES = 10
            try:
                (src / 'big.txt').write_text('x' * 50)
                res = ss.save_session(str(src), str(Path(d, 'o')), 'tok-12345')
            finally:
                ss.MAX_FILE_BYTES = old
            self.assertEqual(res['saved_files'], 1)
            self.assertNotIn('HIDDEN-SCENARIO-DETAIL', _all_text(Path(d, 'o')))
            self.assertEqual(sorted(x[0] for x in res['skipped']), ['big.txt', 'bin.dat', 'link.txt'])

    def test_an_unwritable_output_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, 's'); src.mkdir(); (src / 'a.txt').write_text('a')
            blocked = Path(d, 'blocked'); blocked.write_text('a file where a folder must go')
            res = ss.save_session(str(src), str(blocked / 'pi_session'), 'tok-12345')
            self.assertTrue(res['error'])

    @settings(max_examples=40, deadline=None)
    @given(st.binary(max_size=200))
    def test_random_bytes_never_crash_the_save(self, blob):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, 's'); src.mkdir(); (src / 'r.bin').write_bytes(blob)
            res = ss.save_session(str(src), str(Path(d, 'o')), 'tok-12345')
            self.assertIsNone(res['error'])


class EveryWayOutSaves(unittest.TestCase):
    """The driver saves on a normal end, a crash, the time limit and a stop signal. Checked on the driver's source so a way out cannot be added without it,
    and end to end in the container test (RealContainerRun) where Harbor is available."""

    def test_every_exit_path_of_the_driver_calls_save(self):
        src = (OVERLAY / 'run_pi_episode.py').read_text()
        body = src.split('def main', 1)[1]
        self.assertIn('signal.signal(signal.SIGTERM, stopped)', body)
        for marker in ("def stopped", "def time_limit", "except Exception as exc:"):
            chunk = body.split(marker, 1)[1]
            self.assertIn('save()', chunk[:700], marker)
        self.assertIn("result['seconds'] = round(time.monotonic() - started, 1)\n    save()", body)


if __name__ == '__main__':
    unittest.main()
