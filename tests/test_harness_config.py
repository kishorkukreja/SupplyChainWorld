"""Harness stage 1 (#57): Pi bare configuration, switch list, config hash, pinning, v0.7 reference.

No Node and no model needed. Property and fuzz tests first; the pins are supplementary.
"""
import ast
import copy
import inspect
import json
import unittest
from pathlib import Path

from hypothesis import given, strategies as st

import support  # noqa: F401
from supplychainworld import agent_runner_v5 as ar5
from supplychainworld import dynamic_demo_v7 as demo
from supplychainworld import eval19_v5 as ev5
from supplychainworld import harness_config as hc
from supplychainworld import llm_adapter as la
from supplychainworld.agent_runner_v7 import ObservableRunnerV7

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src' / 'supplychainworld'

MONEY_GUARDS = {'eval19', 'llm_adapter', 'llm_adapter_v2', 'sarvam_adapter', 'sarvam_adapter_v2', 'nvidia_adapter', 'sarvam_prices_advisor'}

junk = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=20), st.lists(st.integers(), max_size=3))


class SwitchProperties(unittest.TestCase):
    def test_defaults_are_the_only_runnable_setting(self):
        self.assertEqual(hc.validate_switches({}), hc.switch_defaults())
        for name, (default, others) in hc.SWITCHES.items():
            self.assertEqual(hc.validate_switches({name: default})[name], default)
            for other in others:
                if (name, other) in hc.BUILT:
                    needs = {'hooks_before': 'on'} if name == 'repair_retries' else {}     # a retry limit means nothing without the check
                    self.assertEqual(hc.validate_switches({name: other, **needs})[name], other)
                    continue
                with self.assertRaises(hc.NotBuiltYet):
                    hc.validate_switches({name: other})

    @given(st.dictionaries(st.sampled_from(sorted(hc.SWITCHES) + ['bogus']), junk, max_size=5))
    def test_any_input_is_accepted_or_rejected_cleanly(self, switches):
        try:
            out = hc.validate_switches(switches)
        except (ValueError, hc.NotBuiltYet):
            return
        for name, value in out.items():
            self.assertTrue(value == hc.SWITCHES[name][0] or (name, value) in hc.BUILT)

    @given(st.one_of(junk, st.dictionaries(st.text(max_size=5), junk, max_size=3)))
    def test_fuzz_never_crashes_with_another_error(self, value):
        try:
            hc.validate_switches(value if isinstance(value, dict) else {'loop_mode': value})
        except (ValueError, hc.NotBuiltYet):
            pass
        except TypeError:
            self.assertFalse(isinstance(value, dict))  # a non-mapping argument may raise TypeError, nothing else may


def mutate(config, path):
    cfg = copy.deepcopy(config)
    node = cfg
    for key in path[:-1]:
        node = node[key]
    last = path[-1]
    v = node[last]
    node[last] = (not v) if isinstance(v, bool) else (v + 'x') if isinstance(v, str) else (v + 1) if isinstance(v, int) else v + ['x'] if isinstance(v, list) else dict(v, extra='x')
    return cfg


class ConfigHash(unittest.TestCase):
    def setUp(self):
        self.cfg = hc.build_config()

    def test_pi_bare_is_the_default_arm_and_the_hash_is_stable(self):
        self.assertEqual(self.cfg['arm'], 'pi_bare')
        self.assertEqual(hc.config_hash(self.cfg), hc.config_hash(hc.build_config()))
        self.assertRegex(hc.config_hash(self.cfg), r'^[0-9a-f]{64}$')

    @given(st.sampled_from([('runtime', 'version'), ('runtime', 'lockfile_sha256'), ('flags',), ('settings', 'compaction'),
                            ('settings', 'defaultTools'), ('mcp', 'exposure'), ('system_prompt_sha256',),
                            ('tools',), ('switches', 'manager'), ('tool_name_prefix',)]))
    def test_changing_any_hashed_part_changes_the_hash(self, path):
        self.assertNotEqual(hc.config_hash(mutate(self.cfg, list(path))), hc.config_hash(self.cfg))

    @given(st.randoms())
    def test_key_order_does_not_matter(self, rnd):
        def shuffled(node):
            if isinstance(node, dict):
                items = list(node.items())
                rnd.shuffle(items)
                return {k: shuffled(v) for k, v in items}
            if isinstance(node, list):
                return [shuffled(v) for v in node]
            return node
        self.assertEqual(hc.config_hash(shuffled(self.cfg)), hc.config_hash(self.cfg))

    def test_no_machine_detail_in_the_config(self):
        text = json.dumps(self.cfg)
        self.assertNotRegex(text, r'/tmp/|/home/|127\.0\.0\.1|localhost|api[_-]?key', )


