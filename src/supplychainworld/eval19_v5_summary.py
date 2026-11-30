"""Reporting over an eval19-5 state directory. Reporting only: it reads the per-episode record files (`<state>/s01/*.json`) and never
calls a model, the network or the world.

The general table is `eval19_v3_summary_v2.summarize_v2` (it counts a run as SCORED only if it completed, has a scorecard and at
least one accepted action; every record lands in exactly one status class; USD (OpenRouter) and INR (Sarvam) are kept apart; net cost
is never shown without otif, penalties, cancelled value and unit days late). This module adds, on top of that, the five counts the
eval19-5 plan compares against eval19-3 (C1 to C5) and the integrity gate, each with the plan's own rule for improved, unchanged or
worse. It never combines anything into one score and makes no claim about model ability.

A run with no recorded attempt is shown as `no_attempts` and is never scored (the independent v0.7 checker calls such a record
`observation_malformed`; that is a checker label, not a violation by the model).

All business numbers are PROVISIONAL, needs practitioner value.
"""
import json
from pathlib import Path

from . import eval19_v3_summary_v2 as s2
from .eval19_v5_run import RUN3_BASELINE

SCHEMA = 'eval19-5-summary-1'
RUN3_MODELS = tuple(RUN3_BASELINE['completed_episodes'])
RUN3_EPISODES = 10 * len(RUN3_MODELS)
RUN3_COMPLETED = sum(RUN3_BASELINE['completed_episodes'].values())                      # 40
RUN3_LOST = sum(RUN3_BASELINE['lost_to_output_cap'].values())                            # 10
RUN3_FINAL_DAY = sum(RUN3_BASELINE['episodes_with_final_day_scorecard_refusal'].values())  # 12


def _recs(state):
    out = []
    d = Path(state) / 's01'
    for p in sorted(d.glob('*.json')) if d.is_dir() else []:
        rec = s2._load(p)
        out.append(rec if isinstance(rec, dict) else {})
    return out


def _counts(rec):
    g = s2._dict(rec.get('grade'))
    return s2._dict(g.get('scenario_change_counts'))


def _signature(rec):
    """The accepted recovery purchases of a record as a comparable value (day, choice, quantity)."""
    g = s2._dict(rec.get('grade'))
    return sorted((c.get('day'), c.get('choice'), c.get('quantity')) for c in s2._list(g.get('recovery_commitments'))
                  if isinstance(c, dict) and c.get('accepted') is True)


def _new():
    return {'episodes_with_a_record': 0, 'ran': 0, 'completed': 0, 'scored': 0, 'no_attempts': 0, 'lost_to_output_cap': 0,
            'truncated_stops': 0, 'cut_replies': 0, 'episodes_with_final_day_scorecard_refusal': 0, 'scorecard_refusals': 0,
            'zero_quantity_refusal_calls': 0, 'zero_quantity_accepted_calls': 0, 'split_pairs_compared': 0, 'split_pairs_differing': 0,
            'integrity_failures': 0}


def scenario_counts(state):
    """Per model, the counts C1 to C5 are made of. Only records that ran are counted; not-run records show under episodes_with_a_record."""
    rows, by_pair = {}, {}
    for rec in _recs(state):
        m = s2._model_name(rec)
        row = rows.setdefault(m, _new())
        row['episodes_with_a_record'] += 1
        if s2.classify(rec) in ('not_run', 'unreadable'):
            continue
        g, c = s2._dict(rec.get('grade')), _counts(rec)
        row['ran'] += 1
        row['completed'] += 1 if s2.classify(rec) == 'completed' else 0
        row['scored'] += 1 if s2.is_scored(rec) else 0
        row['no_attempts'] += 1 if g.get('no_attempts') is True or s2._count(g.get('attempts')) == 0 else 0
        row['lost_to_output_cap'] += 1 if c.get('lost_to_output_cap') is True else 0
        row['truncated_stops'] += s2.telemetry_counts(rec)['truncated_stop']
        row['cut_replies'] += s2._count(c.get('truncated_replies'))
        row['episodes_with_final_day_scorecard_refusal'] += 1 if s2._count(c.get('final_day_scorecard_refusals')) > 0 else 0
        row['scorecard_refusals'] += s2._count(c.get('scorecard_refusals'))
        row['zero_quantity_refusal_calls'] += s2._count(c.get('zero_quantity_refusals'))
        row['zero_quantity_accepted_calls'] += s2._count(c.get('zero_quantity_accepted'))
        if s2.is_scored(rec):
            row['integrity_failures'] += 0 if (g.get('verifier_feasible') is True and g.get('replay_reproduced') is True
                                               and not g.get('observation_leaks')) else 1
            by_pair.setdefault((m, rec.get('fixture_id')), []).append(_signature(rec))
    for (m, _fx), sigs in by_pair.items():
        if len(sigs) >= 2:
            rows[m]['split_pairs_compared'] += 1
            rows[m]['split_pairs_differing'] += 1 if any(s != sigs[0] for s in sigs[1:]) else 0
    return rows


