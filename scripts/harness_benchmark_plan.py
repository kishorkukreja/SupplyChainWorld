"""Build the final S01 benchmark plan (issue #150): the queue, the cost estimate and the hashes of every file the two profiles use.

    PYTHONPATH=src python scripts/harness_benchmark_plan.py --write evidence/harness-bare-check/plan_s01_benchmark_2.json

The plan is a pre-registration: commit it on its own, LAST (after the scenario, the profiles and the container are settled), before any model call.
Merging it does not start a run: a run needs the owner's go for this exact plan hash. It makes no model call and reads no key.

The smallest OTIF difference worth acting on is the owner's choice (card of 2026-12-31 15:23: "20 more per 100 runs"), recorded here as DELTA_OTIF."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_benchmark_episode as bee  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_benchmark as hb  # noqa: E402
from supplychainworld import harness_model_shim as hm  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import sarvam_prices_advisor as sap  # noqa: E402
from supplychainworld import world_mcp_v9 as w9  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
DELTA_OTIF = 0.20       # the owner's choice: 20 more orders met per 100 runs (2026-12-31 15:23 UTC, decision card). PROVISIONAL until a practitioner confirms.
WORLD_NAME, PROBE = 'S01 v0.9 supplier delay', 's09-sudden-5d'


def bench_files():
    """Every file the two profiles and the driver use. Globs, so a part added later (the advisor, the what-if tools) is bound the moment it exists."""
    out = set()
    for pat in ('src/supplychainworld/harness_*.py', 'src/supplychainworld/world_mcp_*v9*.py', 'src/supplychainworld/world_mcp_hooked*.py',
                'src/supplychainworld/world_mcp_checked.py', 'src/supplychainworld/sarvam_prices_advisor.py', 'src/supplychainworld/advisor_shim_client.py', 'src/supplychainworld/world_mcp_shaped.py', 'src/supplychainworld/dynamic_v9.py',
                'src/supplychainworld/dynamic_verifier_v9.py', 'src/supplychainworld/agent_runner_v9.py', 'src/supplychainworld/episode_grade.py', 'src/supplychainworld/eval19_v5.py', 'src/supplychainworld/dynamic_v7.py', 'src/supplychainworld/dynamic_v8.py',
                'src/supplychainworld/dynamic_verifier_v7.py', 'src/supplychainworld/agent_runner_v7.py', 'src/supplychainworld/agent_runner_v8.py',
                'src/supplychainworld/world_mcp_v7.py', 'src/supplychainworld/world_mcp_v8.py', 'src/supplychainworld/dynamic_demo_v7.py',
                'scripts/harness_benchmark_*.py', 'fixtures/dynamic/v0.9/*.json', 'harness/pi/bare/*', 'harness/pi/manager/*.json', 'harness/pi/manager/skills/*.md'):
        out.update(str(p.relative_to(ROOT)) for p in ROOT.glob(pat) if p.is_file())
    return sorted(out - set(gate.BOUND_FILES))


def sha(rel):
    return hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()


def world():
    fx = w9.load_fixtures_v9()
    return {'name': WORLD_NAME, 'fixtures': [f['fixture_id'] for f in fx], 'probe_fixture': PROBE, 'horizon_days': {f['fixture_id']: f['horizon_days'] for f in fx}}


def build(ledger_total=None, models=hb.MODELS):
    return hb.build_plan(world=world(), delta_otif=DELTA_OTIF, ledger_total_at_plan_inr=sat.committed_total_spent() if ledger_total is None else ledger_total,
                         rule_files_sha256={f: sha(f) for f in gate.BOUND_FILES}, price_table_sha256=sat.price_table_hash(),
                         bench_files_sha256={f: sha(f) for f in bench_files()}, configs={p: bee.profile_config_hash(p, 'v0.9') for p in hb.PROFILE_ORDER},
                         assumed_prices={'status': 'ASSUMED, not a published price', 'rule': 'owner decision card 2026-12-31 18:42 UTC: Start, budget for double prices; used only until Sarvam publishes 2027 prices',
                                         'factor': hb.ASSUMED_PRICE_FACTOR, 'prices': {k: list(v) for k, v in assumed_prices().items()},
                                         'sha256': hm.assumed_prices_hash(assumed_prices())},
                         advisor={'model': 'glm5.3', 'provider': 'sarvam', 'for': 'every model, in the full profile only', 'calls_per_episode_max': hb.ADVISOR_CALLS_PER_EPISODE,
                                  'price_table_sha256': sap.price_table_hash(), 'price_table_file': 'src/supplychainworld/sarvam_prices_advisor.py'},
                         extra_inputs={'eval19_5_reference_sha256': sha('evidence/harness-bare-check/eval19_5_reference.json'),
                                       'dry_run_sha256': sha('evidence/harness-bare-check/dry_run.json'),
                                       'delta_otif_source': 'owner decision card, 2026-12-31 15:23 UTC: 20 more per 100 runs'}, models=models)


def bench_bound_ok(plan):
    """True when every benchmark file still hashes to what the plan recorded and no file of the glob is missing or new."""
    try:
        files = plan['bound']['benchmark_files_sha256']
        return set(files) == set(bench_files()) and all(sha(f) == h for f, h in files.items())
    except (KeyError, TypeError, OSError):
        return False


VERSION = 2          # version 1 (plan_s01_benchmark_2.json) was the plan of the stopped run acad5deffe59 and stays beside it, untouched
PLAN_FILE = 'plan_s01_benchmark_%d.json' % VERSION
DOC = ROOT / 'docs' / ('harness-s01-benchmark-%d-plan.md' % VERSION)


def plan_document(plan):
    """The plan in plain words, with the hash line the launch check compares with the plan file. Not bound by the plan (it cannot hold its own hash)."""
    e, est = plan['extension'], plan['estimate']
    models = '\n'.join('- %s (%s)' % (m['label'] if 'label' in m else m['id'], m['provider']) for m in plan['models'])
    return """# S01 final benchmark: plain Pi against the full harness (prepared, not run)

