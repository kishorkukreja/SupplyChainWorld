"""Which MCP servers stock Pi may start (harness stage 1d, issue #103).

Pi's own MCP client (`builtin:mcp`) does the connecting; there is no bridge to write. This module is the rule about WHICH servers:
* The world server is always the one named `world`, started with `python -m supplychainworld.world_mcp_v8`.
* Any other server must be named in the plan, only when the switch `extra_mcp_servers` is on (off by default), and must be a
  local stdio command. A network server (a `url`, a `type` of http or sse, headers, auth) is refused: those are not built.
* Each extra server pins the tools it may offer (name, description, input schema). They are part of the configuration hash,
  and the live list is compared with the pin by `check_live_tools`.
* Pi writes nothing of its own into the agent directory that adds servers: the runner writes `mcp.json`, and project trust is
  off, so a `.pi/mcp.json` in the working directory is never read (a real-Pi test plants a decoy to prove it).
No model call, no network code. All of it is data and checks.
"""
import json
import re

NAME = re.compile(r'^[a-z][a-z0-9_]{0,30}$')
WORLD_SERVER = 'world'
MAX_EXTRA = 4
NETWORK_KEYS = {'url', 'type', 'headers', 'auth', 'transport'}
SERVER_KEYS = {'command', 'args', 'env', 'tools'}
SECRETISH = re.compile(r'(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)', re.I)
TOOL_KEYS = {'name', 'description', 'inputSchema'}


class McpPlanError(ValueError):
    pass


class NetworkServerNotBuilt(McpPlanError):
    pass


def _tool(t):
    if not isinstance(t, dict) or set(t) != TOOL_KEYS or not isinstance(t['name'], str) or not NAME.match(t['name'].replace('-', '_')) \
            or not isinstance(t['description'], str) or not isinstance(t['inputSchema'], dict):
        raise McpPlanError('a pinned tool is {name, description, inputSchema}')
    return {'name': t['name'], 'description': t['description'], 'inputSchema': t['inputSchema']}


def validate_extra_servers(servers):
    """`servers` is a dict name -> {command, args, env?, tools}. Returns a clean copy; raises McpPlanError."""
    if servers in (None, {}):
        return {}
    if not isinstance(servers, dict):
        raise McpPlanError('extra MCP servers are a mapping of name to entry')
    if len(servers) > MAX_EXTRA:
        raise McpPlanError('at most %d extra MCP servers' % MAX_EXTRA)
    spaces, out = {}, {}
    for name, entry in servers.items():
        if not isinstance(name, str) or not NAME.match(name):
            raise McpPlanError('server names are lowercase letters, digits and underscores')
        if name == WORLD_SERVER:
            raise McpPlanError('the name `world` is the world server and cannot be reused')
        if name.replace('_', '-') in spaces or name in spaces.values():
            raise McpPlanError('names that differ only in - and _ share a namespace')
        spaces[name.replace('_', '-')] = name
        if not isinstance(entry, dict):
            raise McpPlanError('a server entry is an object')
        if NETWORK_KEYS & set(entry):
            raise NetworkServerNotBuilt('network MCP servers are not built; only a local stdio command can be named')
        if set(entry) - SERVER_KEYS or not {'command', 'tools'} <= set(entry):
            raise McpPlanError('a server entry is {command, args?, env?, tools}')
        cmd, args, env = entry['command'], entry.get('args', []), entry.get('env', {})
        if not isinstance(cmd, str) or not cmd or '\n' in cmd or not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise McpPlanError('command is text and args is a list of text')
        if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            raise McpPlanError('env is a mapping of text to text')
        if any(SECRETISH.search(k) for k in env):
            raise McpPlanError('no credential may be passed to an MCP server through the plan')
        tools = entry['tools']
        if not isinstance(tools, list) or not tools:
            raise McpPlanError('each extra server pins the tools it may offer')
        pinned = [_tool(t) for t in tools]
        if len({t['name'] for t in pinned}) != len(pinned):
            raise McpPlanError('duplicate pinned tool name')
        out[name] = {'command': cmd, 'args': list(args), 'env': dict(env), 'tools': pinned}
    return out


def mcp_json_servers(world_command, world_args, world_env, extra, bare_entry):
    """The `mcpServers` mapping the runner writes: the world server, then the validated extras. `bare_entry` is the exposure
    setting every server shares."""
    servers = {WORLD_SERVER: {'command': world_command, 'args': list(world_args), **bare_entry}}
    if world_env:
        servers[WORLD_SERVER]['env'] = dict(world_env)
    for name, e in validate_extra_servers(extra).items():
        servers[name] = {'command': e['command'], 'args': list(e['args']), **bare_entry}
        if e['env']:
            servers[name]['env'] = dict(e['env'])
    return servers


def config_part(extra):
    """Machine-independent facts for the configuration hash: server names and their pinned tool names, descriptions and
    schemas. Commands and paths are left out (they differ by machine); the pinned tools are what the model sees."""
    return [{'name': n, 'tools': e['tools']} for n, e in sorted(validate_extra_servers(extra).items())]


def check_live_tools(pinned, live):
    """Compare the tools a server actually lists with its pin. Returns a list of problems, empty when they match exactly."""
    problems = []
    try:
        want = {t['name']: t for t in pinned}
        got = {t.get('name'): t for t in live}
    except (TypeError, AttributeError):
        return ['the live tool list is not a list of tools']
    for n in sorted(set(got) - set(want), key=str):
        problems.append('unpinned tool offered: %s' % (n,))
    for n in sorted(set(want) - set(got)):
        problems.append('pinned tool missing: %s' % n)
    for n in set(want) & set(got):
        if got[n].get('description') != want[n]['description'] or got[n].get('inputSchema') != want[n]['inputSchema']:
            problems.append('tool changed: %s' % n)
    return problems


def dumps(extra):
    return json.dumps(validate_extra_servers(extra), sort_keys=True)


def expected_request_tools(world_tools, extra):
    """What the model may be offered, by the name Pi gives each tool (`mcp__<server>__<tool>`): the pinned world tools and
    the pinned tools of the plan's extra servers, each as (description, input schema)."""
    out = {}
    for t in world_tools:
        out['mcp__%s__%s' % (WORLD_SERVER, t['name'])] = (t['description'], t['inputSchema'])
    for server, entry in (extra or {}).items():
        for t in entry['tools']:
            out['mcp__%s__%s' % (server, t['name'])] = (t['description'], t['inputSchema'])
    return out


def request_tool_problems(expected, tools):
    """Compare the `tools` of one model request with the pinned set. Returns the problems; empty means the request may go."""
    if not isinstance(tools, list):
        return ['tools is not a list']
    seen, problems = set(), []
    for t in tools:
        fn = t.get('function') if isinstance(t, dict) else None
        name = fn.get('name') if isinstance(fn, dict) else None
        if not isinstance(name, str):
            problems.append('a tool has no name')
            continue
        seen.add(name)
        if name not in expected:
            problems.append('unpinned tool offered: %s' % name)
        elif (fn.get('description'), fn.get('parameters')) != expected[name]:
            problems.append('pinned tool changed: %s' % name)
    problems += ['pinned tool missing: %s' % n for n in sorted(set(expected) - seen)]
    return problems
