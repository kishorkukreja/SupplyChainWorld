"""The hooks world server (stage 3 and hooks switches) on the S01 v0.9 world (tool_set v0.9).

Beside `world_mcp_hooked` (untouched). The session is that one with the v0.9 world and runner underneath: the class below only
puts `WorldSessionV9` where `WorldSessionV8` sat in the chain, so the prechecks, calculators, hooks, permissions, journal rebuild
and repeat-safe `action_id` are exactly the v0.8 ones. The tool list is `world_tools_v9.json` (+ the calculators), so
`advance_day` takes `days`. The server is a separate process; it swaps the tool loader for its own lifetime only.

All numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json
import os
import sys

from . import advisor_shim_client as asc
from . import harness_advisor as ha
from . import harness_hooks as hh
from . import harness_precheck as hp
from . import world_mcp_hooked as hooked
from . import world_mcp_v8 as v8
from . import world_mcp_v9 as w9
from .agent_runner_v9 import RULES_V9, rule_for_reason_v9


class HookedWorldSessionV9(hooked.HookedWorldSession, w9.WorldSessionV9):
    """Hooks, prechecks and calculators over the v0.9 world. MRO: Hooked, Checked, WorldSessionV9, WorldSessionV8, WorldSession.

    With an `advisor` (harness_advisor.Advisor) it also answers `ask_advisor`: that call never reaches the world's runner, so it changes
    no state, takes no day and is not in the world's journal or transcript; its own record is advice.jsonl."""

    def __init__(self, *args, advisor=None, **kw):
        self.advisor = advisor
        super().__init__(*args, **kw)

    def call(self, tool, arguments):
        if tool == ha.TOOL_NAME and self.advisor is not None:
            if self.halted:
                return super().call(tool, arguments)
            # What the advisor may see of a refusal is the world's own FIXED rule sentence for it, never the refusal text itself (which
            # could echo what the agent wrote) and never the arguments. A refusal with no mapped rule is just "refused".
            attempts = []
            for a in self.episode()['transcript']['attempts']:
                if a.get('accepted') is False and isinstance(a.get('reason'), str):
                    rule = rule_for_reason_v9(a['reason'])
                    attempts.append({'day': a.get('day'), 'tool': a.get('tool'), 'accepted': False,
                                     'arguments': a.get('arguments'), 'reason': RULES_V9.get(rule, 'refused by the world') if rule else 'refused by the world'})
            if self.blocked is not None:       # a call the precheck refused is a refused action too, though it never reached the world
                attempts += [{'day': r.get('day'), 'tool': r.get('tool'), 'arguments': r.get('arguments'), 'accepted': False,
                              'reason': 'refused by the pre-check rule %s' % str(r.get('rule'))[:60]}
                             for r in self.blocked.records() if not r.get('passed_through')]
            return self.advisor.call(arguments, self._runner.view(), attempts)
        return super().call(tool, arguments)


def main(argv=None):
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--dir', required=True)
    ap.add_argument('--tool-set', choices=('v0.9',), default='v0.9')
    ap.add_argument('--hooks-before', choices=('off', 'on'), default='off')
    ap.add_argument('--retries', choices=('0', '1', '2'), default=str(hp.DEFAULT_LIMIT))
    ap.add_argument('--domain-tools', choices=('off', 'calculators', 'calculators_whatif'), default='off')
    ap.add_argument('--advisor', choices=ha.MODES, default='off')
    ap.add_argument('--advisor-model', default=None)
    ap.add_argument('--granted', choices=tuple(hh.MODES), default='all')
    for flag in ('--hooks-after', '--hooks-day-end', '--hooks-error'):
        ap.add_argument(flag, choices=('off', 'on'), default='off')
    a = ap.parse_args(argv)
    advisor = None
    if a.advisor != 'off':
        url, token = os.environ.get('SCW_ADVISOR_URL'), os.environ.get('SCW_ADVISOR_AUTH')
        if not url or not token or not a.advisor_model:
            raise SystemExit('the advisor needs --advisor-model and the host-given SCW_ADVISOR_URL and SCW_ADVISOR_AUTH')
        advisor = ha.Advisor(a.advisor, a.advisor_model, asc.ShimAdvisor(url, token), a.dir, fixture_id=a.fixture)
    session = HookedWorldSessionV9(w9.fixture_by_id(a.fixture), a.dir, advisor=advisor, granted=a.granted, hooks_after=a.hooks_after == 'on',
                                   hooks_day_end=a.hooks_day_end == 'on', hooks_error=a.hooks_error == 'on',
                                   hooks_before=a.hooks_before == 'on', retries=int(a.retries), domain_tools=a.domain_tools if a.domain_tools != 'off' else False)
    extra = [ha.ASK_ADVISOR_TOOL] if advisor is not None else []
    v8.load_tools = lambda _tool_set: w9.load_tools() + extra        # this process serves only v0.9
    plain_listing = hooked.listed_tools
    hooked.listed_tools = lambda sess, ts: plain_listing(sess, ts) + extra     # the advisor tool is not one of the world's three authorities
    hooked.serve(session, 'v0.9', sys.stdin, sys.stdout)


if __name__ == '__main__':
    main()