Status: PLAN. No model has been called. Merging this plan does not start the run: that needs the owner's go file for this plan's hash and the launch checks. All business numbers are PROVISIONAL, needs practitioner value.

plan_sha256: `%s` (the hash of `evidence/harness-bare-check/%s`; the launch check compares them)

## Question

Across all models together, does the full harness meet more orders on time and in full (OTIF) than plain Pi, on the finished supplier-delay scenario (%s)? No claim about model ability or training value.

## What runs

%s

Each model runs every one of the %d cases %d times with plain Pi and with the full harness, paired cell by cell, one episode at a time. Each model first runs one short check (plain Pi, one case) that its tool calling works; a model that fails it is set aside and reported as not tested, and contributes nothing to the pooled result. An episode that ran but was not scored (it timed out, did not finish, or the harness lost it) counts as zero orders met for its profile; an episode lost to the provider's outage or rate limit drops its cell; both are counted and shown, and the same estimate on scored episodes only is shown beside it. The order of the two profiles in a cell alternates by repeat. Every episode has the same %d s limit, for every model and both profiles. %d steps in all.

## How the answer is read

The main result is pooled over the models: the mean of each model's mean paired difference in OTIF orders met, with a 95 percent bootstrap interval (fixed seed). Per-model differences are shown, not declared: with %d repeats they only show large effects. The smallest difference worth acting on is %.2f orders per episode (20 more per 100 runs; the owner's choice, 2026-12-31). If fewer than %d models have %d paired cells, or over %d percent of cells in a profile are unscored, the result is inconclusive.

## Extension

After repeat %d the run decides once whether the spread of the paired differences (never their direction) says %d repeats cannot see that difference. If so, it pauses and waits for the owner's own yes, given by resuming the run (never on the first launch); the owner can also decline and finish on 3 repeats. The extension adds repeats 4 and 5 for every model and both profiles.

## Money

Expected Sarvam spend about INR %.0f (range %.0f to %.0f), including the advisor for every model; the extension, only if the owner says yes, adds about INR %.0f (range %.0f to %.0f). PROVISIONAL. Prices: sarvam-105b and deepseekv4.1-flash-1214 have introductory prices that end with 2026 and no 2027 price is published; as the owner decided on 2026-12-31 (start, budget for double prices) both are counted at EXACTLY DOUBLE their pinned price, in this estimate and in the run's ledger, from the ASSUMED table in this plan (not a published price; a published price replaces it and the plan is rebuilt). No limit of the run's own: the run is bounded by the INR 10000 total across all runs in the committed ledger, and it pauses if the first Sarvam model costs over %.1f times its estimate. OpenRouter models are free only. NVIDIA is a trial route: internal use only, no sealed data sent, results from it are not distributed.

## What it cannot show

