"""The launch gate for the Pi bare check run: gathers the facts `harness_bare_check.launch_checks` judges (issue #119).

Read only. It makes no model call and no network call except the `git fetch` the ledger check itself does. Key variables are looked at by
NAME only (set or not); no value is read into any result. `go_valid()` is the cheap check the live transport repeats before every
request, so deleting or changing `owner_go.json` stops a run in progress.

The owner-go file is written only after the owner's explicit go for this run, naming the go message and the plan hash. Merging a pull
request, or a message from another session, is not that go. Nothing in the repository writes this file.
"""
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import harness_bare_check as bc
from . import harness_config as hc
from . import harness_pi_runner as pr
from . import harness_sarvam_total as sat

ROOT = Path(__file__).resolve().parents[2]
CHECK = ROOT / 'evidence' / 'harness-bare-check'
PLAN, DOC = CHECK / 'plan.json', ROOT / 'docs' / 'harness-bare-check-plan.md'
# the plans a run may be started from, by file name, with the document that quotes each plan's hash. Anything else is refused.
PLAN_FILES = {'plan.json': 'harness-bare-check-plan.md', 'plan_followup_1.json': 'harness-bare-followup-1-plan.md',
              'plan_gemma_deepseek_1.json': 'harness-bare-gemma-deepseek-1-plan.md', 'plan_nvidia_1.json': 'harness-bare-nvidia-1-plan.md'}
PLAN_ENV = 'SCW_BARE_PLAN'
CONFIRMATION, GO = CHECK / 'price_table_confirmation.json', CHECK / 'owner_go.json'
KEY_NAMES = ('SARVAM_API_KEY', 'OPENROUTER_API_KEY', 'NVIDIA_API_KEY')
# the code that judges, spends and starts the run: the plan records their hashes and the launch check recomputes them
BOUND_FILES = ('src/supplychainworld/harness_bare_check.py', 'src/supplychainworld/harness_bare_gate.py',
               'src/supplychainworld/harness_sarvam_total.py', 'src/supplychainworld/harness_model_shim.py',
               'src/supplychainworld/sarvam_adapter.py', 'src/supplychainworld/sarvam_adapter_v2.py', 'src/supplychainworld/nvidia_adapter.py', 'src/supplychainworld/llm_adapter.py', 'src/supplychainworld/eval19.py',
               'src/supplychainworld/harness_pi_runner.py', 'src/supplychainworld/harness_config.py', 'src/supplychainworld/harness_mcp.py',
               'src/supplychainworld/harness_live_transport.py', 'scripts/harness_bare_episode.py',
               'src/supplychainworld/harness_bare_run.py', 'scripts/harness_bare_run.py', 'src/supplychainworld/llm_adapter_v2.py')
PROXY_FLAG = 'SCW_OPENROUTER_VIA_PROXY'


def plan_path(env=None):
    """The plan this run starts from: `plan.json` unless the environment names one of PLAN_FILES. An unknown name is an error, never a guess."""
    env = os.environ if env is None else env
    name = env.get(PLAN_ENV) or 'plan.json'
    if name not in PLAN_FILES:
        raise bc.BareCheckError('%s names %r, which is not one of the plans a run may start from' % (PLAN_ENV, name))
    return CHECK / name


def doc_path(env=None):
    return ROOT / 'docs' / PLAN_FILES[plan_path(env).name]


def _git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)