class Pinning(unittest.TestCase):
    def test_pi_is_pinned_exactly_in_package_and_lockfile(self):
        pkg = json.loads((hc.PI_DIR / 'package.json').read_text())
        self.assertEqual(pkg['dependencies'], {hc.PI_PACKAGE: hc.PI_VERSION})
        lock = json.loads((hc.PI_DIR / 'package-lock.json').read_text())
        self.assertEqual(lock['packages']['']['dependencies'], {hc.PI_PACKAGE: hc.PI_VERSION})
        self.assertEqual(lock['packages']['node_modules/' + hc.PI_PACKAGE]['version'], hc.PI_VERSION)
        for name, entry in lock['packages'].items():
            if name:
                self.assertRegex(entry['version'], r'^\d+\.\d+\.\d+', name)
                self.assertIn('integrity', entry, name)

    def test_the_bare_inputs_equal_the_v07_sources(self):
        prompt, tools = hc.load_bare_inputs()
        self.assertEqual(prompt, ev5.S01_SYSTEM_PROMPT_V5)
        runner = ObservableRunnerV7(demo.factory(demo.load_fixtures()[0], [])())
        want = [t['function'] for t in ev5.s01_tools(runner.tool_definitions())]
        self.assertEqual(tools, [{'name': t['name'], 'description': t['description'], 'inputSchema': t['parameters']} for t in want])
        self.assertEqual([t['name'] for t in tools], hc.V07_REFERENCE['tools'])


class V07Reference(unittest.TestCase):
    """The description of today's loop is pinned to the code, so it cannot drift without a test failing."""

    def test_limits_and_window(self):
        ref = hc.V07_REFERENCE
        sig = inspect.signature(la.AdapterConfig.__init__).parameters
        self.assertEqual(ref['memory_window_exchanges'], sig['memory_window'].default)
        self.assertEqual(ref['max_nudges_for_non_tool_replies'], sig['max_nudges'].default)
        self.assertEqual(ref['max_attempts_per_day'], ar5.MAX_ATTEMPTS_PER_DAY)
        self.assertEqual(ref['max_total_attempts'], ar5.MAX_TOTAL_ATTEMPTS)
        self.assertIn(ref['nudge_text'], (SRC / 'llm_adapter.py').read_text())
        self.assertEqual(ref['checker'], 'dynamic_verifier_v7')
        self.assertTrue((SRC / (ref['checker'] + '.py')).exists())


class Independence(unittest.TestCase):
    @staticmethod
    def imports(path):
        """Names of project modules a file imports (relative imports only), e.g. {'harness_config', 'eval19'}."""
        out = set()
        for node in ast.walk(ast.parse(Path(path).read_text())):
            if isinstance(node, ast.ImportFrom) and node.level:
                out |= {node.module} if node.module else {a.name for a in node.names}
        return out

    def test_the_harness_modules_import_no_v07_loop_or_world_code(self):
        files = sorted(SRC.glob('harness_*.py'))
        self.assertGreaterEqual(len(files), 3)
        for path in files:
            for mod in self.imports(path):
                # the model shim reuses the money guards (adapters); nothing may reach the world, runner or checker
                # harness_langfuse reuses the Langfuse client and the string sanitiser from `tracing` (an export helper, not loop, world or checker code)
                allowed = (mod.startswith('harness_') or (path.name in ('harness_model_shim.py', 'harness_sarvam_total.py') and mod in MONEY_GUARDS)
                           or (path.name == 'harness_langfuse.py' and mod == 'tracing'))
                self.assertTrue(allowed, (path.name, mod))

    def test_the_independent_checker_imports_no_harness_code(self):
        for path in sorted(SRC.glob('dynamic_verifier*.py')):
            self.assertFalse([m for m in self.imports(path) if 'harness' in m], path.name)


if __name__ == '__main__':
    unittest.main()
