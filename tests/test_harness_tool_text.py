"""Issue #113: the tool text review arm `tool_set=v0.8_described`.

Property tests: the rule that builds the new text (nothing is removed that the model cannot still read, schemas are only tightened,
the world does not care which text it was listed with). Fuzz: bad switch values and bad tool-set names are refused cleanly.
End to end: stock Pi offers exactly the new text and a whole episode through Pi is accepted by the checker and replay.
No real model call; the stand-in server plays a scripted policy.
"""
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

import support  # noqa: F401
from supplychainworld import harness_config as hc
from supplychainworld import harness_context as hx
from supplychainworld import harness_pi_runner as pr
from supplychainworld import harness_standin as hs
from supplychainworld import world_mcp_v8 as w
from supplychainworld.agent_runner_v7 import ObservableRunnerV7, scripted_policy_v7
from supplychainworld.agent_runner_v8 import ID_TOOLS, replay_v8
from supplychainworld.dynamic_demo_v7 import factory
from supplychainworld.dynamic_verifier_v7 import verify_run
from test_harness_context import calls
from test_harness_pi_runtime import need_pi

ROOT = Path(__file__).resolve().parents[1]
BARE = ROOT / 'harness' / 'pi' / 'bare'
FIXTURE = w.fixture_by_id('s07-sudden-5d')
SCRIPT = ROOT / 'scripts' / 'generate_harness_bare_v8d.py'
FAST = settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))

# The v0.7 and v0.8 text, frozen: the new arm sits beside them and never edits them.
FROZEN = {'system_prompt.txt': '9976bce00b3c914cf79cc3b10cfae22716dc1f021d0db4642a40247bd9549f3f',
          'world_tools.json': '2b341ee26216aa1cb3b121e9e6bacf0cc972be26bc737fc64788f61a8250952b',
          'system_prompt_v8.txt': '22c191c8f7831b1f4cfa57a3eca321922bcc16590e411f88b78e11f0287a6e70',
          'world_tools_v8.json': '29f340e468fe448fd2feedc46d43bca4638dafd1487f7697be5c9b4baffbdd14'}


