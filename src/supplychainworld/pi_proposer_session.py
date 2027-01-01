"""Stock Pi wired for the one-move rule (spec docs/harness-next-version-spec.md, 4.2 and 3.1).

`ProposerPiSession` is a `PiRpcSession` whose only world server is `world_mcp_proposer`: three read tools and `propose_move`. Its pinned tool list
(and so the configuration hash and the model-shim check) is that list, not the six-tool list of Pi bare, so a request that carries any play tool
stops the run before the model sees it. `PiModelPort` is the manager's `ModelPort` over that session: one call to `ask` is one turn, and the turn
ends at the first proposal (or at the request cap) by aborting the prompt, so the model cannot play on after proposing.

Network code stays out of `harness_*` modules, so this lives here. All limits are PROVISIONAL starting values, needs practitioner value.
"""
import sys
from pathlib import Path

from . import harness_config as hc
from . import harness_pi_runner as pr
from . import world_mcp_proposer as wp
from .v1_turn_loop import REQUESTS_PER_TURN, TurnReply

ARM = 'pi_proposer_v1'
HOLD_SECONDS = 30      # how long the server holds back the answer to propose_move; the manager aborts the turn at once, so this is only the fallback
SRC = str(Path(__file__).resolve().parents[1])


class ProposerPiSession(pr.PiRpcSession):
    def __init__(self, *, base_url, model_id, bridge_addr, bridge_token, **kw):
        env = {'PYTHONPATH': SRC, wp.HOLD_ENV: str(HOLD_SECONDS)}      # Pi's child environment is an allowlist, so the server's import path is given here
        env.update(kw.pop('mcp_env', None) or {})
        env.update({'SCW_BRIDGE_ADDR': bridge_addr, 'SCW_BRIDGE_TOKEN': bridge_token})
        super().__init__(base_url=base_url, model_id=model_id, mcp_command=sys.executable,
                         mcp_args=['-m', 'supplychainworld.world_mcp_proposer'], mcp_env=env, **kw)
        prompt = wp.system_prompt()
        self.system_prompt = prompt + (kw.get('system_suffix') or '')
        self.config = dict(self.config, arm=ARM, system_prompt_sha256=hc.sha256_text(prompt),
                           tools=[{'name': t['name'], 'description': t['description'], 'inputSchema': t['inputSchema']}
                                  for t in wp.proposer_tools()])
        self.config_hash = hc.config_hash(self.config)


def _assistant_messages(events):
    return [e['message'] for e in events if e.get('type') == 'message_end' and (e.get('message') or {}).get('role') == 'assistant']


class PiModelPort:
    """`ask(request) -> TurnReply` over a running `ProposerPiSession` and the bridge's `Inbox`."""

    def __init__(self, session, inbox):
        self.session, self.inbox = session, inbox
        self.session.stop_when = self._stop
        self.inbox.on_proposal = self._abort_now

    def _abort_now(self):
        """The proposal arrived: end the turn now, before Pi gets the tool's answer and sends another request. The answer is held back by the server meanwhile."""
        try:
            self.session.send({'type': 'abort'})
        except Exception:
            pass                # the stop check in `prompt` ends the turn within half a second in any case

    def _stop(self, events):
        return self.inbox.has_proposal() or len(_assistant_messages(events)) > REQUESTS_PER_TURN

    def ask(self, request):
        self.inbox.open_turn()
        events = self.session.prompt(request.prompt)
        got, args = self.inbox.take()
        # Pi closes a turn with an empty 'aborted' assistant message when the manager stops it at the proposal. It is not a model reply and is not counted.
        msgs = [m for m in _assistant_messages(events) if str(m.get('stopReason', '')) != 'aborted']
        cut = (not got) and bool(msgs) and str(msgs[-1].get('stopReason', '')) in ('length', 'max_tokens')
        return TurnReply(arguments=args if got else None, requests=max(len(msgs), 1), cut=cut)
