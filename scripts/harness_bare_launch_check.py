"""Launch checks for the Pi bare check run. Read only: it makes no model call and no network call except the `git fetch` the ledger
check itself does. It prints, for every condition, ok or NOT ok and a short reason. Key variables are checked by NAME only: whether
each is set, never its value. Exit code 0 only if every condition holds. The logic is `supplychainworld.harness_bare_gate`.

    PYTHONPATH=src python scripts/harness_bare_launch_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from supplychainworld import harness_bare_gate as gate  # noqa: E402


def main():
    checks = gate.check()
    for c in checks:
        print('%-8s %-36s %s' % ('ok' if c['ok'] else 'NOT ok', c['name'], c['detail']))
    ok = all(c['ok'] for c in checks)
    print('ALL CONDITIONS HOLD' if ok else 'NOT READY: this is the expected state before the owner\'s go and the price re-read')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
