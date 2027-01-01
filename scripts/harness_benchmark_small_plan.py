"""Build the small-test plan (issue #174): plain Pi against the plan-first full harness on two models, four cases, two repeats.

    PYTHONPATH=src python scripts/harness_benchmark_small_plan.py --write evidence/harness-bare-check/plan_s01_small_1.json

It is the final benchmark's plan builder with smaller inputs, so the queue, the caps, the stops, the price rules and the hashes are the same code:
- models: Nemotron 3 Ultra (OpenRouter free route) and GLM 5.3 flash (Sarvam); the advisor (glm5.3 on Sarvam) is asked by both in the full arm;
- arms: the benchmark's arm label `pi_bare` is `pi_bare_v9`, and its label `full_v3` is `full_v4_v9` here (the plan's `arm_profiles` says so, and the
  config hash of each is in the plan);
- cases: the v0.9 fixtures except `s09-alt-cheaper-10d`, where on-time-in-full cannot be reached (an exhaustive search over 1,125 action sequences meets at
  most 8 of the 12 units of order O1 by day 3), so it cannot tell two harnesses apart on the primary measure;
- repeats: 2, one plain-Pi probe per model first, and NO extension (the plan carries an empty one): this test does not grow.
The full arm's cost is counted at 2.3 times plain Pi (measured in run 31475b9c972a for glm5.3-flash: INR 5.71 against 2.47), not the benchmark's 1.5.

The plan is a pre-registration: commit it on its own, before any model call. Merging it does not start a run: a run needs the owner's go for this exact
plan hash. It makes no model call and reads no key. All business numbers are PROVISIONAL, needs practitioner value."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_benchmark_episode as bee  # noqa: E402
import harness_benchmark_plan as bp  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402

WORLD_KEY = 'v0.9s'
LEFT_OUT = 's09-alt-cheaper-10d'
REPEATS = 2
MODEL_IDS = ('nvidia/nemotron-3-ultra-550b-a55b:free', 'glm5.3-flash')
FULL_FACTOR = 2.3       # measured: glm5.3-flash full 5.71 against plain 2.47 INR an episode in run 31475b9c972a (the benchmark plan assumed 1.5)
PLAN_FILE, DOC_FILE = 'plan_s01_small_1.json', 'harness-s01-small-test-1-plan.md'
DOC = ROOT / 'docs' / DOC_FILE
MAX_INR = 250.0         # the owner's stated ceiling for this test (relayed yes of 2027-01-01 17:56 UTC). NOT enforced by code: only the INR 10000 total and the pause after the first Sarvam model are
GO_FURTHER = ('The conditions that would justify a bigger run, fixed before any result: (1) in at least 90 percent of full-arm episodes the plan is written on day 1; '
              '(2) the manager asks at least one decision in every full-arm episode and at least one advisor call is made across the full-arm episodes; (3) no reply of either arm is '
              'cut at the reply ceiling; (4) the full arm is not worse than plain Pi by more than 0.25 orders met in the mean over the paired cells of each model. '
              'Two models are fewer than the benchmark\'s four, so the pooled verdict is "inconclusive" by construction: this test shows mechanics and large losses only.')


def small_world():
    w = bp.world()
    fixtures = [f for f in w['fixtures'] if f != LEFT_OUT]
    return {'name': w['name'] + ' (small test: %s left out)' % LEFT_OUT, 'fixtures': fixtures, 'probe_fixture': w['probe_fixture'],
            'horizon_days': {f: w['horizon_days'][f] for f in fixtures}}


def models():
    by = {m['id']: m for m in hb.MODELS}
    return tuple(by[i] for i in MODEL_IDS)


def build(ledger_total=None):
    old = hb.FULL_COST_FACTOR
    hb.FULL_COST_FACTOR = FULL_FACTOR
    try:
        world = small_world()
        ms = models()
        total = sat.committed_total_spent() if ledger_total is None else ledger_total
        plan = hb.build_plan(world=world, delta_otif=bp.DELTA_OTIF, ledger_total_at_plan_inr=total,
                             rule_files_sha256={f: bp.sha(f) for f in gate.BOUND_FILES}, price_table_sha256=sat.price_table_hash(),
                             bench_files_sha256={f: bp.sha(f) for f in bp.bench_files()},
                             configs={p: bee.profile_config_hash(p, WORLD_KEY) for p in hb.PROFILE_ORDER},
                             assumed_prices=bp.build(ledger_total=total)['assumed_prices'], advisor={'model': 'glm5.3', 'provider': 'sarvam', 'for': 'both models, in the full arm only', 'calls_per_episode_max': hb.ADVISOR_CALLS_PER_EPISODE,
                                                           'price_table_sha256': bp.sap.price_table_hash(), 'price_table_file': 'src/supplychainworld/sarvam_prices_advisor.py'},
                             extra_inputs={'eval19_5_reference_sha256': bp.sha('evidence/harness-bare-check/eval19_5_reference.json'),
                                           'dry_run_sha256': bp.sha('evidence/harness-bare-check/dry_run.json'),
                                           'owner_yes': 'decision of 2027-01-01 17:56 UTC (relayed): merge PR 173, then this small test, about INR 120 to 170, at most about INR 250'},
                             models=ms, repeats=REPEATS)
    finally:
        hb.FULL_COST_FACTOR = old
    plan['world_key'] = WORLD_KEY
    plan['arm_profiles'] = {p: bee.profile_name(p, WORLD_KEY) for p in hb.PROFILE_ORDER}
    plan['small_test'] = {'issue': 174, 'left_out_case': LEFT_OUT, 'why_left_out': 'on-time-in-full cannot be reached there (best 8 of 12 units of order O1 by day 3 over 1,125 action sequences)',
                          'full_cost_factor': FULL_FACTOR, 'stated_ceiling_inr': MAX_INR, 'ceiling_enforced_by': 'nothing of its own: the run has no money limit per run or episode (owner, 2026-12-31); only the INR 10000 total and the pause after the first Sarvam model (1.5 x its estimate) bound it', 'go_further': GO_FURTHER}
    plan['purpose'] = ('Small test, not a benchmark: does the plan-first full harness (full_v4_v9, arm label full_v3) act during the game, and is it not much worse than plain Pi (pi_bare_v9)? '
                       'Two models, %d cases, %d repeats. No claim about model ability or training value.' % (len(world['fixtures']), REPEATS))
    # no extension: this test never grows. An empty queue makes the driver's extension step end the run.
    plan['extension'] = {'to_repeats': REPEATS, 'queue': [], 'delta_otif': bp.DELTA_OTIF, 'rule': 'none: the small test has no extension', 'once': 'not applicable'}
    plan['estimate']['extension_extra_inr'] = {'central': 0.0, 'range': [0.0, 0.0], 'note': 'no extension in the small test'}
    plan['spend']['small_test_stated_ceiling_inr'] = MAX_INR
    plan['plan_sha256'] = bc.plan_hash(plan)
    return plan


def plan_document(plan):
    e = plan['estimate']
    models_txt = '\n'.join('- %s (%s)' % (m.get('label', m['id']), m['provider']) for m in plan['models'])
    cases = '\n'.join('- %s (%d days)' % (f, plan['world']['horizon_days'][f]) for f in plan['world']['fixtures'])
    t = plan['small_test']
    return """# S01 small test: plain Pi against the plan-first full harness (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not start the run: that needs the owner's go file for this plan's hash and the launch checks. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `%s` (the hash of `evidence/harness-bare-check/%s`; the launch check compares them)

