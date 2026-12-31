#!/usr/bin/env python3
"""Write the plain-language story page of one S01 v0.9 scripted run: python scripts/render_s01_story_v9.py --fixture s09-multitier-cancel-10d --policy staged_revisit --out /tmp/story.html"""
import argparse
import json
from pathlib import Path

from supplychainworld import dynamic_verifier_v9 as vf
from supplychainworld.agent_runner_v9 import ObservableRunnerV9, scripted_policy_v9
from supplychainworld.dynamic_v9 import OperationalWorldV9, ScenarioV9
from supplychainworld.run_story_v9 import build_story, render_story

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--policy', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    f = next(x for x in json.loads((ROOT / 'fixtures/dynamic/v0.9/scenarios.json').read_text())['fixtures'] if x['fixture_id'] == a.fixture)
    w = OperationalWorldV9(f['horizon_days'], scenario=ScenarioV9(**f['scenario']))
    t = ObservableRunnerV9(w).run(scripted_policy_v9(a.policy))
    report = vf.verify_run(f['scenario'], w.history(), t, horizon_days=f['horizon_days'], scorecard=w.scorecard())
    Path(a.out).write_text(render_story(build_story(t, report)))
    Path(a.out).with_suffix('.json').write_text(json.dumps(t, indent=1))


if __name__ == '__main__':
    main()
