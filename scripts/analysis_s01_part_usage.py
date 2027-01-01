"""Count how often each full-harness part ran in run 31475b9c972a, from the copied Harbor records (no model call, standard library only).

Input: a folder with INDEX.tsv and one subfolder per episode (driver.txt, hook_events.jsonl, episode.json, sarvam_requests.jsonl), as
copied by the Harbor thread, and optionally the same layout for Nemotron (counts only are kept from it: NVIDIA rule).
Usage: python3 scripts/analysis_s01_part_usage.py <all-episodes folder> [nemotron folder] > docs/reviews/s01-benchmark-2-part-usage.json
What is NOT visible in these records: Pi's own session logs (which tool calls the model made, skills it read, calculator and what-if calls)
were not saved, so use of skills, calculators and the what-if projection cannot be counted."""
import collections
import csv
import glob
import json
import sys
from pathlib import Path


def horizon(fixture):
    return 5 if fixture.endswith('5d') else 10


def driver(folder):
    lines = Path(folder, 'driver.txt').read_text().strip().splitlines()
    return json.loads(lines[0]) if lines else {}


def main(root, nemotron=None):
    out = {'models': {}, 'note': 'PROVISIONAL counts from saved records; part use that Pi logged itself (skills, calculators, what-if) is not visible'}
    idx = list(csv.DictReader(open(Path(root) / 'INDEX.tsv'), delimiter='\t'))
    eps = [(r['model'], r['fixture'], Path(root) / r['folder'], r['profile']) for r in idx if r['kind'] == 'episode']
    if nemotron:
        for d in sorted(glob.glob(str(Path(nemotron) / 'ep*'))):
            p = glob.glob(d + '/**/episode.json', recursive=True)
            q = glob.glob(d + '/**/driver.txt', recursive=True)
            if p and q and 'probe' not in d:
                d0 = json.loads(Path(q[0]).read_text().strip().splitlines()[0])
                eps.append(('nvidia/nemotron-3-ultra-550b-a55b:free', json.load(open(p[0]))['fixture_id'], Path(q[0]).parent, 'full_v3' if str(d0.get('profile')).startswith('full') else 'pi_bare'))
    for model, fixture, folder, profile in eps:
        if profile != 'full_v3':
            continue
        m = driver(folder).get('manager') or {}
        a = out['models'].setdefault(model, collections.Counter())
        a['full_episodes'] += 1
        a['manager_decisions_asked'] += m.get('decisions_asked', 0)
        a['manager_episodes_that_asked_any'] += 1 if m.get('decisions_asked', 0) else 0
        a['manager_off_decision_calls'] += m.get('off_decision_calls', 0)
        a['manager_no_call_decisions'] += m.get('no_call_decisions', 0)
        for p in m.get('plans', []):
            key = 'plan_at_day_1' if p['day'] == 1 else ('plan_at_end_of_game' if p['day'] >= horizon(fixture) else 'plan_midgame')
            a[key + ('' if p['kept'] else '_not_kept')] += 1
        a['episodes_stopped_by_manager'] += 1 if (driver(folder).get('stop') or '').startswith('manager') else 0
    out['models'] = {k: dict(v) for k, v in out['models'].items()}
    # the advisor model's own requests would be separate ledger lines for model glm5.3 (not glm5.3-flash): count them
    adv = 0
    for r in idx:
        f = Path(root) / r['folder'] / 'sarvam_requests.jsonl'
        if f.exists():
            adv += sum(1 for line in f.read_text().splitlines() if line.strip() and json.loads(line).get('model') == 'glm5.3')
    out['advisor_requests_in_the_episode_ledgers_outside_nemotron'] = adv
    print(json.dumps(out, indent=1, sort_keys=True))


if __name__ == '__main__':
    main(*sys.argv[1:3])
