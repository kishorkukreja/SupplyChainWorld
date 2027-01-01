"""TLA+ model of the manager loop (spec docs/harness-next-version-spec.md section 10, acceptance H14), checked with TLC.

The model is docs/tla/ManagerLoop.tla. The tests run TLC on it and require no error, and then run TLC on deliberately broken copies (mutants) and
require that each one is caught by the property it breaks. A model that passes but cannot fail would prove nothing, so the mutants are the evidence
that the checks have teeth. Needs Java and tla2tools.jar (v1.8.0): set SCW_TLA2TOOLS to its path. Without them the tests skip, unless
SCW_REQUIRE_TLA=1, when they fail instead.

What this says: within the bounds, no behaviour of the model can break the loop's rules. It does not say the Python code matches the model. That
link is the conformance test in test_v1_tla_conformance (real live logs are replayed against the same rules).
"""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TLA = ROOT / 'docs' / 'tla'
JAR = os.environ.get('SCW_TLA2TOOLS') or '/tmp/tla/tla2tools.jar'
HAVE = bool(shutil.which('java')) and Path(JAR).exists()
SPEC, CFG = (TLA / 'ManagerLoop.tla').read_text(), (TLA / 'ManagerLoop.cfg').read_text()


def tlc(spec_text, cfg_text):
    d = Path(tempfile.mkdtemp(prefix='scw-tla-'))
    (d / 'ManagerLoop.tla').write_text(spec_text)
    (d / 'ManagerLoop.cfg').write_text(cfg_text)
    r = subprocess.run(['java', '-cp', JAR, 'tlc2.TLC', '-config', str(d / 'ManagerLoop.cfg'), '-workers', '2', '-deadlock',
                        '-metadir', str(d / 'm'), str(d / 'ManagerLoop.tla')], capture_output=True, text=True, timeout=300, cwd=d)
    return r.stdout + r.stderr


def need(cls):
    if HAVE:
        return cls
    if os.environ.get('SCW_REQUIRE_TLA') == '1':
        class Missing(unittest.TestCase):
            def test_tla_tools_are_installed(self):
                self.fail('SCW_REQUIRE_TLA=1 but Java or tla2tools.jar (SCW_TLA2TOOLS) is missing')
        return Missing
    return unittest.skip('Java or tla2tools.jar is not available')(cls)


PLAY_OTHER = 'PlayOther == /\\ ~stopped /\\ pc = "intended" /\\ intent'
PLAY_TAIL = """/\\ plays' = plays + 1 /\\ totalPlays' = totalPlays + 1 /\\ pc' = "idle" /\\ badRun' = 0
             /\\ UNCHANGED <<day, turns, bad, advisor, intent, totalIntents, dayClosed, stopped, noMore, planned>>"""

LOG_FAILS = """LogFails == /\\ ~stopped /\\ pc \\in {"checked", "fallbackChecked"} /\\ stopped' = TRUE
            /\\ UNCHANGED <<day, turns, bad, badRun, advisor, pc, plays, intent, totalPlays, totalIntents, dayClosed, noMore, planned>>"""

# name: ([(text to replace, replacement), ...], what TLC must report). Each mutant is one plausible coding mistake in the loop.
MUTANTS = {
    'play_without_write_ahead': ([(PLAY_OTHER, 'PlayOther == /\\ ~stopped /\\ pc = "checked"')], 'is violated'),
    'two_plays_in_one_turn': ([(PLAY_TAIL, PLAY_TAIL.replace('pc\' = "idle"', 'pc\' = "intended"'))], 'is violated'),
    'no_bad_limit': ([('/\\ bad < BadLimit /\\ turns < MaxTurns /\\ ~dayClosed', '/\\ turns < MaxTurns /\\ ~dayClosed')], 'is violated'),
    'advisor_unbounded': ([('pc = "idle" /\\ badRun >= 2 /\\ advisor < AdvisorMax', 'pc = "idle" /\\ badRun >= 2')], 'is violated'),
    'failed_log_write_treated_as_written': ([(LOG_FAILS, LOG_FAILS.replace("stopped' = TRUE", "stopped' = TRUE /\\ pc' = \"intended\" /\\ intent' = TRUE").replace('advisor, pc, plays, intent, totalPlays', 'advisor, plays, totalPlays')),
                                             (PLAY_OTHER, 'PlayOther == /\\ pc = "intended" /\\ intent')], 'is violated'),
    'move_before_plan': ([('Passed == /\\ ~stopped /\\ pc = "proposed" /\\ planned /\\ pc\' = "checked"', 'Passed == /\\ ~stopped /\\ pc = "proposed" /\\ pc\' = "checked"')], 'is violated'),
    'day_advances_unclosed': ([('NextDay == /\\ ~stopped /\\ pc = "idle" /\\ dayClosed', 'NextDay == /\\ ~stopped /\\ pc = "idle"')], 'is violated'),
}


@need
class Model(unittest.TestCase):
    def test_the_model_checks_clean(self):
        out = tlc(SPEC, CFG)
        self.assertIn('Model checking completed. No error has been found.', out, out[-1500:])
        self.assertRegex(out, r'[\d,]+ distinct states found')

    def test_every_mutant_is_caught(self):
        for name, (edits, want) in MUTANTS.items():
            text = SPEC
            for old, new in edits:
                self.assertEqual(text.count(old), 1, 'the mutant %s no longer matches the model text' % name)
                text = text.replace(old, new, 1)
            out = tlc(text, CFG)
            self.assertNotIn('No error has been found', out, name)
            self.assertIn(want, out, '%s: %s' % (name, out[-700:]))


if __name__ == '__main__':
    unittest.main()
