"""Mocked dry run of Pi bare for the check plan: real Pi, real model shim, real S01 v0.7 world, mock model edge. No model call, no key,
no network. The mock edge plays the scripted policy's calls as native tool calls and reports usage; what it measures is real
(request bytes through Pi and the shim, calls, the checker's verdict, the shim's counters), what it models is stated in the output.

    PYTHONPATH=src python tests/support/bare_dry_run.py --write evidence/harness-bare-check/dry_run.json
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'scripts'))

import support  # noqa: E402,F401
import harness_bare_episode as be  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import world_mcp_v7 as w  # noqa: E402
from supplychainworld.agent_runner_v7 import ObservableRunnerV7, scripted_policy_v7  # noqa: E402
from supplychainworld.dynamic_demo_v7 import factory  # noqa: E402

SCHEMA = 'harness-bare-dry-run-1'
BYTES_PER_TOKEN_PLACEHOLDER = 4          # only so the mock reports some usage; the cost model uses calibrated ratios, not this


def reply(content=None, calls=None, usage=None):
    msg = {'role': 'assistant', 'content': content}
    if calls:
        msg['tool_calls'] = calls
    body = {'id': 'x', 'model': 'upstream', 'choices': [{'index': 0, 'message': msg, 'finish_reason': 'tool_calls' if calls else 'stop'}],
            'usage': usage}
    return 200, {}, json.dumps(body).encode()


def scripted_calls(fixture):
    """The calls of the scripted combo policy as Pi tool calls, a distinct action_id on every commitment."""
    t = ObservableRunnerV7(factory(fixture, [])()).run(scripted_policy_v7('combo_on_alert'))
    out, n = [], 0
    for a in t['attempts']:
        args = dict(a['arguments'])
        if a['tool'] == 'commit_recovery':
            n += 1
            args['action_id'] = 'lot%d' % n
        out.append(('c%d' % (len(out) + 1), 'mcp__world__' + a['tool'], args))
    return out


def scripted_edge(calls, *, as_text=False):
    """A mock transport that answers request n with call n (native, or as JSON text for the translation path), then 'done'."""
    count = [0]

    def edge(request):
        count[0] += 1
        usage = {'prompt_tokens': max(1, len(request['body']) // BYTES_PER_TOKEN_PLACEHOLDER), 'completion_tokens': 50}
        if count[0] <= len(calls):
            cid, name, args = calls[count[0] - 1]
            if as_text:
                return reply(content=json.dumps({'tool': name, 'arguments': args}), usage=usage)
            return reply(calls=[{'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}], usage=usage)
        return reply(content='done', usage=usage)
    return edge


def one(model, provider, fixture_id, *, as_text=False, translation=None, allowance=1500.0, request_cap=None, budget=None, fresh=True):
    fixture = w.fixture_by_id(fixture_id)
    calls = scripted_calls(fixture)
    if fresh:
        support.fresh_ledger(160.43)                                # a throwaway copy of the starting balance, never the real ledger
    if provider == 'sarvam' and budget is None:
        budget = bc.RunBudget(allowance, sat.status()['spent_inr'])
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as ledger:
        res = be.run_episode(fixture_id, model, provider, transports={provider: scripted_edge(calls, as_text=as_text)},
                             keys={provider: 'mock-key-held-by-python'}, workdir=root, ledger_dir=ledger,
                             allowance_inr=None if provider == 'sarvam' else allowance, budget=budget if provider == 'sarvam' else None,
                             translation=translation, request_cap=request_cap)
    res['scripted_calls'] = len(calls)
    return res


def dry_run():
    rows = []
    for m in bc.MODELS:
        for fid in bc.FIXTURES:
            res = one(m['id'], m['provider'], fid)
            g = res['grade'] or {}
            rows.append({'model': m['id'], 'provider': m['provider'], 'fixture_id': fid, 'scripted_calls': res['scripted_calls'],
                         'requests': res['requests'], 'request_bytes': res['request_bytes'], 'stop': res['stop'],
                         'completed': g.get('completed'), 'feasible': g.get('verifier_feasible'), 'replay': g.get('replay_reproduced'),
                         'leaks': g.get('observation_leaks'), 'invalid_actions': g.get('invalid_actions')})
    return {'schema': SCHEMA, 'what_is_real': 'request bytes through real Pi and the real shim, call counts, the independent checker verdict, '
            'the shim counters', 'what_is_modelled': 'the model (a scripted policy; usage is a placeholder), so call counts and tokens '
            'of a real model come from eval19-5, not from here', 'episodes': rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write')
    args = ap.parse_args()
    out = dry_run()
    text = json.dumps(out, indent=1, sort_keys=True) + '\n'
    if args.write:
        Path(args.write).parent.mkdir(parents=True, exist_ok=True)
        Path(args.write).write_text(text)
    bad = [r for r in out['episodes'] if not (r['completed'] and r['feasible'] and r['replay'] and not r['leaks'] and not r['stop'])]
    print('%d episodes, %d not clean' % (len(out['episodes']), len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