def load_generator():
    import importlib.util
    spec = importlib.util.spec_from_file_location('gen_v8d', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = load_generator()
OLD = {t['name']: t for t in json.loads((BARE / 'world_tools_v8.json').read_text())}
NEW = {t['name']: t for t in json.loads((BARE / 'world_tools_v8d.json').read_text())}
PROMPT = (BARE / 'system_prompt_v8.txt').read_text(encoding='utf-8')


def violations(schema, value, path='$'):
    """A small JSON-Schema check for the keywords the six tools use: type, properties, required, enum, minimum, min/maxLength,
    additionalProperties. Returns the problems found (empty means the value is valid)."""
    out = []
    t = schema.get('type')
    if t == 'object':
        if not isinstance(value, dict):
            return ['%s: not an object' % path]
        props = schema.get('properties', {})
        for k in schema.get('required', []):
            if k not in value:
                out.append('%s: missing %s' % (path, k))
        for k, v in value.items():
            if k in props:
                out += violations(props[k], v, path + '.' + k)
            elif schema.get('additionalProperties') is False:
                out.append('%s: extra %s' % (path, k))
    elif t == 'integer':
        if isinstance(value, bool) or not isinstance(value, int):
            return ['%s: not an integer' % path]
        if 'minimum' in schema and value < schema['minimum']:
            out.append('%s: below minimum' % path)
    elif t == 'string':
        if not isinstance(value, str):
            return ['%s: not a string' % path]
        if 'minLength' in schema and len(value) < schema['minLength']:
            out.append('%s: too short' % path)
        if 'maxLength' in schema and len(value) > schema['maxLength']:
            out.append('%s: too long' % path)
    if 'enum' in schema and value not in schema['enum']:
        out.append('%s: not in enum' % path)
    return out


class TheOldTextIsUntouched(unittest.TestCase):
    def test_the_v07_and_v08_files_are_byte_for_byte_what_they_were(self):
        for name, digest in FROZEN.items():
            self.assertEqual(hashlib.sha256((BARE / name).read_bytes()).hexdigest(), digest, name)

    def test_the_default_arm_is_still_pi_bare_with_v07_text(self):
        cfg = hc.build_config({})
        self.assertEqual(cfg['arm'], 'pi_bare')
        self.assertEqual(cfg['switches']['tool_set'], 'v0.7')
        prompt, tools = hc.load_bare_inputs('v0.7')
        self.assertEqual(prompt, (BARE / 'system_prompt.txt').read_text())
        self.assertEqual(tools, json.loads((BARE / 'world_tools.json').read_text()))

    def test_the_new_arm_is_off_by_default_changes_the_hash_and_keeps_the_v08_prompt(self):
        c0, c8, cd = hc.build_config({}), hc.build_config({'tool_set': 'v0.8'}), hc.build_config({'tool_set': 'v0.8_described'})
        self.assertEqual(cd['arm'], 'pi_custom')
        self.assertEqual(len({hc.config_hash(c) for c in (c0, c8, cd)}), 3)
        self.assertEqual(cd['system_prompt_sha256'], c8['system_prompt_sha256'])
        self.assertNotEqual(cd['tools'], c8['tools'])
        self.assertEqual(hc.load_bare_inputs('v0.8_described')[1], list(NEW.values()))


class TheGeneratorIsPinned(unittest.TestCase):
    def test_the_files_are_what_the_generator_writes(self):
        out, report = GEN.build()
        self.assertEqual(json.dumps(out, indent=2, sort_keys=True) + '\n', (BARE / 'world_tools_v8d.json').read_text())
        self.assertEqual(GEN.plain_language(report), (ROOT / 'docs' / 'harness-tool-text-v8d.md').read_text())

    def test_the_before_and_after_document_shows_every_tool_before_and_after(self):
        doc = (ROOT / 'docs' / 'harness-tool-text-v8d.md').read_text()
        for name, old in OLD.items():
            self.assertIn('## `%s`' % name, doc)
            self.assertIn(old['description'], doc)
            self.assertIn(NEW[name]['description'], doc)


class NothingIsLostAndNothingIsLoosened(unittest.TestCase):
    def test_names_arguments_required_enums_and_minimums_are_the_same_except_for_action_id(self):
        self.assertEqual(list(OLD), list(NEW))
        for name, old in OLD.items():
            new = NEW[name]
            self.assertEqual({k: v for k, v in old.items() if k not in ('description', 'inputSchema')},
                             {k: v for k, v in new.items() if k not in ('description', 'inputSchema')})
            op, np_ = old['inputSchema']['properties'], new['inputSchema']['properties']
            self.assertEqual(list(op), list(np_))
            self.assertEqual({k: v for k, v in old['inputSchema'].items() if k != 'properties'},
                             {k: v for k, v in new['inputSchema'].items() if k != 'properties'})
            for k in op:
                if k != 'action_id':
                    self.assertEqual(op[k], np_[k])

    def test_action_id_is_only_tightened(self):
        for name in ID_TOOLS:
            old, new = OLD[name]['inputSchema']['properties']['action_id'], NEW[name]['inputSchema']['properties']['action_id']
            self.assertEqual(new['type'], old['type'])
            self.assertEqual((new['minLength'], new['maxLength']), (1, 64))
            self.assertNotIn('action_id', NEW[name]['inputSchema'].get('required', []))

    def test_every_removed_sentence_is_word_for_word_in_the_system_prompt_and_every_other_one_stays(self):
        for name, old in OLD.items():
            new_text = NEW[name]['description']
            parts = GEN.sentences(old['description'])
            self.assertIn(parts[0], new_text)
            for s in parts:
                self.assertTrue(s in new_text or s in PROMPT, (name, s))
            _, removed = GEN.review(old, PROMPT)
            for s in removed:
                self.assertIn(s, PROMPT)
                self.assertNotIn(s, new_text)

    def test_the_new_text_is_not_longer_than_the_old_text_plus_the_unit_and_example(self):
        for name, old in OLD.items():
            unit, example = GEN.UNIT_AND_EXAMPLE[name]
            self.assertLessEqual(len(NEW[name]['description']), len(old['description']) + len(unit) + len(example) + 2)
        self.assertLess(sum(len(t['description']) for t in NEW.values()), sum(len(t['description']) for t in OLD.values()))

    def test_every_tool_states_a_unit_and_gives_an_example_that_its_own_schema_accepts(self):
        for name, new in NEW.items():
            text = new['description']
            unit, example = GEN.UNIT_AND_EXAMPLE[name]
            self.assertIn(unit, text)
            ex = re.search(r'Example: (\{.*?\})(?: |\.|$)', text)
            self.assertIsNotNone(ex, name)
            args = json.loads(ex.group(1))
            self.assertEqual(violations(new['inputSchema'], args), [], (name, args))
            self.assertEqual(violations(OLD[name]['inputSchema'], args), [], (name, args))

    @FAST
    @given(st.lists(st.sampled_from(sorted(OLD)), min_size=1, max_size=6), st.data())
    def test_the_rule_applied_to_any_tool_list_never_removes_a_sentence_missing_from_the_prompt(self, names, data):
        extra = data.draw(st.lists(st.text(alphabet='abcdefgh .', min_size=1, max_size=30), max_size=3))
        for n in names:
            tool = json.loads(json.dumps(OLD[n]))
            tool['description'] += ' ' + '. '.join(extra)
            new, removed = GEN.review(tool, PROMPT)
            for s in removed:
                self.assertIn(s, PROMPT)
            for s in GEN.sentences(tool['description']):
                self.assertTrue(s in new['description'] or s in PROMPT)

    def test_no_hidden_state_in_the_new_text(self):
        self.assertEqual(hx.scan_package(json.dumps(list(NEW.values())), FIXTURE['fixture_id']), [])


class TheWorldDoesNotCareWhichTextItWasListedWith(unittest.TestCase):
    @staticmethod
    def run_seq(tool_set, seq):
        msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}]
        for i, (tool, args) in enumerate(seq):
            msgs.append({'jsonrpc': '2.0', 'id': i + 2, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}})
        out = io.StringIO()
        w.serve(w.WorldSessionV8(FIXTURE), tool_set, io.StringIO('\n'.join(json.dumps(m) for m in msgs) + '\n'), out)
        lines = [json.loads(x) for x in out.getvalue().splitlines()]
        return lines[0], lines[1:]

    @FAST
    @given(st.lists(calls(), min_size=1, max_size=10))
    def test_the_same_calls_get_byte_identical_replies_on_v08_and_v08_described(self, seq):
        l8, r8 = self.run_seq('v0.8', seq)
        ld, rd = self.run_seq('v0.8_described', seq)
        self.assertEqual(r8, rd)
        self.assertNotEqual(l8, ld)

    def test_the_server_lists_the_new_text_and_nothing_else_changes(self):
        listed, _ = self.run_seq('v0.8_described', [])
        self.assertEqual(listed['result']['tools'], list(NEW.values()))


