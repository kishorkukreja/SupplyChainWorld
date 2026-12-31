"""The hooks world server (stage 3 and hooks switches) on the S01 v0.9 world (tool_set v0.9).

Beside `world_mcp_hooked` (untouched). The session is that one with the v0.9 world and runner underneath: the class below only
puts `WorldSessionV9` where `WorldSessionV8` sat in the chain, so the prechecks, calculators, hooks, permissions, journal rebuild
and repeat-safe `action_id` are exactly the v0.8 ones. The tool list is `world_tools_v9.json` (+ the calculators), so
`advance_day` takes `days`. The server is a separate process; it swaps the tool loader for its own lifetime only.

All numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import sys

from . import harness_hooks as hh
from . import harness_precheck as hp
from . import world_mcp_hooked as hooked
from . import world_mcp_v8 as v8
from . import world_mcp_v9 as w9


class HookedWorldSessionV9(hooked.HookedWorldSession, w9.WorldSessionV9):
    """Hooks, prechecks and calculators over the v0.9 world. MRO: Hooked, Checked, WorldSessionV9, WorldSessionV8, WorldSession."""


def main(argv=None):
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--dir', required=True)
    ap.add_argument('--tool-set', choices=('v0.9',), default='v0.9')
    ap.add_argument('--hooks-before', choices=('off', 'on'), default='off')
    ap.add_argument('--retries', choices=('0', '1', '2'), default=str(hp.DEFAULT_LIMIT))
    ap.add_argument('--domain-tools', choices=('off', 'calculators'), default='off')
    ap.add_argument('--granted', choices=tuple(hh.MODES), default='all')
    for flag in ('--hooks-after', '--hooks-day-end', '--hooks-error'):
        ap.add_argument(flag, choices=('off', 'on'), default='off')
    a = ap.parse_args(argv)
    session = HookedWorldSessionV9(w9.fixture_by_id(a.fixture), a.dir, granted=a.granted, hooks_after=a.hooks_after == 'on',
                                   hooks_day_end=a.hooks_day_end == 'on', hooks_error=a.hooks_error == 'on',
                                   hooks_before=a.hooks_before == 'on', retries=int(a.retries), domain_tools=a.domain_tools == 'calculators')
    v8.load_tools = lambda _tool_set: w9.load_tools()       # this process serves only v0.9
    hooked.serve(session, 'v0.9', sys.stdin, sys.stdout)


if __name__ == '__main__':
    main()
