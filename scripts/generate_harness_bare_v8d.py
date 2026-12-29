"""Write the frozen tool text of the `v0.8_described` arm (issue #113): the v0.8 tools with repeated text removed, a unit line and
an example added, and the action_id schema tightened. The v0.8 files are the input and are not touched.

harness/pi/bare/world_tools_v8d.json     the six tools, reviewed text
docs/harness-tool-text-v8d.md            the before-and-after, in plain language, for Kish

Rule for removal (mechanical, so a reader can check it): a sentence of a tool description is removed when it is word for word in the
v0.8 system prompt, which the model sees on every request, and it is not the first sentence of that description. Nothing is lost:
a test checks every removed sentence against the prompt. Run from the repo root with PYTHONPATH=src. A test pins the files to this.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BARE = ROOT / 'harness' / 'pi' / 'bare'
DOC = ROOT / 'docs' / 'harness-tool-text-v8d.md'

UNIT_AND_EXAMPLE = {
    'read_state': ('Money is in whole USD, quantities are units, days are simulated days.',
                   'Example: {"section": "state"} reads only the state; {} reads everything.'),
    'read_recovery_offers': ('Prices are USD per unit, quantities are units, arrival_day is a simulated day.',
                             'Example: {} (no arguments).'),
    'read_scorecard': ('Money is in whole USD.', 'Example: {} (no arguments).'),
    'commit_recovery': ('Unit: quantity is whole units of components; cost is USD per unit from the rate card.',
                        'Example: {"choice": "expedite", "quantity": 4, "action_id": "buy-day1-a"}.'),
    'release_production': ('Unit: quantity is whole units of components turned into finished goods.',
                           'Example: {"quantity": 4, "action_id": "run-day1"}.'),
    'advance_day': ('Unit: one simulated day.', 'Example: {"action_id": "close-day1"} (the id is optional; {} also works).'),
}
ACTION_ID = {'type': 'string', 'minLength': 1, 'maxLength': 64,
             'description': 'optional; a distinct id you choose for this call (1 to 64 characters). Send the same id again to repeat '
                            'the call safely: it is never applied twice and you get the first answer back'}


def sentences(text):
    """Split a description into sentences (a full stop, a space, then a capital letter)."""
    return [s.strip() for s in re.split(r'(?<=[.])\s+(?=[A-Za-z])', text.strip()) if s.strip()]


def review(tool, prompt):
    """(new tool, removed sentences) for one v0.8 tool."""
    parts = sentences(tool['description'])
    kept, removed = [parts[0]], []
    for s in parts[1:]:
        (removed if s in prompt else kept).append(s)
    unit, example = UNIT_AND_EXAMPLE[tool['name']]
    new = json.loads(json.dumps(tool))
    new['description'] = ' '.join(kept + [unit, example])
    props = new['inputSchema']['properties']
    if 'action_id' in props:
        props['action_id'] = dict(ACTION_ID)
    return new, removed


def build():
    prompt = (BARE / 'system_prompt_v8.txt').read_text(encoding='utf-8')
    tools = json.loads((BARE / 'world_tools_v8.json').read_text(encoding='utf-8'))
    out, report = [], []
    for t in tools:
        new, removed = review(t, prompt)
        out.append(new)
        report.append((t, new, removed))
    return out, report


def plain_language(report):
    lines = ['# Tool text review, arm `tool_set=v0.8_described` (issue #113)', '',
             'For Kish. Everything below is the text the model sees for each of the six tools, before (v0.8, what runs today) and after '
             '(`v0.8_described`, new, off by default). PROVISIONAL: wording moves scores, so this is a separate arm to be compared, not an improvement we claim.', '',
             '## What changed, in plain words', '',
             '1. **Repeated text removed.** The tool descriptions copied the plant rules that the system prompt already states word for word '
             '(read_state alone carried about 5 KB of them). A sentence is removed only when it is word for word in the system prompt, which the '
             'model sees on every request. A test checks every removed sentence against the prompt. The first sentence of each tool stays.',
             '2. **A unit line and an example call added** to every tool, so the model sees what a good call looks like and what unit a number is in.',
             '3. **The `action_id` field is stricter:** 1 to 64 characters. Before, the world refused an empty id and accepted any length; now Pi refuses both before the world sees the call (checked with real Pi). '
             'The world and the checker are unchanged; the rules of the plant are unchanged.', '',
             'What did not change: the system prompt, the tool names, the argument names, which arguments are required, the enum values and minimums, '
             'the world, the checker, the transcript.', '']
    for old, new, removed in report:
        lines += ['## `%s`' % old['name'], '',
                  '**Before** (%d characters):' % len(old['description']), '', '> ' + old['description'].replace('\n', '\n> '), '',
                  '**After** (%d characters):' % len(new['description']), '', '> ' + new['description'].replace('\n', '\n> '), '']
        if removed:
            lines += ['**Removed (each is word for word in the system prompt):**', ''] + ['- ' + s for s in removed] + ['']
        if old['inputSchema'] != new['inputSchema']:
            lines += ['**Schema change:** `action_id` now has `minLength 1` and `maxLength 64`, and its description says so.', '']
    total_old = sum(len(o['description']) for o, _, _ in report)
    total_new = sum(len(n['description']) for _, n, _ in report)
    lines += ['## Size', '', 'Tool descriptions together: %d characters before, %d after.' % (total_old, total_new), '']
    return '\n'.join(lines)


def main():
    out, report = build()
    (BARE / 'world_tools_v8d.json').write_text(json.dumps(out, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    DOC.write_text(plain_language(report), encoding='utf-8')


if __name__ == '__main__':
    main()
