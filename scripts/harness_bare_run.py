"""Run the Pi bare check plan (issue #119) with the committed driver `supplychainworld.harness_bare_run`.

    PYTHONPATH=src python scripts/harness_bare_run.py                     # a new run (needs every launch check, the owner's go and the claim)
    PYTHONPATH=src python scripts/harness_bare_run.py --resume RUN_ID     # after a crash
    PYTHONPATH=src python scripts/harness_bare_run.py --resume RUN_ID --ack-checkpoint   # the owner's decision after the checkpoint pause

The live transports come from `build_live_transports()`, which refuses unless every launch check holds and checks the go and the plan
again before every request. This script never writes the go file or the price confirmation, prints no key, and runs one step at a time.
The tests drive the same driver with stand-in transports (`--standin-urls`, loopback only; the launch checks still run)."""
import argparse
import json
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import harness_bare_episode as ep  # noqa: E402
from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_bare_gate as gate  # noqa: E402
from supplychainworld import harness_bare_run as run  # noqa: E402
from supplychainworld import harness_live_transport as lt  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
KEY_VARS = {'sarvam': 'SARVAM_API_KEY', 'openrouter': 'OPENROUTER_API_KEY', 'nvidia': 'NVIDIA_API_KEY'}


def keys_from_env(env=None):
    """provider -> key, read from the environment and handed only to the model shim. OpenRouter behind the owner's proxy needs no value."""
    env = os.environ if env is None else env
    out = {}
    for provider, name in KEY_VARS.items():
        v = env.get(name)
        if v:
            out[provider] = v
        elif provider == 'openrouter' and env.get(gate.PROXY_FLAG) == '1':
            out[provider] = 'proxy-injected'
    return out


def choose_keys(standin, env=None):
    """Stand-in transports never see a real key."""
    return {p: 'standin' for p in lt.PROVIDERS} if standin else keys_from_env(env)


def build_episode_fn(transports, keys, scratch, diag_dir=None):
    """The episode function the driver calls. Every episode gets a folder with a neutral name (`ep0001`, ...): Pi tells the model its working
    folder in every request, so a name with the fixture, the model or a path of ours would reach the model."""
    counter = iter(range(1, 10 ** 6))

    def episode_fn(step, budget, translation):
        d = Path(scratch) / ('ep%04d' % next(counter))
        d.mkdir(parents=True, exist_ok=True)
        result = ep.run_episode(step['fixture_id'], step['model'], step['provider'], transports=transports, keys=keys, workdir=d,
                                ledger_dir=d / 'ledger', budget=budget if step['provider'] == 'sarvam' else None, translation=translation)
        keep_session_log(result, step, diag_dir, d.name)
        return result
    return episode_fn


def keep_session_log(result, step, diag_dir, name):
    """Copy Pi's own session log for this episode to a private folder (git-ignored, never committed: it holds prompts and replies), so a failure
    can be read later. Never for the NVIDIA route: its trial terms bar distributing the models' output, so those logs are not kept at all. Best
    effort: a copy that fails changes nothing about the run."""
    if not diag_dir or step['provider'] == 'nvidia' or str(step.get('model', '')).startswith('nvidia/'):
        return                       # the NVIDIA route, whichever way it is named (a model id of nvidia/... is never kept either)
    src = Path(result.get('sessions_dir') or '')
    try:
        if src.is_dir():
            slug = ''.join(c if c.isalnum() else '_' for c in str(step.get('model', 'model')))[:40]
            dest = Path(diag_dir) / ('%s-%s-%s-%s-r%s-%d' % (name, slug, step['kind'], step['fixture_id'], step['repeat'], os.getpid()))
            shutil.copytree(src, dest)       # a new folder every time, never merged into another episode's
    except Exception:  # noqa: BLE001 - best effort: nothing here may change what the run does
        pass


def main(argv=None, *, transports=None, env=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--resume')
    ap.add_argument('--ack-checkpoint', action='store_true')
    ap.add_argument('--takeover', action='store_true', help='resume a claim that is still marked active: the owner states the old container is gone')
    ap.add_argument('--standin-urls', help='JSON {provider: http://127.0.0.1:port/...}; loopback only (tests)')
    a = ap.parse_args(argv)
    plan = json.loads(gate.plan_path(env).read_text())                 # plan.json, or the plan named by SCW_BARE_PLAN (only the listed ones)
    reference = json.loads((CHECK / 'eval19_5_reference.json').read_text())['rows']
    gate_fn = (lambda: gate.check(env)) if env is not None else None
    if transports is None:
        transports = lt.build_standin_transports(json.loads(a.standin_urls)) if a.standin_urls else lt.build_live_transports()
    keys = choose_keys(bool(a.standin_urls), env)
    episode_fn = build_episode_fn(transports, keys, Path(tempfile.mkdtemp(prefix='w', dir='/tmp')), diag_dir=CHECK / 'diagnostics')   # Pi announces this path to the model: a fixed neutral root, never TMPDIR or a project name

    driver = run.Run(plan, repo=ROOT, remote=run.Remote(ROOT), episode_fn=episode_fn, reference_rows=reference, ledger_path=sat.COMMITTED_LEDGER_PATH,
                     row_fn=ep.row_for_decide, probe_facts_fn=ep.probe_facts, resume_run_id=a.resume, ack_checkpoint=a.ack_checkpoint, ack_takeover=a.takeover,
                     gate_fn=gate_fn)
    def term(*_):
        raise KeyboardInterrupt()
    old = signal.signal(signal.SIGTERM, term)                    # a kill still pushes what was spent
    try:
        result = driver.run()
    except run.RunStopped as exc:
        print('STOPPED: %s' % exc)
        return 2
    finally:
        signal.signal(signal.SIGTERM, old)
    print('FINISHED: %s' % result['verdict'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