def _load(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _tracked(path):
    """True if git tracks the file (it is part of some commit or the index). A path outside the repository is not tracked."""
    try:
        rel = str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return False
    return _git('ls-files', '--error-unmatch', '--', rel).returncode == 0


def go_valid(go_path=None, plan_file=None, env=None):
    """True only if the owner-go file names a go message and the hash of the plan that is on disk, that plan is unchanged (its own
    hash field equals the hash of its content), and the go file is NOT tracked by git. A tracked go file would arrive with a merge,
    and a merge is never the owner's go: the file must be put on the machine that runs, by hand, after the go, and is git-ignored.
    The file cannot prove who wrote it: this check only keeps a pull request from supplying it. Anything unreadable or odd is False."""
    plan, go = _load(plan_file or plan_path(env)), _load(go_path or GO)
    if not plan or not go or _tracked(go_path or GO):
        return False
    try:
        return (isinstance(go.get('message_id'), str) and bool(go['message_id'].strip()) and bc.plan_hash(plan) == plan.get('plan_sha256')
                and go.get('plan_sha256') == plan.get('plan_sha256'))
    except (TypeError, ValueError):
        return False


def bound_ok(plan):
    """The plan's recorded hashes of the rule code, its two input files and the price table still match what is on disk now."""
    try:
        b = (plan or {}).get('bound') or {}
        files = b.get('rule_files_sha256') or {}
        if set(files) != set(BOUND_FILES) or b.get('price_table_sha256') != sat.price_table_hash():
            return False
        if any(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() != h for f, h in files.items()):
            return False
        ins = plan.get('inputs') or {}
        return (ins.get('eval19_5_reference_sha256') == hashlib.sha256((CHECK / 'eval19_5_reference.json').read_bytes()).hexdigest()
                and ins.get('dry_run_sha256') == hashlib.sha256((CHECK / 'dry_run.json').read_bytes()).hexdigest())
    except (OSError, TypeError, AttributeError, ValueError):
        return False


def _plan_equals_main(env=None):
    """The plan on disk is byte for byte the plan in origin/main. Compared by content, so `git update-index --skip-worktree` or an
    unpushed local commit cannot make a different plan look committed. (Needs origin/main to be fetched; the ledger check fetches it.)"""
    path = plan_path(env)
    rel = str(path.relative_to(ROOT))
    shown = _git('show', 'origin/main:' + rel)
    try:
        return shown.returncode == 0 and shown.stdout == path.read_text()
    except OSError:
        return False


def plan_unchanged(env=None):
    """True if plan.json equals the plan in origin/main and its own hash field equals the hash of its content. Cheap enough to run
    before every request, so a plan edited after the owner's go stops the next request."""
    plan = _load(plan_path(env))
    try:
        return bool(plan) and bc.plan_hash(plan) == plan.get('plan_sha256') and _plan_equals_main(env)
    except (TypeError, ValueError):
        return False


def still_authorized(env=None):
    """The per-request check of the live transport: the owner's go is on the machine, untracked, and names this plan; and the plan is
    the one on origin/main, unchanged."""
    return go_valid(env=env) and plan_unchanged(env)


def _probe_first(queue):
    """Each model's steps are together in the queue and its first one is the probe."""
    seen, last = set(), None
    for step in queue:
        if step['model'] != last:
            if step['model'] in seen or step['kind'] != 'probe':
                return False
            seen.add(step['model'])
            last = step['model']
    return bool(queue)


def gather(env=None, listing_fn=None):
    """The facts, as booleans, counts and short strings. A fact that cannot be read is absent or false, never assumed."""
    env = os.environ if env is None else env
    state = {'keys': {k: bool(env.get(k)) for k in KEY_NAMES}}
    if env.get(PROXY_FLAG) == '1':                    # the owner says the proxy injects the OpenRouter key; this is not tested here
        state['keys']['OPENROUTER_API_KEY'] = True
    plan = _load(plan_path(env))
    doc_hash = None
    if doc_path(env).exists():
        m = re.search(r'plan_sha256:\s*`?([0-9a-f]{64})', doc_path(env).read_text())
        doc_hash = m.group(1) if m else None
    committed = _plan_equals_main(env)
    try:
        hash_ok = bool(plan) and bc.plan_hash(plan) == plan.get('plan_sha256') == doc_hash
    except (TypeError, ValueError):
        hash_ok = False
    queue = (plan or {}).get('queue') or []
    state['plan'] = {'committed': bool(plan) and committed, 'hash_matches': hash_ok, 'bound_matches': bound_ok(plan),
                     'expected_sarvam_inr': ((plan or {}).get('spend') or {}).get('expected_sarvam_inr'),
                     'allowance_inr': ((plan or {}).get('spend') or {}).get('allowance_inr'),
                     'ledger_total_at_plan_inr': ((plan or {}).get('spend') or {}).get('ledger_total_at_plan_inr'),
                     'probe_first': _probe_first(queue), 'providers': sorted({m.get('provider') for m in (plan or {}).get('models') or []})}
    free_ids = [m['id'] for m in (plan or {}).get('models') or [] if m.get('provider') == 'openrouter']
    try:                                                    # a list that cannot be read is a refusal, never a pass
        if listing_fn is None:                              # not fetched here: `check` fetches it, and only when every other check holds
            state['models_free'] = {'checked': False, 'problems': ['the public model list was not read yet']}
        else:
            state['models_free'] = {'checked': True, 'problems': bc.free_listing_problems(free_ids, listing_fn())}
    except Exception as exc:  # noqa: BLE001 - only the class is kept
        state['models_free'] = {'checked': False, 'problems': ['the public model list could not be read (%s)' % type(exc).__name__]}
    conf = _load(CONFIRMATION)
    age = None
    if conf and isinstance(conf.get('confirmed_utc'), str):
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(conf['confirmed_utc'].replace('Z', '+00:00'))).total_seconds() / 86400
        except ValueError:
            age = None
    state['prices'] = {'confirmation_present': bool(conf) and bool(conf.get('confirmed_by')),
                       'table_hash_matches': bool(conf) and conf.get('table_sha256') == sat.price_table_hash(), 'confirmed_age_days': age}
    if sat.using_test_ledger():
        state['ledger'] = {'opens': False, 'error': 'not the committed project ledger (a test ledger is never a launch ledger)'}
        state['run'] = {'other_run_active': True, 'owner_go_present': False}
        state['pi'] = {'version': None, 'pinned_version': hc.PI_VERSION}
        return state
    led = {'opens': False, 'in_sync_with_origin_main': False, 'stop_events': None, 'clean_worktree': False, 'remaining_inr': None}
    try:
        lines = sat._read_lines(sat.LEDGER_PATH)
        sat.validate_records(lines)
        led['stop_events'] = 1 if sat._other_stop_events(lines) else 0
        led['remaining_inr'] = sat.status()['remaining_inr']
        led['spent_inr'] = sat.status()['spent_inr']
        led['opens'] = True
        sat.check_remote(sat.LEDGER_PATH, sat.DEFAULT_REMOTE_REF)
        led['in_sync_with_origin_main'] = True
    except Exception as exc:  # noqa: BLE001 - any failure is a failed check; only the class is kept
        led['error'] = type(exc).__name__
    try:
        led['clean_worktree'] = _git('diff', '--quiet', 'HEAD', '--', str(sat.LEDGER_PATH.relative_to(ROOT))).returncode == 0
    except ValueError:                                  # a ledger outside the repository (a test's throwaway) is never "clean"
        led['clean_worktree'] = False
    state['ledger'] = led
    other = True
    try:
        sat.lock_total_ledger().close()
        other = False
    except Exception:  # noqa: BLE001
        other = True
    state['run'] = {'other_run_active': other, 'owner_go_present': go_valid(env=env)}
    try:
        version = subprocess.run([pr.pi_binary(), '--version'], capture_output=True, text=True, timeout=30).stdout.strip() or None
    except Exception:  # noqa: BLE001
        version = None
    state['pi'] = {'version': version, 'pinned_version': hc.PI_VERSION}
    return state


def check(env=None, listing_fn=None):
    """The list of launch checks for the facts as they are now. The public model list (the only network read of the gate, one GET with no key and
    no model call, made by the live transport module) is read last, and only when every other check already holds, so a launch that is
    refused for any other reason opens no socket."""
    checks = bc.launch_checks(gather(env, listing_fn))
    if listing_fn is None and all(c['ok'] for c in checks if not c['name'].startswith('free models')):
        from . import harness_live_transport as lt            # lazily: that module imports this one
        checks = bc.launch_checks(gather(env, lt.fetch_public_model_list))
    return checks


def refusals(checks):
    """Names of the failed checks (names only, never a value)."""
    return [c['name'] for c in checks if not c['ok']]