Software and stand-in rehearsals say nothing about model ability. A rehearsal cannot show a real provider, real prices, TLS, a real GitHub remote or a container that disappears without a signal.
""" % (plan['plan_sha256'], PLAN_FILE, plan['world']['name'], models, len(plan['world']['fixtures']), plan['repeats'], plan['episode_timeout_s'], plan['queue_length'],
       plan['repeats'], e['delta_otif'], hb.MIN_MODELS_FOR_VERDICT, hb.MIN_PAIRS_PER_MODEL, int(hb.MAX_DROPPED_FRACTION * 100), plan['repeats'], e['to_repeats'],
       est['expected_sarvam_inr'], est['range_sarvam_inr'][0], est['range_sarvam_inr'][1], est['extension_extra_inr']['central'],
       est['extension_extra_inr']['range'][0], est['extension_extra_inr']['range'][1], bc.CHECKPOINT_FACTOR)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--write')
    a = ap.parse_args()
    plan = build()
    text = json.dumps(plan, indent=1, sort_keys=True) + '\n'
    if a.write:
        Path(a.write).write_text(text)
        DOC.write_text(plan_document(plan))
    print('plan_sha256', plan['plan_sha256'], 'queue', plan['queue_length'], 'expected Sarvam INR', plan['estimate']['expected_sarvam_inr'], 'range', plan['estimate']['range_sarvam_inr'])
    for m, e in plan['estimate']['per_model'].items():
        print(' ', m, e)


INTRO_PRICES_END_UTC = '2026-12-31T18:30:00+00:00'      # midnight in India on 2027-01-01 (Sarvam is an Indian company; its page says "through the end of 2026" without a zone)
INTRO_MODELS = hb.INTRO_MODELS
INTRO_OK_STATUS = ('same_prices_shown_after_the_end_date', 'repinned_to_published_2027_prices', 'no_2027_price_published_double_assumed')


def assumed_prices():
    """The ASSUMED 2027 prices (never presented as published): the introductory models at double their pinned price. If Sarvam publishes real 2027 prices,
    replace this table with them, rebuild the plan and state status repinned_to_published_2027_prices."""
    from supplychainworld import sarvam_adapter_v2 as sa
    return {m: tuple(round(x * hb.ASSUMED_PRICE_FACTOR, 4) for x in sa.PRICES_INR_PER_M[m]) for m in INTRO_MODELS}


def intro_prices_check(now, confirmation, plan=None):
    """From the cutoff the pinned table may count an introductory model's price below what Sarvam now bills, and so under-count the ledger.
    Before it nothing is needed. From it on, the record of a READ of the public price page, made on or after the cutoff, must exist: who read it
    (`introductory_prices_read_by`, an agent or a person, never presented as the owner's confirmation), when (`introductory_prices_read_utc`), and
    what the page showed (`introductory_prices_status`: the same prices after the end date, or the table repinned to published 2027 prices).
    A page that still shows the old end date with no 2027 price means the price is UNKNOWN, and that never passes. Returns (ok, detail)."""
    from datetime import datetime
    end = datetime.fromisoformat(INTRO_PRICES_END_UTC)
    if now < end:
        return True, 'before 2026-12-31 18:30 UTC (midnight in India): the introductory prices still apply'
    c = confirmation if isinstance(confirmation, dict) else {}
    read = c.get('introductory_prices_read_utc')
    try:
        when = datetime.fromisoformat(read.replace('Z', '+00:00')) if isinstance(read, str) else None
    except ValueError:
        when = None
    if when is None or when.tzinfo is None or when < end or when > now:
        return False, 'after the cutoff the public price page must be read again and recorded (introductory_prices_read_utc on or after 2026-12-31 18:30 UTC)'
    who = c.get('introductory_prices_read_by')
    if not isinstance(who, str) or not who.strip():
        return False, 'the record of the price read must say who read it (introductory_prices_read_by)'
    status = c.get('introductory_prices_status')
    if status == 'no_2027_price_published_double_assumed':          # the owner's rule: only with the doubled table in the plan, hashed
        ap = (plan or {}).get('assumed_prices')
        from supplychainworld import harness_model_shim as hm
        want = {k: list(v) for k, v in assumed_prices().items()}
        if not isinstance(ap, dict) or ap.get('prices') != want or ap.get('sha256') != hm.assumed_prices_hash(assumed_prices()):
            return False, 'the page showed no 2027 price and the plan does not carry the owner\'s doubled assumed prices'
    elif status not in INTRO_OK_STATUS:
        return False, 'the page showed no 2027 price (or the record says so): the 2027 price is unknown, so the run does not start or continue; tell the coordinator'
    return True, 'the public price page was read on %s by %s: %s' % (read, who.strip()[:60], c['introductory_prices_status'])


def plan_assumed_for_tests():
    """The plan's `assumed_prices` block, as the plan carries it (for tests that need the shim to count at the assumed prices)."""
    return {'prices': {k: list(v) for k, v in assumed_prices().items()}, 'sha256': hm.assumed_prices_hash(assumed_prices())}


if __name__ == '__main__':
    main()
