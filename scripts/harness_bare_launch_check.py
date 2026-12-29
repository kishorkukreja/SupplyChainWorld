"""Launch checks for the Pi bare check run. Read only: it makes no model call and no network call except the `git fetch` the ledger
check itself does. It prints, for every condition, ok or NOT ok and a short reason. Key variables are checked by NAME only: whether
each is set, never its value. Exit code 0 only if every condition holds.

    PYTHONPATH=src python scripts/harness_bare_launch_check.py
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from supplychainworld import harness_bare_check as bc  # noqa: E402
from supplychainworld import harness_config as hc  # noqa: E402
from supplychainworld import harness_pi_runner as pr  # noqa: E402
from supplychainworld import harness_sarvam_total as sat  # noqa: E402
from supplychainworld import sarvam_adapter as sa  # noqa: E402

CHECK = ROOT / 'evidence' / 'harness-bare-check'
PLAN, DOC = CHECK / 'plan.json', ROOT / 'docs' / 'harness-bare-check-plan.md'
CONFIRMATION, GO = CHECK / 'price_table_confirmation.json', CHECK / 'owner_go.json'
KEY_NAMES = ('SARVAM_API_KEY', 'OPENROUTER_API_KEY')


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)


def price_table_hash():
    body = json.dumps({'prices': {k: list(v) for k, v in sorted(sa.PRICES_INR_PER_M.items())}, 'gst': sa.GST_FACTOR}, sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()


def gather(env=None):
    env = os.environ if env is None else env
    state = {'keys': {k: bool(env.get(k)) for k in KEY_NAMES}}
    # OpenRouter's key may be injected by the sandbox proxy instead of set here; the owner states that with SCW_OPENROUTER_VIA_PROXY=1
    if env.get('SCW_OPENROUTER_VIA_PROXY') == '1':
        state['keys']['OPENROUTER_API_KEY'] = True
    # plan
    plan = json.loads(PLAN.read_text()) if PLAN.exists() else None
    doc_hash = None
    if DOC.exists():
        m = re.search(r'plan_sha256:\s*`?([0-9a-f]{64})', DOC.read_text())
        doc_hash = m.group(1) if m else None
    tracked = git('ls-files', '--error-unmatch', str(PLAN.relative_to(ROOT))).returncode == 0
    clean = git('diff', '--quiet', 'HEAD', '--', str(PLAN.relative_to(ROOT))).returncode == 0
    state['plan'] = {'committed': bool(plan) and tracked and clean,
                     'hash_matches': bool(plan) and bc.plan_hash(plan) == plan.get('plan_sha256') == doc_hash,
                     'allowance_inr': plan['spend']['allowance_inr'] if plan else None,
                     'probe_first': bool(plan) and all(plan['queue'][i]['kind'] == 'probe' for i in range(0, len(plan['queue']), 11))}
    # prices
    conf = json.loads(CONFIRMATION.read_text()) if CONFIRMATION.exists() else None
    age = None
    if conf and isinstance(conf.get('confirmed_utc'), str):
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(conf['confirmed_utc'].replace('Z', '+00:00'))).total_seconds() / 86400
        except ValueError:
            age = None
    state['prices'] = {'confirmation_present': bool(conf) and bool((conf or {}).get('confirmed_by')),
                       'table_hash_matches': bool(conf) and conf.get('table_sha256') == price_table_hash(), 'confirmed_age_days': age}
    # ledger
    led = {'opens': False, 'in_sync_with_origin_main': False, 'stop_events': None, 'clean_worktree': False, 'remaining_inr': None}
    try:
        lines = sat._read_lines(sat.LEDGER_PATH)
        sat.validate_records(lines)
        led['stop_events'] = 1 if sat._other_stop_events(lines) else 0
        led['remaining_inr'] = sat.status()['remaining_inr']
        led['opens'] = True
        sat.check_remote(sat.LEDGER_PATH, sat.DEFAULT_REMOTE_REF)
        led['in_sync_with_origin_main'] = True
    except Exception as exc:  # noqa: BLE001 - any failure is a failed check, with the class only
        led['error'] = type(exc).__name__
    led['clean_worktree'] = git('diff', '--quiet', 'HEAD', '--', str(sat.LEDGER_PATH.relative_to(ROOT))).returncode == 0
    state['ledger'] = led
    # one run at a time
    other = True
    try:
        lock = sat.lock_total_ledger()
        lock.close()
        other = False
    except Exception:  # noqa: BLE001
        other = True
    go = json.loads(GO.read_text()) if GO.exists() else None
    state['run'] = {'other_run_active': other, 'owner_go_present': bool(go) and bool(go.get('message_id'))
                    and bool(plan) and go.get('plan_sha256') == plan.get('plan_sha256')}
    # pi
    try:
        version = subprocess.run([pr.pi_binary(), '--version'], capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception:  # noqa: BLE001
        version = None
    state['pi'] = {'version': version, 'pinned_version': hc.PI_VERSION}
    return state


def main():
    checks = bc.launch_checks(gather())
    for c in checks:
        print('%-8s %-36s %s' % ('ok' if c['ok'] else 'NOT ok', c['name'], c['detail']))
    ok = all(c['ok'] for c in checks)
    print('ALL CONDITIONS HOLD' if ok else 'NOT READY: this is the expected state before the owner\'s go and the price re-read')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
