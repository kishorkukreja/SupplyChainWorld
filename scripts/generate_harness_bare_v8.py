"""Write the frozen Pi bare inputs for the v0.8 tool contract (issue #108): the v0.7 prompt and tools, with the id rules.

harness/pi/bare/system_prompt_v8.txt   v0.7 prompt, `once_only` restated, `repeat_id` added
harness/pi/bare/world_tools_v8.json    the six tools; action_id offered on commit_recovery, release_production, advance_day

Run from the repo root with PYTHONPATH=src. A test pins both files to this derivation.
"""
import json
from pathlib import Path

from supplychainworld import agent_runner_v8 as r8
from supplychainworld import eval19_v5 as ev5

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'harness' / 'pi' / 'bare'
ID_PROPERTY = {'type': 'string', 'description': 'optional; a distinct id you choose for this call. Send the same id again to repeat the '
               'call safely: it is never applied twice and you get the first answer back'}


def build():
    from supplychainworld.agent_runner_v7 import RULES_V7
    old_once = ev5.RULES_V5['once_only']
    prompt = ev5.S01_SYSTEM_PROMPT_V5
    assert old_once in prompt and ev5.RULES_V5['once_only'] == RULES_V7['once_only']
    prompt = prompt.replace(old_once, r8.RULES_V8['once_only']) + '\n- ' + r8.RULES_V8['repeat_id']
    tools = json.loads((OUT / 'world_tools.json').read_text())
    for t in tools:
        if t['name'] in r8.ID_TOOLS:
            t['inputSchema']['properties']['action_id'] = dict(ID_PROPERTY)
            t['description'] = t['description'].replace(old_once, r8.RULES_V8['once_only']).rstrip() + ' ' + r8.RULES_V8['repeat_id']
    return prompt, tools


def main():
    prompt, tools = build()
    (OUT / 'system_prompt_v8.txt').write_text(prompt, encoding='utf-8')
    (OUT / 'world_tools_v8.json').write_text(json.dumps(tools, indent=2, sort_keys=True) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
