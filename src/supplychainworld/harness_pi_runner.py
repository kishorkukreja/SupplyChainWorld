"""Drive stock Pi over `pi --mode rpc` from Python (stage 1, issue #57).

One `PiRpcSession` is one Pi process for one episode. It builds a private agent directory (models.json, settings.json,
mcp.json) and a neutral working directory, starts Pi with the Pi bare flags from `harness_config`, sends prompts as JSON
lines and collects the events. Pi never gets a real key: the provider is a local OpenAI-compatible endpoint (the model
shim of issue #102, or in tests the stand-in server) with a dummy key.

The run record is written by the Python side. The independent checker and replay read the world's own record, never
Pi's transcript; what this module keeps from Pi (events, the system prompt Pi sent) is for the harness's own audit.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import harness_config as hc
from . import harness_mcp

PROVIDER = 'shim'
DUMMY_KEY = 'dummy-key-not-a-secret'


def pi_binary():
    return str(hc.PI_DIR / 'node_modules' / '.bin' / 'pi')


def node_version():
    return subprocess.run(['node', '--version'], capture_output=True, text=True, check=True).stdout.strip()


def write_agent_dir(agent_dir, *, base_url, model_id, mcp_command, mcp_args, mcp_env=None, api_key=DUMMY_KEY, extra_mcp=None, max_tokens=4096):
    """Create the files Pi reads from its agent directory. Returns nothing; all content is derived from the config."""
    agent_dir = Path(agent_dir)
    agent_dir.mkdir(parents=True, exist_ok=True)
    models = {'providers': {PROVIDER: {'baseUrl': base_url, 'api': 'openai-completions', 'apiKey': api_key,
                                       'models': [{'id': model_id, 'name': model_id, 'reasoning': False,
                                                   'input': ['text'], 'contextWindow': 128000, 'maxTokens': max_tokens,
                                                   'cost': {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0}}]}}}
    settings = dict(hc.BARE_SETTINGS, defaultProvider=PROVIDER, defaultModel=model_id)
    servers = harness_mcp.mcp_json_servers(mcp_command, mcp_args, mcp_env, extra_mcp, hc.bare_mcp_entry())
    agent_dir.chmod(0o700)
    (agent_dir / 'models.json').write_text(json.dumps(models, indent=2))
    (agent_dir / 'models.json').chmod(0o600)        # it holds the per-run key
    (agent_dir / 'settings.json').write_text(json.dumps(settings, indent=2))
    (agent_dir / 'mcp.json').write_text(json.dumps({'mcpServers': servers}, indent=2))


def child_env(environ):
    """The environment Pi's process gets: an allowlist of the plain variables a node program needs (paths, locale, terminal, temp dir).
    Everything else, proxies and anything that looks like a credential included, is left out. The real keys live only in the model shim."""
    plain = ('PATH', 'HOME', 'USER', 'LOGNAME', 'SHELL', 'LANG', 'LANGUAGE', 'TERM', 'TMPDIR', 'TZ', 'PWD', 'LD_LIBRARY_PATH', 'NODE_PATH')
    return {k: v for k, v in environ.items() if k in plain or k.startswith('LC_') or k.startswith('XDG_')}


class PiError(RuntimeError):
    pass


class PiRpcSession:
    """A Pi RPC process. Use as a context manager; `prompt()` runs one prompt to the end and returns its events."""

    def __init__(self, *, base_url, model_id, workdir=None, mcp_command=None, mcp_args=(), mcp_env=None,
                 session_dir=None, resume=False, switches=None, timeout=60, extra_env=None,
                 api_key=DUMMY_KEY, extra_mcp=None, guard=None, system_suffix='', max_tokens=4096, stop_when=None):
        hc.validate_switches(switches)
        hc.check_server_args(switches, mcp_args)
        hc.check_checked_server_args(switches, mcp_args)
        self.config = hc.build_config(switches, extra_mcp=extra_mcp)
        self.config_hash = hc.config_hash(self.config)
        self.extra_mcp = harness_mcp.validate_extra_servers(extra_mcp) if extra_mcp else {}
        self.guard = guard                  # the ShimServer that checks every model request's tool list, if any
        self.timeout = timeout
        self._own = workdir is None
        self.root = Path(workdir or tempfile.mkdtemp(prefix='scw-pi-'))
        self.agent_dir = self.root / 'agent'
        self.cwd = self.root / 'cwd'
        self.session_dir = Path(session_dir) if session_dir else self.root / 'sessions'
        self.cwd.mkdir(parents=True, exist_ok=True)
        self.session_dir.mkdir(parents=True, exist_ok=True)
        write_agent_dir(self.agent_dir, base_url=base_url, model_id=model_id,
                        mcp_command=mcp_command or sys.executable, mcp_args=mcp_args, mcp_env=mcp_env, api_key=api_key, extra_mcp=extra_mcp, max_tokens=max_tokens)
        prompt, _ = hc.load_bare_inputs(hc.validate_switches(switches)['tool_set'])
        self.system_prompt = prompt + (system_suffix or '')    # the suffix is part of a profile's configuration hash (harness_manager.STEPWISE_TEMPLATES)
        self.max_tokens = max_tokens
        self.stop_when = stop_when          # optional: called with the events of the running prompt; True ends the prompt at once (the world says the game is over)
        self.stopped_early = []             # one reason per prompt that was ended by stop_when
        self.resume = resume
        self.extra_env = dict(extra_env or {})
        self.events, self._pending, self._proc = [], {}, None
        self._cv = threading.Condition()
        self._next_id = 0
        self.stderr_lines = []

    def expected_request_tools(self):
        """The tool set a ShimServer must be given (`expected_tools=`) so that a tool list that stops matching the pins
        stops the run before the model sees it."""
        return harness_mcp.expected_request_tools(self.config['tools'], self.extra_mcp)

    # ---- process
    def command_line(self):
        cmd = [pi_binary(), *self.config['flags'], '--system-prompt', self.system_prompt,
               '--agent-dir', str(self.agent_dir), '--session-dir', str(self.session_dir),
               '--provider', PROVIDER, '--model', self.model_id_for_flag()]
        if self.resume:
            cmd.append('--continue')
        return cmd

    def model_id_for_flag(self):
        return json.loads((self.agent_dir / 'models.json').read_text())['providers'][PROVIDER]['models'][0]['id']

    def __enter__(self):
        env = child_env(os.environ)
        env['PI_OFFLINE'] = '1'
        env['NO_PROXY'] = '127.0.0.1,localhost'
        env.update(self.extra_env)
        self._proc = subprocess.Popen(self.command_line(), cwd=self.cwd, env=env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.close()
        if self._own:
            shutil.rmtree(self.root, ignore_errors=True)

    def close(self, grace=10):
        p = self._proc
        if p is None or p.poll() is not None:
            return
        try:
            p.stdin.close()
            p.wait(timeout=grace)
        except Exception:  # noqa: BLE001 - best effort, then force
            p.kill()
            p.wait()

    def kill(self):
        """Hard-kill Pi (SIGKILL), as the kill test does."""
        self._proc.kill()
        self._proc.wait()

    # ---- protocol
    def _read_stdout(self):
        for raw in self._proc.stdout:
            try:
                rec = json.loads(raw.decode('utf-8').rstrip('\r\n'))
            except ValueError:
                continue
            with self._cv:
                if rec.get('type') == 'response' and rec.get('id') in self._pending:
                    self._pending[rec['id']] = rec
                else:
                    self.events.append(rec)
                self._cv.notify_all()
        with self._cv:
            self._cv.notify_all()

    def _read_stderr(self):
        for raw in self._proc.stderr:
            self.stderr_lines.append(raw.decode('utf-8', 'replace').rstrip())

    def send(self, command):
        with self._cv:
            self._next_id += 1
            cid = 'c%d' % self._next_id
            self._pending[cid] = None
        self._proc.stdin.write((json.dumps(dict(command, id=cid)) + '\n').encode('utf-8'))
        self._proc.stdin.flush()
        return cid

    def _wait(self, predicate, what):
        deadline = time.monotonic() + self.timeout
        with self._cv:
            while not predicate():
                left = deadline - time.monotonic()
                if left <= 0 or self._proc.poll() is not None and not predicate():
                    if left > 0 and self._proc.poll() is not None:
                        # the process ended; give the reader one moment to drain
                        self._cv.wait(0.2)
                        if predicate():
                            break
                    raise PiError('timed out or Pi exited while waiting for %s; stderr: %s' % (what, ' | '.join(self.stderr_lines[-5:])))
                self._cv.wait(min(left, 0.5))

    def command(self, command):
        cid = self.send(command)
        self._wait(lambda: self._pending.get(cid) is not None, command.get('type'))
        rec = self._pending.pop(cid)
        if not rec.get('success'):
            raise PiError('%s failed: %s' % (command.get('type'), rec.get('error')))
        return rec.get('data')

    def prompt(self, message):
        """Send one prompt and wait until Pi has settled. Returns the events the prompt produced."""
        start = len(self.events)
        data = self.command({'type': 'prompt', 'message': message})
        if (data or {}).get('disposition') == 'handled':
            return self.events[start:]
        stopped = []

        def finished():
            ev = self.events[start:]
            if any(e.get('type') == 'agent_settled' for e in ev):
                return True
            if self.stop_when is not None and self.stop_when(ev):
                stopped.append(True)
                return True
            return False
        self._wait(finished, 'agent_settled')
        if stopped and not any(e.get('type') == 'agent_settled' for e in self.events[start:]):
            self.command({'type': 'abort'})         # Pi answers once the session is idle: no more requests are sent for this prompt
            self.stopped_early.append('the world reported the episode complete')
        return self.events[start:]

    # ---- the harness's own record of a session (not the evidence: the world's record is)
    def tool_calls(self):
        return [{'id': e.get('toolCallId'), 'name': e.get('toolName'), 'args': e.get('args')}
                for e in self.events if e.get('type') == 'tool_execution_start']

    def run_record(self):
        """What the harness keeps about this Pi session. Every run carries the config hash and the full config."""
        pi_version = subprocess.run([pi_binary(), '--version'], capture_output=True, text=True).stdout.strip()
        violations = list(getattr(self.guard, 'violations', []) or [])
        rec = {'schema': 'harness-run-1', 'config_hash': self.config_hash, 'config': self.config,
               'pi_version_reported': pi_version, 'node_version': node_version(),
               'tool_calls': self.tool_calls(), 'event_count': len(self.events),
               'tool_list_guard': self.guard is not None, 'valid': not violations}
        if violations:
            rec['invalid_reasons'] = violations
        return rec
