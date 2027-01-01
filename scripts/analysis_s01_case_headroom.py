"""How much room each S01 v0.9 case leaves, measured with no model (design spec docs/harness-next-version-spec.md, section 3).

For one fixture, plays the real v0.9 world through its own tool interface with a fixed scripted policy: optional recovery buys on day 1 and
day 2 (expedite or alternate, 2, 4, 6 or 8 units), then every day releases as much production as capacity, material on hand and open demand
allow, then closes the day. Each run is graded by the independent checker (`episode_grade.grade_episode`), never by the simulator's own flag.

The search is coarse on purpose (two buy days, steps of 2 units, greedy production), so a best cost found here is an UPPER bound on the best
possible cost and a best on-time-in-full found here is a LOWER bound on what is reachable. It is a measuring stick for the harness, not a
helper for a model: its output must never be shown to an agent. All numbers are PROVISIONAL, needs practitioner value.

Usage: PYTHONPATH=src python scripts/analysis_s01_case_headroom.py s09-alt-cheaper-10d
"""
import itertools
import json
import os
import sys
import tempfile

from supplychainworld import episode_grade as eg
from supplychainworld import world_mcp_v9 as w


def play(fixture_id, buys):
    """buys: {day: [(choice, quantity), ...]}. Returns the checker's grading of the finished episode."""
    out = tempfile.mkdtemp(prefix='scw-headroom-')
    session = w.WorldSessionV9(w.fixture_by_id(fixture_id), out)

    def call(tool, args=None):
        r = session.call(tool, args or {})
        return json.loads(r) if isinstance(r, str) else r
    for _ in range(60):
        r = call('read_state')
        if 'data' not in r or r['data']['clock']['phase'] != 'action':
            break
        day = r['data']['clock']['current_day']
        for choice, qty in buys.get(day, []):
            call('commit_recovery', {'choice': choice, 'quantity': qty})
        d = call('read_state')['data']
        st, cap = d['state'], d['rules']['capacity']
        q = max(0, min(cap, st.get('component_on_hand', 0), st.get('open_demand', 0) - st.get('finished_on_hand', 0)))
        if q > 0:
            call('release_production', {'quantity': q})
        call('advance_day', {})
    session._write_episode()
    return eg.grade_episode(fixture_id, os.path.join(out, 'episode.json'))


def main(fixture_id):
    mx = w.fixture_by_id(fixture_id)['scenario']['alternate_max_units']
    options = [None] + [(c, q) for c in ('expedite', 'alternate') for q in range(2, mx + 1, 2)]
    rows = []
    for a, b in itertools.product(options, options):
        buys = {}
        if a:
            buys[1] = [a]
        if b:
            buys[2] = [b]
        g = play(fixture_id, buys)
        if not g['completed'] or g['violations']:
            continue
        s = g['scorecard']
        rows.append({'buys': {str(k): v for k, v in buys.items()}, 'otif_met': s['service']['otif_orders_met'], 'orders': s['service']['orders_total'],
                     'net_cost': s['cost']['net_cost'], 'unit_days_late': s['service']['unit_days_late']})
    base = next(r for r in rows if not r['buys'])
    top = max(r['otif_met'] for r in rows)
    print(json.dumps({'fixture': fixture_id, 'runs': len(rows), 'do_nothing': base, 'best_otif': top, 'orders': base['orders'],
                      'cheapest_with_best_otif': min(r['net_cost'] for r in rows if r['otif_met'] == top),
                      'cheapest_overall': min(r['net_cost'] for r in rows), 'least_late': min(r['unit_days_late'] for r in rows)}, sort_keys=True))


if __name__ == '__main__':
    main(sys.argv[1])