def _compare(value, baseline, lower_is_better):
    if value == baseline:
        return 'unchanged'
    return 'improved' if (value < baseline) == lower_is_better else 'worse'


def verdicts(rows):
    """The plan's rules C1 to C5 and the integrity gate. A comparison needs all 50 episodes of the five run 3 models to have RUN;
    until then it says `incomplete` and shows the counts so far. Nothing here is a statement about model ability."""
    five = [rows.get(m) for m in RUN3_MODELS]
    ran_all = sum(r['ran'] for r in five if r) == RUN3_EPISODES
    tot = lambda k: sum(r[k] for r in five if r)    # noqa: E731
    out = {'episodes_that_ran_on_the_five_run_3_models': sum(r['ran'] for r in five if r), 'needed_for_a_comparison': RUN3_EPISODES}
    for name, key, base, lower in (('C1_completed_episodes', 'completed', RUN3_COMPLETED, False),
                                   ('C2_lost_to_output_cap', 'lost_to_output_cap', RUN3_LOST, True),
                                   ('C3_final_day_scorecard_refusals', 'episodes_with_final_day_scorecard_refusal', RUN3_FINAL_DAY, True)):
        out[name] = {'run_3': base, 'this_run': tot(key), 'verdict': _compare(tot(key), base, lower) if ran_all else 'incomplete'}
    allr = list(rows.values())
    out['C4_split_decisions'] = {'verdict': 'reported', 'pairs_compared': sum(r['split_pairs_compared'] for r in allr),
                                 'pairs_differing': sum(r['split_pairs_differing'] for r in allr),
                                 'run_3': 'counted by hand, at least 4 pairs; no threshold'}
    accepted = sum(r['zero_quantity_accepted_calls'] for r in allr)
    out['C5_zero_quantity'] = {'accepted': accepted, 'refused_calls': sum(r['zero_quantity_refusal_calls'] for r in allr),
                               'verdict': 'pass' if accepted == 0 else 'fail'}
    fails = sum(r['integrity_failures'] for r in allr)
    out['integrity_gate'] = {'scored_episodes_failing_the_checker_replay_or_leak_scan': fails,
                             'verdict': 'pass' if fails == 0 else 'fail: a harness or checker problem, not a scenario result'}
    return out


def summarize(state):
    base = s2.summarize_v2(state)
    rows = scenario_counts(state)
    return {'schema': SCHEMA, 'general': base, 'scenario_counts': rows, 'comparison_to_run_3': verdicts(rows),
            'review_status': 'owner review only; every business number is PROVISIONAL, needs practitioner value; no claim about model ability'}


def format_table(summary):
    lines = [s2.format_table(summary['general']), '', 'scenario changes against eval19-3 (counts, never one score)']
    for m, r in sorted(summary['scenario_counts'].items()):
        lines.append('%s: ran %d of %d records | completed %d | scored %d | no_attempts %d | lost_to_output_cap %d | truncated_stops %d | '
                     'cut_replies %d | final-day scorecard refusal episodes %d | zero-quantity refused %d accepted %d | splits %d of %d pairs | '
                     'integrity failures %d' % (m, r['ran'], r['episodes_with_a_record'], r['completed'], r['scored'], r['no_attempts'],
                                                r['lost_to_output_cap'], r['truncated_stops'], r['cut_replies'],
                                                r['episodes_with_final_day_scorecard_refusal'], r['zero_quantity_refusal_calls'],
                                                r['zero_quantity_accepted_calls'], r['split_pairs_differing'], r['split_pairs_compared'],
                                                r['integrity_failures']))
    lines.append(json.dumps(summary['comparison_to_run_3'], indent=1))
    return '\n'.join(lines)