## Question

Does the plan-first full harness (`%s`, arm label `full_v3` in the records) act during the game, and is it not much worse than plain Pi (`%s`)? This is a small test (issue #%d), not the benchmark: two models are fewer than the benchmark's %d, so its pooled verdict is "inconclusive" by construction. It shows mechanics and large losses only. No claim about model ability or training value.

## What runs

Models:
%s

Cases (%s is left out: %s):
%s

Each model first runs one short check (plain Pi, %s), then every case %d times with plain Pi and with the full harness, paired cell by cell, one episode at a time, route Harbor only. %d episodes and %d checks in all. One limit of %d seconds an episode for both arms. The advisor (glm5.3 on Sarvam, at most %d calls an episode) is available to both models in the full arm.

## Extension

None. This test never grows.

## Money

Expected Sarvam spend about INR %.0f (range %.0f to %.0f), including the advisor for both models; the full arm is counted at %.1f times plain Pi (measured on glm5.3-flash, not the benchmark's 1.5). The owner's stated ceiling for this test is about INR %.0f; the run has no money limit of its own to enforce it (the owner removed run and episode limits). It pauses after the first Sarvam model if that model cost over %.1f times its estimate, and the INR 10000 total across all runs stays the only hard stop. OpenRouter is the free route at USD 0. PROVISIONAL.

## What would justify a bigger run

%s

## What it cannot show

Software and stand-in rehearsals say nothing about model ability. Whether real models keep to one decision at a time is what this test looks at; two models and %d repeats are too few to rank the two arms.
""" % (plan['plan_sha256'], PLAN_FILE, plan['arm_profiles']['full_v3'], plan['arm_profiles']['pi_bare'], t['issue'], hb.MIN_MODELS_FOR_VERDICT, models_txt, t['left_out_case'], t['why_left_out'],
       cases, plan['world']['probe_fixture'], plan['repeats'], len([s for s in plan['queue'] if s['kind'] == 'episode']), len([s for s in plan['queue'] if s['kind'] == 'probe']),
       plan['episode_timeout_s'], hb.ADVISOR_CALLS_PER_EPISODE, e['expected_sarvam_inr'], e['range_sarvam_inr'][0], e['range_sarvam_inr'][1], t['full_cost_factor'],
       t['stated_ceiling_inr'], bc.CHECKPOINT_FACTOR, t['go_further'], plan['repeats'])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write')
    a = ap.parse_args()
    plan = build()
    if a.write:
        Path(a.write).write_text(json.dumps(plan, indent=1, sort_keys=True) + '\n')
        DOC.write_text(plan_document(plan))
    print('plan_sha256', plan['plan_sha256'], 'queue', plan['queue_length'], 'expected Sarvam INR', plan['estimate']['expected_sarvam_inr'], 'range', plan['estimate']['range_sarvam_inr'])
    for m, e in plan['estimate']['per_model'].items():
        print(' ', m, e)


if __name__ == '__main__':
    main()