class BadValuesAreRefusedCleanly(unittest.TestCase):
    @FAST
    @given(st.text(max_size=20))
    def test_an_unknown_tool_set_is_refused_everywhere(self, name):
        if name in ('v0.7', 'v0.8', 'v0.8_described'):
            return
        with self.assertRaises(ValueError):
            hc.validate_switches({'tool_set': name})
        with self.assertRaises(ValueError):
            hc.load_bare_inputs(name)
        with self.assertRaises(KeyError):
            w.load_tools(name)

    def test_near_misses_are_not_accepted(self):
        for name in ('v0.8_Described', 'v0.8-described', 'v0.8_described ', 'v0.8d', 'described'):
            with self.assertRaises(ValueError):
                hc.validate_switches({'tool_set': name})


def plan():
    t = ObservableRunnerV7(factory(FIXTURE, [])()).run(scripted_policy_v7('combo_on_alert'))
    out, n = [], 0
    for a in t['attempts']:
        args = dict(a['arguments'])
        if a['tool'] in ID_TOOLS:
            n += 1
            args['action_id'] = 'act%d' % n
        out.append(('c%d' % (len(out) + 1), 'mcp__world__' + a['tool'], args))
    return out


PLAN = plan()


@need_pi
class ThroughStockPi(unittest.TestCase):
    def test_pi_offers_exactly_the_new_text_and_a_whole_episode_is_accepted(self):
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(policy=hs.planned_calls_policy(PLAN)) as srv:
            with pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable,
                                 mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches={'tool_set': 'v0.8_described'},
                                 mcp_args=['-m', 'supplychainworld.world_mcp_v8', '--fixture', FIXTURE['fixture_id'],
                                           '--dir', str(Path(root) / 'world'), '--tool-set', 'v0.8_described']) as s:
                s.prompt('The plant is open. First observation:\n' + json.dumps(w.WorldSessionV8(FIXTURE).initial_observation()))
            offered = {t['function']['name']: t['function'] for t in srv.requests[0]['body']['tools']}
            self.assertEqual(sorted(offered), sorted('mcp__world__' + n for n in NEW))
            for n, t in NEW.items():
                f = offered['mcp__world__' + n]
                self.assertEqual(f['description'], t['description'])
                self.assertEqual(f['parameters'], t['inputSchema'])
            ep = json.loads((Path(root) / 'world' / w.EPISODE).read_text())
            r = verify_run(FIXTURE['scenario'], ep['history'], ep['transcript'], horizon_days=FIXTURE['horizon_days'], scorecard=ep['scorecard'])
            self.assertTrue(r.feasible, r.codes())
            ok, diffs = replay_v8(ep['transcript'], factory(FIXTURE))
            self.assertTrue(ok, diffs)
            ref = w.WorldSessionV8(FIXTURE)
            for _, name, args in PLAN:
                ref.call(name.split('__')[-1], args)
            self.assertEqual(ep['transcript']['final_state'], ref.episode()['transcript']['final_state'])

    def test_the_new_text_works_together_with_trimmed_output_through_pi(self):
        """Both arms on at once: the trimmed-output world server must accept the new tool set (a one-line fix when #112 and #113 joined)."""
        from supplychainworld import harness_config as hc2
        sw = {'tool_set': 'v0.8_described', 'output_shaping': 'trimmed'}
        steps = [hs.tool_step('mcp__world__read_state', {}), hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            args = hc2.world_server_args(hc2.validate_switches(sw), FIXTURE['fixture_id'], str(Path(root) / 'world'))
            with pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable,
                                 mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches=sw, mcp_args=args) as s:
                s.prompt('Begin.')
            offered = {t['function']['name']: t['function']['description'] for t in srv.requests[0]['body']['tools']}
            self.assertEqual(offered['mcp__world__read_state'], NEW['read_state']['description'])
            self.assertIn('omitted', json.dumps(srv.requests[-1]['body']['messages']))

    def test_pi_refuses_an_empty_or_overlong_action_id_before_the_world_sees_it(self):
        steps = [hs.tool_step('mcp__world__advance_day', {'action_id': ''}), hs.tool_step('mcp__world__advance_day', {'action_id': 'x' * 65}),
                 hs.text_step('done')]
        with tempfile.TemporaryDirectory() as root, hs.StandinServer(steps) as srv:
            with pr.PiRpcSession(base_url=srv.base_url, model_id=hs.MODEL_ID, workdir=str(Path(root) / 'w'), mcp_command=sys.executable,
                                 mcp_env={'PYTHONPATH': str(ROOT / 'src')}, switches={'tool_set': 'v0.8_described'},
                                 mcp_args=['-m', 'supplychainworld.world_mcp_v8', '--fixture', FIXTURE['fixture_id'],
                                           '--dir', str(Path(root) / 'world'), '--tool-set', 'v0.8_described']) as s:
                s.prompt('Begin.')
            sent = [m['content'] if isinstance(m['content'], str) else json.dumps(m['content'])
                    for m in srv.requests[-1]['body']['messages'] if m.get('role') == 'tool']
            self.assertEqual(len(sent), 2)
            self.assertIn('expected at least 1 characters', sent[0])
            self.assertIn('expected at most 64 characters', sent[1])
            self.assertFalse((Path(root) / 'world' / w.EPISODE).exists() and json.loads(
                (Path(root) / 'world' / w.EPISODE).read_text())['transcript']['attempts'], 'the world saw a refused call')


if __name__ == '__main__':
    unittest.main()
