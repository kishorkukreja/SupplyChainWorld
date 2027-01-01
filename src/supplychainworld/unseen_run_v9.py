"""Run private validation cases and keep only aggregates (thread "Create unseen validation cases").

The pure parts of `scripts/harbor_private_run.py`, testable without Docker. A private run must (1) never be traced,
(2) keep every case, answer and transcript in a private work folder that is deleted afterwards, and (3) hand out only
aggregates: counts, orders met, net cost, per profile. No case id, no per-case row, no error text leaves this module.

Nothing here calls a model. The caller supplies `run_trial(case, profile, workdir) -> dict`, which the script wires to
Harbor with a stand-in model. All numbers PROVISIONAL, needs practitioner value.
"""
import json
import os
from pathlib import Path

from . import tracing

AGG_SCHEMA = 'unseen-aggregate-1'
FORBIDDEN_ROOTS = ('/mnt/project-files',)
TRIAL_KEYS = ('verdict', 'completed', 'otif_orders_met', 'net_cost')


class TracingNotOff(RuntimeError):
    """Tracing could send something; a private run refuses to start."""


class UnsafePath(ValueError):
    """A work or output path is inside the repository, a shared folder, or open to other users."""


def assert_tracing_off(env=None, factory=None):
    """Refuse unless SCW_LANGFUSE is exactly '0', no LANGFUSE_* variable is set, and the repo's own tracing switch
    (`tracing.tracing_client`) returns None. Three independent conditions, so one change elsewhere cannot silently turn
    tracing on for a private run."""
    env = os.environ if env is None else env
    if env.get(tracing.ENABLE_ENV) != '0':
        raise TracingNotOff(f'{tracing.ENABLE_ENV} must be exactly 0 for a private run')
    if [k for k in env if k.startswith('LANGFUSE_')]:
        raise TracingNotOff('a LANGFUSE_* variable is set; a private run must have none')
    try:
        client = tracing.tracing_client(env, factory=factory if factory is not None else (lambda **kw: object()))
    except Exception as exc:                                    # the switch itself failing is not "off"
        raise TracingNotOff('the tracing switch could not be checked: ' + type(exc).__name__) from None
    if client is not None:
        raise TracingNotOff('tracing_client returned a client')
    try:                                                       # the default-on switch (tracing_v3) when this checkout has it
        from importlib import import_module
        v3 = import_module('supplychainworld.tracing_v3')
    except ImportError:
        return
    try:
        client = v3.tracing_client(env)
    except Exception as exc:                                    # noqa: BLE001
        raise TracingNotOff('the default-on tracing switch could not be checked: ' + type(exc).__name__) from None
    if client is not None:
        raise TracingNotOff('tracing_v3.tracing_client returned a client')


def assert_private_path(path, repo_root, *, must_be_empty_dir=False):
    p = Path(path).resolve()
    root = Path(repo_root).resolve()
    if p == root or root in p.parents:
        raise UnsafePath('path is inside the repository')
    shared = [Path(f) for f in FORBIDDEN_ROOTS] + [Path(f).resolve() for f in FORBIDDEN_ROOTS]
    if any(p == f or f in p.parents for f in shared) or any(str(p).startswith(f) for f in FORBIDDEN_ROOTS):
        raise UnsafePath('path is in a shared project folder')
    if p.exists() and p.stat().st_mode & 0o077 and p.is_dir():
        raise UnsafePath('folder is open to other users (needs mode 0700)')
    if must_be_empty_dir and p.exists() and any(p.iterdir()):
        raise UnsafePath('work folder must be empty')
    return p


def _row(raw):
    """Only the fields that may be aggregated, with safe types. Anything else a trial returned is dropped."""
    if not isinstance(raw, dict):
        return {'verdict': False, 'completed': False, 'otif_orders_met': 0, 'net_cost': None}
    met = raw.get('otif_orders_met')
    cost = raw.get('net_cost')
    ok = raw.get('verdict') is True and type(met) is int and met >= 0 and type(cost) is int
    return {'verdict': ok, 'completed': bool(ok and raw.get('completed')), 'otif_orders_met': met if ok else 0,
            'net_cost': cost if ok else None}


def run_private(cases, profiles, run_trial, *, workdir, repeats=1):
    """Play every case under every profile `repeats` times. Returns the aggregate dict (and only that).

    A trial that raises or returns no verdict counts as zero orders met and is counted as `no_verdict` (the same
    intention-to-treat rule as the public benchmark); the error's text is dropped because it could name a case."""
    if not cases or not profiles or type(repeats) is not int or repeats < 1:
        raise ValueError('need cases, profiles and repeats of at least 1')
    rows = {p: [] for p in profiles}
    for case in cases:
        n_orders = len(case['scenario']['orders'])
        for profile in profiles:
            for _ in range(repeats):
                try:
                    r = _row(run_trial(case, profile, workdir))
                except Exception:                                # noqa: BLE001 - class only, never the text
                    r = _row(None)
                rows[profile].append({**r, 'orders': n_orders})
    per = {}
    for p, rs in rows.items():
        scored = [r for r in rs if r['verdict']]
        per[p] = {'episodes': len(rs), 'no_verdict': len(rs) - len(scored), 'completed': sum(r['completed'] for r in rs),
                  'orders_met': sum(r['otif_orders_met'] for r in rs), 'orders_total': sum(r['orders'] for r in rs),
                  'orders_met_rate': round(sum(r['otif_orders_met'] for r in rs) / sum(r['orders'] for r in rs), 4),
                  'mean_net_cost': round(sum(r['net_cost'] for r in scored) / len(scored), 2) if scored else None}
    agg = {'schema': AGG_SCHEMA, 'cases': len(cases), 'repeats': repeats, 'profiles': per}
    if len(profiles) >= 2:
        a, b = rows[profiles[0]], rows[profiles[1]]
        diffs = [y['otif_orders_met'] / y['orders'] - x['otif_orders_met'] / x['orders'] for x, y in zip(a, b)]
        agg['second_minus_first_orders_met_rate'] = round(sum(diffs) / len(diffs), 4)
        agg['pairs'] = len(diffs)
    return agg


def write_aggregate(path, agg, repo_root):
    """Write the aggregate, refusing any key that could carry case content."""
    allowed = {'schema', 'cases', 'repeats', 'profiles', 'second_minus_first_orders_met_rate', 'pairs', 'fingerprint',
               'standin', 'profile_names'}
    if set(agg) - allowed:
        raise ValueError('unexpected aggregate keys')
    out = assert_private_path(Path(path).parent, repo_root) / Path(path).name
    out.write_text(json.dumps(agg, sort_keys=True, indent=1) + '\n')
    out.chmod(0o600)
    return out
