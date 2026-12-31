"""Harness configuration for the stock Pi runtime (stage 1, issue #57). Pi bare, the switch list and the config hash.

"Pi bare" is stock Pi (`@earendil-works/pi-coding-agent`, pinned) with every optional part switched off: our fixed system
prompt, the six world tools over MCP, no extension, skill, prompt template, context file or built-in tool, no network
at startup, no compaction. It is the new baseline (design doc section 5.21). The v0.7 loop is the historical reference
and is described in `V07_REFERENCE` so a test can pin it; nothing here imports v0.7 loop code.

The switch list is data. Every switch is off by default and only the default is runnable in stage 1; asking for any other
setting raises `NotBuiltYet`, so no arm can claim a part that does not exist. The config hash covers what changes what
the model sees or does: the Pi version, the lockfile, the flags, the settings, the MCP entry, the system prompt, and the
tool names, descriptions and schemas. It leaves out machine details (temp paths, the stand-in port).

All business numbers in the world are PROVISIONAL, needs practitioner value. Nothing here says anything about model ability.
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PI_DIR = ROOT / 'harness' / 'pi'
BARE_DIR = PI_DIR / 'bare'

PI_PACKAGE = '@earendil-works/pi-coding-agent'
PI_VERSION = '1.12.0'
NODE_MIN = '22.19.0'
MCP_SERVER_NAME = 'world'
CONFIG_SCHEMA = 'harness-config-1'

NOT_BUILT_YET = 'this switch setting is not built yet; only the default (off) is runnable in stage 1'

# name -> (default, other settings named in the design doc 9.1). All names are working labels.
SWITCHES = {
    'loop_mode': ('single_json', ('multi_json', 'code')),
    'tool_set': ('v0.7', ('v0.8', 'v0.8_described', 'v0.9')),
    'output_shaping': ('v0.7', ('trimmed',)),
    'context_package': ('v0.7_prompt', ('v0.8_package',)),
    'state_record': ('off', ('on',)),
    'manager': ('off', ('on',)),
    'plan': ('off', ('start_only', 'start_plus_weekly')),
    'skills': ('off', ('on',)),
    'hooks_before': ('off', ('on',)),
    'repair_retries': ('off', ('0', '1', '2')),   # with hooks_before=on: how many repeats of a blocked call are blocked again (default 1)
    'hooks_after': ('off', ('on',)),
    'hooks_day_end': ('off', ('on',)),
    'hooks_error': ('off', ('on',)),
    'history': ('full', ('last_n', 'summary')),
    'notes': ('off', ('on',)),
    'reflection': ('off', ('on',)),
    'subagents': ('off', ('on',)),
    'advisor': ('off', ('on_request', 'on_request_or_stuck')),
    'workspace': ('off', ('on',)),
    'domain_tools': ('off', ('calculators', 'calculators_whatif', 'calculators_plus_advisors')),
    'extra_mcp_servers': ('off', ('on',)),
    'permissions': ('all', ('read_commit', 'read_only')),   # which authorities are granted (issue #76); 'all' = v0.7
    'forecaster': ('none', ('moving_average', 'ets', 'stl', 'chronos2', 'timestral')),
}


# Non-default settings that are built and runnable. Everything else still raises NotBuiltYet.
BUILT = {('tool_set', 'v0.8'), ('tool_set', 'v0.8_described'), ('tool_set', 'v0.9'), ('advisor', 'on_request'), ('advisor', 'on_request_or_stuck'), ('extra_mcp_servers', 'on'), ('state_record', 'on'),
         ('context_package', 'v0.8_package'), ('output_shaping', 'trimmed'),
         ('hooks_before', 'on'), ('repair_retries', '0'), ('repair_retries', '1'), ('repair_retries', '2'), ('domain_tools', 'calculators'), ('domain_tools', 'calculators_whatif'),
         ('hooks_after', 'on'), ('hooks_day_end', 'on'), ('hooks_error', 'on'), ('permissions', 'read_commit'), ('permissions', 'read_only')}


class NotBuiltYet(ValueError):
    pass


def switch_defaults():
    return {name: default for name, (default, _) in SWITCHES.items()}


def validate_switches(switches):
    """Return the full switch dict. An unknown name or value is a ValueError; a known non-default value is NotBuiltYet."""
    out = switch_defaults()
    for name, value in dict(switches or {}).items():
        if name not in SWITCHES:
            raise ValueError('unknown switch %r' % (name,))
        default, others = SWITCHES[name]
        if value == default:
            continue
        if value not in others:
            raise ValueError('switch %r has no setting %r' % (name, value))
        if (name, value) in BUILT:
            out[name] = value
            continue
        raise NotBuiltYet('%s: %s=%s' % (NOT_BUILT_YET, name, value))
    if out['repair_retries'] != 'off' and out['hooks_before'] != 'on':
        raise ValueError('repair_retries only means something with hooks_before=on')
    if out['hooks_before'] == 'on' and out['repair_retries'] == 'off':
        out['repair_retries'] = '1'          # the default limit is written down, so one behaviour has one hash
    return out


# What the v0.7 loop does today, written down from the code and pinned by tests/test_harness_pi_baseline.py.
# Nothing in the harness imports the v0.7 loop; the test imports it only to compare.
V07_REFERENCE = {
    'runner': 'agent_runner_v7.ObservableRunnerV7',
    'adapter': 'llm_adapter_v2 (length-aware) over eval19_v5.AgentV5',
    'tools': ['read_state', 'read_recovery_offers', 'read_scorecard', 'commit_recovery', 'release_production', 'advance_day'],
    'calls_per_turn': 1,
    'memory_window_exchanges': 8,
    'max_nudges_for_non_tool_replies': 2,
    'nudge_text': 'Reply with exactly one tool call and no prose.',
    'max_attempts_per_day': 12,
    'max_total_attempts': 500,
    'observation_mode': 'first full view, then changes only; read_state returns the complete view',
    'system_prompt': 'eval19_v5.S01_SYSTEM_PROMPT_V5',
    'checker': 'dynamic_verifier_v7',
}


def sha256_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


# tool_set -> (prompt file, tool file). v0.8_described (issue #113) keeps the v0.8 prompt and has reviewed tool text.
TOOL_FILES = {'v0.7': ('system_prompt.txt', 'world_tools.json'),
              'v0.8': ('system_prompt_v8.txt', 'world_tools_v8.json'),
              'v0.8_described': ('system_prompt_v8.txt', 'world_tools_v8d.json'),
              'v0.9': ('system_prompt_v9.txt', 'world_tools_v9.json')}      # S01 v0.9 world: advance_day takes days


def load_bare_inputs(tool_set='v0.7'):
    """The frozen prompt text and tool list. v0.7 files come from scripts/generate_harness_bare.py, v0.8 files (an optional
    action_id on the three action tools, one rule restated, one added) from scripts/generate_harness_bare_v8.py."""
    if tool_set not in TOOL_FILES:
        raise ValueError('unknown tool_set %r' % (tool_set,))
    prompt_name, tools_name = TOOL_FILES[tool_set]
    prompt = (BARE_DIR / prompt_name).read_text(encoding='utf-8')
    tools = json.loads((BARE_DIR / tools_name).read_text(encoding='utf-8'))
    return prompt, tools


# Pi settings.json for Pi bare. Written to the agent directory of each run.
BARE_SETTINGS = {
    'defaultThinkingLevel': 'off',
    'defaultTools': [],                       # no built-in read, bash, edit or write
    'compaction': {'enabled': False},         # history switch = full
    'retry': {'enabled': True, 'maxRetries': 3, 'baseDelayMs': 2000, 'maxAgentDelayMs': 60000,
              'provider': {'maxRetries': 0}},
    'defaultProjectTrust': 'never',
    'quietStartup': True,
    'images': {'blockImages': True},
    'cacheWarming': 'off',
    'packages': [], 'extensions': [], 'skills': [],
}

# Flags that switch Pi's own extras off. `--system-prompt` and the paths are added by the runner.
BARE_FLAGS = [
    '--mode', 'rpc', '--offline',
    '--no-extensions', '-e', 'builtin:mcp',
    '--no-builtin-tools', '--no-skills', '--no-prompt-templates', '--no-themes',
    '--no-context-files', '--no-approve', '--thinking', 'off',
]


def bare_mcp_entry():
    """The one MCP server Pi bare may start. `command` and `args` are filled by the runner; exposure is direct so the six
    tools are in the request itself, not behind code mode."""
    return {'exposure': 'direct', 'description': 'The supply chain plant world: six tools.'}


def build_config(switches=None, *, lockfile=None, extra_mcp=None):
    """The hash-bearing configuration of one arm. Only machine-independent facts go in."""
    sw = validate_switches(switches)
    extra = hm_validate(extra_mcp)
    if extra and sw['extra_mcp_servers'] != 'on':
        raise ValueError('extra MCP servers need the switch extra_mcp_servers=on')
    if sw['extra_mcp_servers'] == 'on' and not extra:
        raise ValueError('extra_mcp_servers=on needs at least one server named in the plan')
    prompt, tools = load_bare_inputs(sw['tool_set'])
    if sw['domain_tools'] in ('calculators', 'calculators_whatif'):
        from . import harness_whatif
        tools = tools + harness_whatif.calculator_tools(sw['domain_tools'])       # the calculators (and the what-if projection) are pinned in the hash like every other tool
    if sw['advisor'] != 'off':
        if sw['tool_set'] != 'v0.9':
            raise ValueError('the advisor is built for the v0.9 world server only')
        from . import harness_advisor
        tools = tools + [harness_advisor.ASK_ADVISOR_TOOL]      # pinned in the hash like every other tool
    flags = list(BARE_FLAGS)
    if sw['permissions'] != 'all':                       # stock Pi's own --exclude-tools: the tool is never declared to the model
        from . import harness_hooks
        names = harness_hooks.excluded_tools(sw['permissions'], [t['name'] for t in tools])
        tools = [t for t in tools if t['name'] not in names]
        flags += ['--exclude-tools', ','.join('mcp__%s__%s' % (MCP_SERVER_NAME, n) for n in names)]
    lock = Path(lockfile) if lockfile else PI_DIR / 'package-lock.json'
    return {
        'schema': CONFIG_SCHEMA,
        'arm': 'pi_bare' if sw == switch_defaults() else 'pi_custom',
        'runtime': {'package': PI_PACKAGE, 'version': PI_VERSION, 'lockfile_sha256': sha256_file(lock),
                    'node_min': NODE_MIN},
        'flags': flags,
        'settings': BARE_SETTINGS,
        'mcp': {'server': MCP_SERVER_NAME, **bare_mcp_entry()},
        'mcp_extra_servers': mcp_config_part(extra),
        'tool_name_prefix': 'mcp__%s__' % MCP_SERVER_NAME,   # Pi shows the model mcp__world__read_state, not read_state
        'system_prompt_sha256': sha256_text(prompt),
        'tools': [{'name': t['name'], 'description': t['description'], 'inputSchema': t['inputSchema']} for t in tools],
        # `permissions` is left out while it is at its default, so the configuration hash of every earlier arm is unchanged
        'switches': {k: v for k, v in sw.items() if not (k == 'permissions' and v == 'all')},
    }


WORLD_SERVER_MODULE = 'supplychainworld.world_mcp_shaped'


def world_server_args(switches, fixture_id, out_dir):
    """The arguments that start OUR world server for these switches, so the server and the configuration hash agree."""
    sw = validate_switches(switches)
    return ['-m', WORLD_SERVER_MODULE, '--fixture', fixture_id, '--dir', str(out_dir),
            '--tool-set', sw['tool_set'], '--output-shaping', sw['output_shaping']]


def check_server_args(switches, mcp_args):
    """Refuse a world server started with settings that differ from the switches (the hash would then describe a run that did
    not happen). Only checks arguments that name one of our world server modules."""
    args = list(mcp_args or [])
    if not any(isinstance(a, str) and a.startswith('supplychainworld.world_mcp') for a in args):
        return
    sw = validate_switches(switches)
    shaped = any(a == WORLD_SERVER_MODULE for a in args)

    def value(flag, default):
        return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else default
    default_tool_set = 'v0.9' if any(a in V9_SERVER_MODULES for a in args) else 'v0.8' if any(a in ('supplychainworld.world_mcp_v8', WORLD_SERVER_MODULE, CHECKED_SERVER_MODULE, HOOKED_SERVER_MODULE) for a in args) else 'v0.7'
    if value('--tool-set', default_tool_set) != sw['tool_set']:
        raise ValueError('the world server tool set differs from the tool_set switch')
    if value('--output-shaping', 'v0.7') != sw['output_shaping'] or (sw['output_shaping'] != 'v0.7' and not shaped):
        raise ValueError('the world server output shaping differs from the output_shaping switch')


CHECKED_SERVER_MODULE = 'supplychainworld.world_mcp_checked'
V9_SERVER_MODULE = 'supplychainworld.world_mcp_v9'               # S01 v0.9 world, plain (tool_set v0.9, no stage 3 or hooks switch)
HOOKED_V9_SERVER_MODULE = 'supplychainworld.world_mcp_hooked_v9'   # S01 v0.9 world with the stage 3 and hooks switches
V9_SERVER_MODULES = (V9_SERVER_MODULE, HOOKED_V9_SERVER_MODULE)


def checked_server_args(switches, fixture_id, out_dir):
    """The arguments of the stage 3 world server for these switches (issue #59), so a hash can only describe a server that was run."""
    sw = validate_switches(switches)
    if sw['output_shaping'] != 'v0.7':
        raise ValueError('output_shaping=trimmed and the stage 3 server are not combined yet')
    return ['-m', CHECKED_SERVER_MODULE, '--fixture', fixture_id, '--dir', str(out_dir), '--tool-set', sw['tool_set'],
            '--hooks-before', sw['hooks_before'], '--retries', sw['repair_retries'] if sw['repair_retries'] != 'off' else '1',
            '--domain-tools', sw['domain_tools']]


HOOKED_SERVER_MODULE = 'supplychainworld.world_mcp_hooked'
HOOKED_SWITCHES = ('hooks_after', 'hooks_day_end', 'hooks_error')


def hooked_needed(sw):
    """True when a switch of issue #76 is on, so the world server must be the hooks server."""
    return sw['permissions'] != 'all' or any(sw[n] != 'off' for n in HOOKED_SWITCHES) or sw['advisor'] != 'off'


def hooked_server_args(switches, fixture_id, out_dir):
    """The arguments of the hooks server (issue #76): the stage 3 arguments plus the permission mode and the three hooks."""
    sw = validate_switches(switches)
    args = checked_server_args(sw, fixture_id, out_dir)
    args[1] = HOOKED_V9_SERVER_MODULE if sw['tool_set'] == 'v0.9' else HOOKED_SERVER_MODULE
    extra = ['--advisor', sw['advisor']] if sw['advisor'] != 'off' else []
    return args + ['--granted', sw['permissions']] + [x for n in HOOKED_SWITCHES for x in ('--' + n.replace('_', '-'), sw[n])] + extra


def check_checked_server_args(switches, mcp_args):
    """Refuse a stage 3 or hooks world server whose settings differ from the switches (the same fault as a hash that says one
    thing and a server that does another). The arguments are read the way the server reads them (argparse, no abbreviations,
    `--flag=value` too). A server that is neither module must have every stage 3 and hooks switch off."""
    import argparse
    sw = validate_switches(switches)
    args = list(mcp_args or [])
    module = next((m for m in (HOOKED_V9_SERVER_MODULE, HOOKED_SERVER_MODULE) if m in args), CHECKED_SERVER_MODULE if CHECKED_SERVER_MODULE in args else None)
    if (module == HOOKED_V9_SERVER_MODULE) != (sw['tool_set'] == 'v0.9') and module is not None:
        raise ValueError('the world server version differs from the tool_set switch')
    if module is None:
        if sw['hooks_before'] != 'off' or sw['domain_tools'] != 'off' or hooked_needed(sw):
            raise ValueError('a stage 3 switch is on but the world server is not the stage 3 server')
        return
    if module == CHECKED_SERVER_MODULE and hooked_needed(sw):
        raise ValueError('a hooks or permissions switch is on but the world server is not the hooks server')
    if sw['output_shaping'] != 'v0.7':
        raise ValueError('output_shaping=trimmed and the stage 3 server are not combined yet')
    ap = argparse.ArgumentParser(allow_abbrev=False, exit_on_error=False)
    for flag in ('--fixture', '--dir', '--tool-set'):
        ap.add_argument(flag)
    ap.add_argument('--hooks-before', default='off')
    ap.add_argument('--retries', default='1')
    ap.add_argument('--domain-tools', default='off')
    ap.add_argument('--advisor', default='off')
    ap.add_argument('--advisor-model', default=None)      # the model is the profile's setting; the mode is the switch
    if module in (HOOKED_SERVER_MODULE, HOOKED_V9_SERVER_MODULE):
        ap.add_argument('--granted', default='all')
        for n in HOOKED_SWITCHES:
            ap.add_argument('--' + n.replace('_', '-'), default='off')
    try:
        got = ap.parse_args(args[args.index(module) + 1:])      # the server refuses an unknown flag, so does this
    except (argparse.ArgumentError, SystemExit):
        raise ValueError('the world server arguments cannot be read') from None
    retries = sw['repair_retries'] if sw['repair_retries'] != 'off' else '1'
    pairs = [('--advisor', got.advisor, sw['advisor']), ('--hooks-before', got.hooks_before, sw['hooks_before']), ('--domain-tools', got.domain_tools, sw['domain_tools']),
             ('--retries', got.retries, retries)]
    if module in (HOOKED_SERVER_MODULE, HOOKED_V9_SERVER_MODULE):
        pairs += [('--granted', got.granted, sw['permissions'])]
        pairs += [('--' + n.replace('_', '-'), getattr(got, n), sw[n]) for n in HOOKED_SWITCHES]
    for flag, have, wanted in pairs:
        if have != wanted:
            raise ValueError('the world server %s differs from the switches' % flag)


def hm_validate(extra):
    from . import harness_mcp
    return harness_mcp.validate_extra_servers(extra)


def mcp_config_part(extra):
    from . import harness_mcp
    return harness_mcp.config_part(extra)


def config_hash(config):
    return sha256_text(canonical(config))
