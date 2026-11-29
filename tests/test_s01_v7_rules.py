"""S01 v0.7: every refusal the world or runner can give has a stated rule, and the stated rules carry no outcome words.

Mirrors the v0.5 and v0.6 stated-rules tests for the v0.7 table (`RULES_V7`). The model-facing prompt of the frozen
eval19 harness is built from the v0.6 table and is not edited here; what is checked for v0.7 is the table itself, the
tool definitions the v0.7 runner gives an agent, and the conventions block the agent sees.

Traceability: change 2 (reason text is a stated rule) -> test_the_new_refusal_reason_is_mapped_and_says_what_to_do.
change 1 and 3 (the lateness line and the changes-only observations are stated to the agent) -> the convention tests.
"""
import ast
import json
import unittest
from pathlib import Path

import support  # noqa: F401
from supplychainworld import dynamic_demo_v7 as demo
from supplychainworld.agent_runner_v7 import (CONVENTION_RULE_IDS_V7, REJECTION_RULES_V7, RULES_V7, TOOL_RULES_V7, ObservableRunnerV7,
                                              rule_for_reason_v7)
from supplychainworld.dynamic_v7 import CONVENTION_PARAMETERS_V7, CONVENTION_STATEMENTS_V7
from supplychainworld.dynamic_verifier_v6 import OUTCOME_WORDS
from test_eval19_v2 import literal_text, reasons_in

SRC = Path(__file__).resolve().parents[1] / 'src' / 'supplychainworld'
ENFORCING = ('dynamic_v3.py', 'dynamic_v4.py', 'dynamic_v5.py', 'dynamic_v6.py', 'dynamic_v7.py', 'agent_runner_v3.py',
             'agent_runner_v4.py', 'agent_runner_v5.py', 'agent_runner_v6.py', 'agent_runner_v7.py')
FIXTURES = {f['fixture_id']: f for f in demo.load_fixtures()}


def named_reasons_in(source):
    """Reasons given to `_reject` as a module-level constant name (the v0.7 world names its two quantity reasons)."""
    tree = ast.parse(source)
    consts = {n.targets[0].id: n.value.value for n in tree.body
              if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
              and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == '_reject' \
                and len(node.args) >= 3 and isinstance(node.args[2], ast.Name) and node.args[2].id in consts:
            out.append(consts[node.args[2].id])
    return out


def all_reasons():
    found = {}
    for name in ENFORCING:
        source = (SRC / name).read_text()
        for r in reasons_in(source) + named_reasons_in(source):
            found.setdefault(r, []).append(name)
    return found


class StatedRules(unittest.TestCase):
    def test_the_scan_finds_the_new_reason_in_the_v07_world(self):
        found = all_reasons()
        self.assertIn('quantity must be above zero', found)
        self.assertIn('dynamic_v7.py', found['quantity must be above zero'])

    def test_the_scan_reads_named_reasons_and_the_plain_reader_skips_them(self):
        src = "REASON = 'a named rule'\nclass W:\n    def go(self):\n        return self._reject('x', {}, REASON)\n"
        self.assertEqual(named_reasons_in(src), ['a named rule'])
        self.assertEqual(reasons_in(src), [])
        self.assertIsNone(literal_text(ast.parse('x = REASON').body[0].value))
        self.assertGreaterEqual(len(all_reasons()), 28)

    def test_every_enforced_reason_maps_to_a_rule_in_the_v07_table(self):
        for reason in all_reasons():
            rule = rule_for_reason_v7(reason)
            self.assertIsNotNone(rule, f'{reason!r} has no stated rule in agent_runner_v7.REJECTION_RULES_V7')
            self.assertIn(rule, RULES_V7)

    def test_the_new_refusal_reason_is_mapped_and_says_what_to_do(self):
        self.assertEqual(rule_for_reason_v7('quantity must be above zero'), 'whole_units')
        self.assertIn('above zero', RULES_V7['whole_units'])
        self.assertIn('advance the day', RULES_V7['whole_units'])
        self.assertNotIn('0 or more', RULES_V7['whole_units'])

    def test_the_tool_definitions_carry_the_sentences_for_the_rules_they_name(self):
        defs = ObservableRunnerV7(demo.factory(FIXTURES['s07-sudden-5d'])()).tool_definitions()
        self.assertEqual({d['name'] for d in defs}, set(TOOL_RULES_V7))
        for d in defs:
            self.assertEqual(d['rules'], list(TOOL_RULES_V7[d['name']]))
            for r in d['rules']:
                self.assertIn(r, RULES_V7)
        self.assertIn('whole_units', TOOL_RULES_V7['release_production'])
        self.assertIn('whole_units', TOOL_RULES_V7['commit_recovery'])

    def test_the_stated_rules_and_conventions_never_name_an_outcome_class_or_a_private_marker(self):
        blob = (json.dumps(RULES_V7) + json.dumps(CONVENTION_STATEMENTS_V7)).lower()
        for word in OUTCOME_WORDS + ('delay_outcome', 'delayed_arrival_day', 'answer key', 'oracle'):
            self.assertNotIn(word, blob)

    def test_every_convention_sentence_is_a_rule_and_is_in_the_block_the_agent_sees(self):
        block = ObservableRunnerV7(demo.factory(FIXTURES['s07-sudden-5d'])()).view()['rules']['conventions']
        self.assertEqual(block['statements'], CONVENTION_STATEMENTS_V7)
        self.assertEqual(block['parameters'], CONVENTION_PARAMETERS_V7)
        for key, sentence in CONVENTION_STATEMENTS_V7.items():
            self.assertEqual(RULES_V7['convention_' + key], sentence)
            self.assertIn('convention_' + key, CONVENTION_RULE_IDS_V7)
        for k in ('lateness_line', 'quantities_above_zero', 'changes_only_observations'):
            self.assertIn(k, CONVENTION_STATEMENTS_V7)

    def test_the_lateness_sentence_says_it_is_arithmetic_and_never_a_forecast(self):
        s = CONVENTION_STATEMENTS_V7['lateness_line'].lower()
        self.assertIn('arithmetic', s)
        self.assertIn('does not say whether or for how long', s)

    def test_a_new_unmapped_rejection_would_be_caught(self):
        src = "class W:\n    def go(self):\n        return self._reject('x', {}, 'a brand new rule nobody stated')\n"
        self.assertEqual(reasons_in(src), ['a brand new rule nobody stated'])
        self.assertIsNone(rule_for_reason_v7('a brand new rule nobody stated'))

    def test_the_v07_table_keeps_every_v06_rejection_mapping(self):
        from supplychainworld.agent_runner_v6 import REJECTION_RULES_V6
        for pair in REJECTION_RULES_V6:
            self.assertIn(pair, REJECTION_RULES_V7)


if __name__ == '__main__':
    unittest.main()
