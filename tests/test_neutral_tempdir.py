"""Issue #166: a test's working folder must never trip the episode code's folder-word check by chance.

`tempfile.TemporaryDirectory()` names hold 8 random characters, so 'scw' turns up now and then (CI run 53085732260). The fix is in the
tests' folders only: the leak check that refuses such a folder is not loosened, and a pinned test below shows it still refuses."""
import sys
import unittest
from pathlib import Path

import support
from supplychainworld import harness_bare_check as bc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import harness_bare_episode as be  # noqa: E402
import harness_benchmark_episode as bee  # noqa: E402


def words_the_model_must_not_see():
    ids = list(be.FIXTURE_IDS)
    return {w.lower() for w in [*ids, *(m['id'] for m in bc.RUNNABLE_MODELS), *(m['id'].split('/')[-1] for m in bc.RUNNABLE_MODELS),
                                *(m['id'].split('/')[0] for m in bc.RUNNABLE_MODELS), 'scw', 'supplychain', 'sarvam', 'oracle', 'manager',
                                'pilot', 'benchmark', *be.ev.PRIVATE_MARKERS] if w}


class NeutralTempdir(unittest.TestCase):
    def test_the_name_is_n_plus_hex_and_holds_no_word_the_model_must_not_see(self):
        words = words_the_model_must_not_see()
        for _ in range(500):
            with support.neutral_tempdir() as d:
                name = Path(d).name
                self.assertRegex(name, r'^n[0-9a-f]{32}$')
                self.assertTrue(Path(d).is_dir())
                self.assertFalse([w for w in words if w in str(Path(d).resolve()).lower()], d)
        self.assertFalse(Path(d).exists(), 'removed on exit')

    def test_the_folder_check_still_refuses_a_real_bad_name(self):
        for bad in ('tmpqscwff2f', 'scw-run', 'x-sarvam-y', 'oracle1'):
            with support.neutral_tempdir() as d:
                bad_dir = Path(d) / bad
                bad_dir.mkdir()
                with self.assertRaises(bc.BareCheckError, msg=bad):
                    be.run_episode('s07-sudden-5d', be.bc.RUNNABLE_MODELS[0]['id'], be.bc.RUNNABLE_MODELS[0]['provider'],
                                   transports={}, keys={}, workdir=bad_dir, ledger_dir=bad_dir / 'ledger', allowance_inr=1.0)

    def test_the_benchmark_episode_check_refuses_the_ci_folder_too(self):
        with support.neutral_tempdir() as d:
            bad_dir = Path(d) / 'tmpqscwff2f'
            bad_dir.mkdir()
            with self.assertRaises(bc.BareCheckError):
                bee.run_profile_episode('pi_bare', 's09-warned-no-delay-10d', be.bc.RUNNABLE_MODELS[0]['id'], be.bc.RUNNABLE_MODELS[0]['provider'],
                                        world='v0.9', transports={}, keys={}, workdir=bad_dir, ledger_dir=bad_dir / 'ledger', allowance_inr=1.0)


if __name__ == '__main__':
    unittest.main()
