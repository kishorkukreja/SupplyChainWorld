"""The v0.8 world server with trimmed read output (issue #75, switch `output_shaping`).

Beside `world_mcp_v8` (untouched). The world kernel, the transcript the independent checker reads and every action reply are
exactly the v0.8 ones. Only the TEXT of a `read_state` reply for the whole view (no section, or section "all") changes: the
static `rules.conventions` block (about half of that reply, and already given in full in the first observation) is replaced by a
short note. `read_state` with section "rules" still returns it in full, so no fact is out of reach. Action replies are not
touched, so the changes-only observations the harness's state record is built from stay whole.

All numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json

from . import world_mcp_v8 as v8

OMITTED_NOTE = ('rules.conventions left out here (static text, shown in full in the first observation); '
                'read_state with section "rules" returns it in full')


def shape_reply(tool, arguments, text):
    """The trimmed text of one reply. Anything that is not a whole-view read_state answer is returned unchanged."""
    if tool != 'read_state' or not isinstance(arguments, dict) or arguments.get('section', 'all') != 'all' or set(arguments) - {'section'}:
        return text
    try:
        reply = json.loads(text)
    except (TypeError, ValueError):
        return text
    data = reply.get('data') if isinstance(reply, dict) else None
    rules = data.get('rules') if isinstance(data, dict) else None
    if reply.get('accepted') is not True or not isinstance(rules, dict) or 'conventions' not in rules:
        return text
    reply['data'] = dict(data, rules=dict(rules, conventions={'omitted': OMITTED_NOTE}))
    return json.dumps(reply, sort_keys=True)


class ShapedWorldSession(v8.WorldSessionV8):
    def call(self, tool, arguments):
        text = super().call(tool, arguments)
        return shape_reply(tool, arguments, text)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--dir', required=True)
    ap.add_argument('--tool-set', choices=('v0.7', 'v0.8', 'v0.8_described'), default='v0.8')
    ap.add_argument('--output-shaping', choices=('v0.7', 'trimmed'), default='v0.7')
    a = ap.parse_args(argv)
    cls = ShapedWorldSession if a.output_shaping == 'trimmed' else v8.WorldSessionV8
    v8.serve(cls(v8.fixture_by_id(a.fixture), a.dir), a.tool_set)


if __name__ == '__main__':
    main()
