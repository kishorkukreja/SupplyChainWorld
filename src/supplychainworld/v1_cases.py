"""Case loader for v1: the v0.9 cases plus the winnable replacement for s09-alt-cheaper-10d, without editing `world_mcp_v9` (plan-bound).

`fixture_by_id` looks in the v0.9 file first, so every old case comes back exactly as `world_mcp_v9.fixture_by_id` returns it, then in the replacement file.
`install()` makes the same lookup the one `world_mcp_v9` and the grader use, in this process only (idempotent, and it never changes what an old id returns)."""
import json
from pathlib import Path

from . import world_mcp_v9 as w9

ROOT = Path(__file__).resolve().parents[2]
EXTRA_FILE = 'fixtures/dynamic/v0.9-replacement/cases.json'
_ORIGINAL = w9.fixture_by_id


def extra_fixtures(root=ROOT):
    p = Path(root) / EXTRA_FILE
    return json.loads(p.read_text())['fixtures'] if p.exists() else []


def all_fixtures(root=ROOT):
    return list(w9.load_fixtures_v9(root)) + extra_fixtures(root)


def extra_ids(root=ROOT):
    return [f['fixture_id'] for f in extra_fixtures(root)]


def fixture_by_id(fixture_id):
    try:
        return _ORIGINAL(fixture_id)
    except KeyError:
        for f in extra_fixtures():
            if f['fixture_id'] == fixture_id:
                return f
    raise KeyError('unknown fixture %r' % (fixture_id,))


def install():
    w9.fixture_by_id = fixture_by_id


def uninstall():
    w9.fixture_by_id = _ORIGINAL
