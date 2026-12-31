"""The S01 v0.9 world served over MCP (stdio) with the v0.9 tool contract (issue #91, harness stage 4 follow-up).

Beside `world_mcp_v8` (untouched). Same session shape, run record, journal rebuild and repeat-safe `action_id` as v0.8.
What differs is only the world and the runner underneath: `OperationalWorldV9` (worked examples, `cancelled_by`) and
`ObservableRunnerV9` (`advance_day` takes an optional `days`), and a tool list that says so (`world_tools_v9.json`).
The transcript schema is `dyn09-transcript-9`; `replay_v9` and `dynamic_verifier_v9` read it.

The scenario fixtures are `fixtures/dynamic/v0.9/scenarios.json`. A repeat of an `advance_day` with the same
`action_id` returns the first answer and does not close days twice.

All numbers are PROVISIONAL, needs practitioner value.
"""
import argparse
import json
import sys
from pathlib import Path

from . import world_mcp_v7 as v7
from . import world_mcp_v8 as v8
from .agent_runner_v8 import ID_TOOLS  # noqa: F401
from .agent_runner_v9 import ObservableRunnerV9
from .dynamic_v9 import OperationalWorldV9, ScenarioV9

ROOT = Path(__file__).resolve().parents[2]
FIXTURES_PATH = 'fixtures/dynamic/v0.9/scenarios.json'
JOURNAL, EPISODE = v7.JOURNAL, v7.EPISODE


def load_fixtures_v9(root=ROOT):
    return json.loads((Path(root) / FIXTURES_PATH).read_text())['fixtures']


def fixture_by_id(fixture_id):
    for f in load_fixtures_v9():
        if f['fixture_id'] == fixture_id:
            return f
    raise KeyError('unknown fixture %r' % (fixture_id,))


def factory_v9(fixture, sink=None):
    def make():
        w = OperationalWorldV9(fixture['horizon_days'], scenario=ScenarioV9(**fixture['scenario']))
        if sink is not None:
            sink.append(w)
        return w
    return make


class WorldSessionV9(v8.WorldSessionV8):
    """The v0.8 session with the v0.9 world and runner. Nothing else changes."""

    def __init__(self, fixture, out_dir=None):
        self._ids = {}
        self.conflicts = 0
        self.fixture, self.out_dir = fixture, Path(out_dir) if out_dir else None
        self._sink = []
        self._runner = ObservableRunnerV9(factory_v9(fixture, self._sink)(),
                                          granted=getattr(self, '_granted_for_runner', ('read', 'commit', 'advance')))
        r = self._runner
        r._world.reset()
        r._reset_log()
        r._cursor = 0
        r._initial = {'view': r.view(), 'events': r._new_events()}
        r._status = 'running'
        self._pending = r._observe()
        self._first = json.loads(json.dumps(self._pending))
        self._first_answers = {}
        self.duplicates = 0
        if self.out_dir:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            journal = self.out_dir / JOURNAL
            if journal.exists():
                for line in journal.read_text().splitlines():
                    if line.strip():
                        rec = json.loads(line)
                        self._apply(rec['tool'], rec['arguments'])
            self._write_episode()


def load_tools():
    return json.loads((ROOT / 'harness' / 'pi' / 'bare' / 'world_tools_v9.json').read_text())


def serve(session, stdin=None, stdout=None):
    """The v0.8 JSON-RPC loop with the v0.9 tool list."""
    real = v8.load_tools
    v8.load_tools = lambda _tool_set: load_tools()
    try:
        v8.serve(session, 'v0.8', stdin, stdout)
    finally:
        v8.load_tools = real


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--fixture', required=True)
    ap.add_argument('--dir', required=True)
    a = ap.parse_args(argv)
    serve(WorldSessionV9(fixture_by_id(a.fixture), a.dir), sys.stdin, sys.stdout)


if __name__ == '__main__':
    main()
