"""Write the two frozen inputs of Pi bare (harness stage 1, issue #57) from the v0.7 sources.

harness/pi/bare/system_prompt.txt   the v0.7 S01 system prompt, text only
harness/pi/bare/world_tools.json    the six world tools (name, description, JSON schema) as v0.7 offers them

Run from the repo root with PYTHONPATH=src. A test pins both files to the v0.7 sources, so any drift is caught.
The harness itself never imports v0.7 loop code; only this script and that test do.
"""
import json
from pathlib import Path

from supplychainworld import eval19_v5 as ev
from supplychainworld.agent_runner_v7 import ObservableRunnerV7
from supplychainworld.dynamic_demo_v7 import factory, load_fixtures

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'harness' / 'pi' / 'bare'


def build():
    fixture = load_fixtures()[0]
    runner = ObservableRunnerV7(factory(fixture, [])())
    tools = [t['function'] for t in ev.s01_tools(runner.tool_definitions())]
    tools = [{'name': t['name'], 'description': t['description'], 'inputSchema': t['parameters']} for t in tools]
    return ev.S01_SYSTEM_PROMPT_V5, tools


def main():
    prompt, tools = build()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'system_prompt.txt').write_text(prompt, encoding='utf-8')
    (OUT / 'world_tools.json').write_text(json.dumps(tools, indent=2, sort_keys=True) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
