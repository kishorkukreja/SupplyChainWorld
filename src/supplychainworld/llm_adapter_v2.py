"""Length-aware model-call agent, version 2, beside `llm_adapter` and `sarvam_adapter` (both frozen and hashed; neither is edited).

Finding G1 of the six-model stress test: a reply that ended at the output cap (finish_reason "length") with empty text was classed as
`no_tool_call`, got the same nudge ("exactly one tool call") and, at temperature 0, was cut again. Ten episodes were lost that way.

What this adds, as a subclass and a mixin so nothing frozen changes:
* `LengthPolicy`: how a cut reply is handled. A cut reply is a reply with finish_reason "length", no tool call and empty text.
* The nudge for a cut reply says the reply was cut off and asks for a short single tool call.
* The retry after a cut reply asks for a larger output cap (base x growth per consecutive cut), never above a HARD ceiling.
* Cut replies have their OWN nudge budget (`max_length_nudges`), separate from the budget for prose replies (`max_nudges`).
  Both are bounded, so one decision costs at most 1 + max_length_nudges + max_nudges model calls, and `max_model_calls` still applies.
* When the cut budget runs out the stop reason is `truncated` (its own reason, not `no_tool_call`).

Spend safety, by construction and by test:
* The raised cap is sent as the request's own `max_tokens` (the frozen `chat_request` already takes it per call). `SarvamTransport`
  reserves its worst case from that field, so a raised cap is reserved at the raised price BEFORE the request leaves; if the
  reservation does not fit the INR cap, the request is refused and not sent.
* This module never builds a config. Configs still come from `llm_adapter.AdapterConfig` (OpenRouter: ids must end in ':free',
  or verified zero pricing) and `sarvam_adapter.SarvamConfig` (id must be in the price table), and the agent re-checks them.
* The ceiling is validated: it can never be below the base cap and never above `HARD_CEILING_TOKENS`.

No network call is made here. Nothing here claims model ability. All business numbers are PROVISIONAL, needs practitioner value.
"""
import copy
import json
import time

from . import eval19_v3 as ev3
from . import eval19_v4 as ev4
from . import llm_adapter as la
from . import sarvam_adapter as sa
from .eval19 import sha

SCHEMA = 'llm-adapter-2'
HARD_CEILING_TOKENS = 16384        # no policy may ask for more output than this in one call
DEFAULT_CEILING_TOKENS = 8192
MAX_GROWTH = 4
MAX_LENGTH_NUDGES = 3
LENGTH_NUDGE = ('Your last reply was cut off before it finished because it ran out of output space. '
                'Reply with a short single tool call and no prose. Decide now and call one tool.')
TRUNCATED = 'truncated'


class LengthPolicy:
    """How a cut reply is retried. All values are validated; a bad value raises ValueError."""

    def __init__(self, *, ceiling_tokens=DEFAULT_CEILING_TOKENS, growth=2, max_length_nudges=2):
        if type(ceiling_tokens) is not int or not 1 <= ceiling_tokens <= HARD_CEILING_TOKENS:
            raise ValueError('ceiling_tokens must be an integer from 1 to %d' % HARD_CEILING_TOKENS)
        if type(growth) is not int or not 1 <= growth <= MAX_GROWTH:
            raise ValueError('growth must be an integer from 1 to %d' % MAX_GROWTH)
        if type(max_length_nudges) is not int or not 0 <= max_length_nudges <= MAX_LENGTH_NUDGES:
            raise ValueError('max_length_nudges must be an integer from 0 to %d' % MAX_LENGTH_NUDGES)
        self.ceiling_tokens, self.growth, self.max_length_nudges = ceiling_tokens, growth, max_length_nudges

    def cap_for(self, base_cap, consecutive_cuts):
        """Output cap for the next call after `consecutive_cuts` cut replies in a row. Never below base, never above the ceiling,
        and never lowered below the base even if the ceiling is smaller than the base (then the base is kept, not raised)."""
        if type(base_cap) is not int or base_cap < 1:
            raise ValueError('base_cap must be a positive integer')
        if type(consecutive_cuts) is not int or consecutive_cuts < 0:
            raise ValueError('consecutive_cuts must be a non-negative integer')
        if self.ceiling_tokens <= base_cap:
            return base_cap
        raised = base_cap
        for _ in range(min(consecutive_cuts, 64)):
            raised = min(self.ceiling_tokens, raised * self.growth)
            if raised >= self.ceiling_tokens:
                break
        return raised

    def worst_case_calls_per_decision(self, max_nudges):
        """Upper bound on model calls spent on one decision: the first call plus every nudge of both kinds."""
        return 1 + self.max_length_nudges + max_nudges

    def as_dict(self):
        return {'ceiling_tokens': self.ceiling_tokens, 'growth': self.growth, 'max_length_nudges': self.max_length_nudges,
                'hard_ceiling_tokens': HARD_CEILING_TOKENS}


def text_is_empty(content):
    """True when a reply carries no text. Odd types (None, numbers, lists, dicts) are handled without raising."""
    if content is None:
        return True
    if isinstance(content, str):
        return not content.strip()
    if isinstance(content, (list, tuple, dict)):
        return len(content) == 0
    return False


def is_cut_reply(choice, msg):
    """A reply cut at the output cap with nothing usable: finish_reason 'length', no tool call, empty text."""
    tool_calls = msg.get('tool_calls') if isinstance(msg, dict) else None
    has_calls = isinstance(tool_calls, list) and bool(tool_calls)
    return (isinstance(choice, dict) and choice.get('finish_reason') == 'length' and not has_calls
            and text_is_empty(msg.get('content') if isinstance(msg, dict) else None))


def check_route_allowed(config):
    """Re-check the spend rules this module must never relax. Raises ModelNotAllowedError."""
    if isinstance(config, sa.SarvamConfig):
        if config.model not in sa.PRICES_INR_PER_M:
            raise sa.SarvamModelNotAllowed('model id %r is not in the Sarvam price table' % (config.model,))
        return 'sarvam'
    if not isinstance(config, la.AdapterConfig):
        raise la.ModelNotAllowedError('config must be an AdapterConfig or a SarvamConfig')
    if not (isinstance(config.model, str) and la.is_confirmed_free(config) and
            (config.model.endswith(':free') or config.free_basis == 'verified_zero_pricing')):
        raise la.ModelNotAllowedError('OpenRouter ids must end in :free (or have verified zero pricing): %r' % (config.model,))
    return 'openrouter'


class LengthAwareMixin:
    """Replaces the model-call step of `llm_adapter.LLMAgent` (same telemetry shape, same message building, same runner contract)."""

    def __init__(self, config, tool_definitions, *, length_policy=None, **kw):
        self.route = check_route_allowed(config)
        super().__init__(config, tool_definitions, **kw)
        self.length_policy = length_policy or LengthPolicy()
        self._cut_streak = 0
        self.truncated_replies = 0

    def _length_call(self, view):
        cfg, pol = self.config, self.length_policy
        if len(self.calls) >= cfg.max_model_calls:
            self.stop_reason = 'model_call_limit'
            return None
        cap = pol.cap_for(cfg.max_output_tokens, self._cut_streak)
        messages = self._messages(view)
        try:
            res = la.chat_request(cfg, messages, self.tools, transport=self._transport, api_key=self._api_key,
                                  sleep=self._sleep, clock=self._clock, max_tokens=cap)
        except la.AdapterError as exc:
            self.calls.append({'seq': len(self.calls) + 1, 'status': 'error', 'error_class': exc.error_class, 'usage': None,
                               'cost_usd': 'unknown', 'latency_ms': None, 'finish_reason': None, 'max_tokens': cap})
            self._fail(exc)
        body = res['body']
        usage = la.extract_usage(body)
        cost = la.call_cost(cfg.model, usage, la.is_confirmed_free(cfg))
        rec = {'seq': len(self.calls) + 1, 'status': 'ok', 'http_status': res['status'], 'http_requests': res['http_requests'],
               'retries': res['retries'], 'latency_ms': round(res['latency_ms'], 1),
               'total_latency_ms': round(res['total_latency_ms'], 1), 'usage': usage, 'cost_usd': cost,
               'finish_reason': None, 'max_tokens': cap,
               'returned_model': body.get('model') if isinstance(body.get('model'), str) else None}
        self.calls.append(rec)
        if cfg.max_context_tokens and usage and usage.get('prompt_tokens', 0) > cfg.max_context_tokens:
            self.stop_reason = 'context_limit_configured'
            return None
        choices = body.get('choices')
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) \
                or not isinstance(choices[0].get('message'), dict):
            rec['status'] = 'error'
            rec['error_class'] = 'malformed_response'
            self._fail(la.MalformedResponseError('response has no choices[0].message'))
        choice = choices[0]
        msg = choice['message']
        finish = choice.get('finish_reason')
        rec['finish_reason'] = finish if isinstance(finish, str) else None
        if msg.get('refusal') or finish == 'content_filter':
            rec['status'] = 'error'
            rec['error_class'] = 'refusal'
            self._fail(la.RefusalError('model refused or response was filtered'))
        tool_calls = msg.get('tool_calls')
        if not isinstance(tool_calls, list) or not tool_calls:
            content = msg.get('content')
            rec['text_chars'] = len(content) if isinstance(content, str) else 0
            if is_cut_reply(choice, msg):
                rec['status'] = TRUNCATED
                rec['note'] = 'output cut at max_tokens with no text'
                self.truncated_replies += 1
                if self._cut_streak >= pol.max_length_nudges:
                    self.stop_reason = TRUNCATED
                    self.failure = {'error_class': TRUNCATED, 'message': 'replies were cut off at the output cap after %d '
                                    'nudges and %d raised caps' % (self._cut_streak, self._cut_streak)}
                    return None
                self._cut_streak += 1
                self._nudge = LENGTH_NUDGE
                return la._RETRY
            rec['status'] = 'no_tool_call'
            if finish == 'length':
                rec['note'] = 'output truncated by max_tokens'
            if self._nudges >= cfg.max_nudges:
                self.stop_reason = 'no_tool_call'
                self.failure = {'error_class': 'no_tool_call', 'message': 'model did not call a tool after nudges'}
                return None
            self._nudges += 1
            self._nudge = 'Reply with exactly one tool call and no prose.'
            return la._RETRY
        self._nudge = None
        self._nudges = 0
        self._cut_streak = 0
        first = tool_calls[0] if isinstance(tool_calls[0], dict) else {}
        fn = first.get('function') if isinstance(first.get('function'), dict) else {}
        name, raw_args = fn.get('name'), fn.get('arguments', '')
        call_id = first.get('id') if isinstance(first.get('id'), str) and first.get('id') else f'call_{len(self.calls)}'
        rec['tool_calls_returned'] = len(tool_calls)
        rec['tool'] = name if isinstance(name, str) else None
        assistant = {'role': 'assistant', 'content': None, 'tool_calls': [
            {'id': call_id, 'type': 'function', 'function': {'name': name if isinstance(name, str) else '',
                                                             'arguments': raw_args if isinstance(raw_args, str) else json.dumps(raw_args)}}]}
        self._pending = {'assistant': assistant, 'id': call_id}
        if isinstance(raw_args, dict):
            args = raw_args
        elif isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except ValueError:
                args = la.redact_text(raw_args[:200], (self._api_key,))
                rec['malformed_arguments'] = True
        else:
            args = {}
            rec['malformed_arguments'] = True
        return {'tool': name, 'arguments': args}

    def telemetry(self):
        out = la.summarize_telemetry(self)
        out['adapter_schema'] = SCHEMA
        out['length_policy'] = self.length_policy.as_dict()
        out['truncated_replies'] = self.truncated_replies
        out['max_tokens_by_call'] = [c.get('max_tokens') for c in self.calls]
        return out


class LengthAwareAgent(LengthAwareMixin, la.LLMAgent):
    """The plain adapter agent with the length-aware call step."""

    def _one_model_call(self, view):
        return self._length_call(view)


def _repackage_action_id(call):
    """The same step `eval19_v3.LLMAgentV6` applies: an action_id inside commit_recovery arguments becomes the call's own."""
    if isinstance(call, dict) and call.get('tool') == 'commit_recovery' and isinstance(call.get('arguments'), dict) \
            and 'action_id' in call['arguments']:
        args = dict(call['arguments'])
        return {'tool': call['tool'], 'arguments': args, 'action_id': args.pop('action_id')} | {'arguments': args}
    return call


class LengthAwareAgentV6(LengthAwareMixin, ev3.LLMAgentV6):
    """S01 v0.6 agent (eval19-3 prompt and tools) with the length-aware call step."""

    def _one_model_call(self, view):
        return _repackage_action_id(self._length_call(view))


class LengthAwareAgentV7(LengthAwareMixin, ev4.LLMAgentV7):
    """S01 v0.6 agent with the eval19-4 text layer (final-day clarity) and the length-aware call step."""

    def _one_model_call(self, view):
        return _repackage_action_id(self._length_call(view))


def _stamp(agent, extra=None):
    m = dict(agent.manifest)
    m.pop('manifest_sha256', None)
    m['length_policy'] = dict(agent.length_policy.as_dict(), schema=SCHEMA, nudge_text=LENGTH_NUDGE, stop_reason_for_cut=TRUNCATED)
    if extra:
        m.update(extra)
    m['manifest_sha256'] = sha(m)
    agent.manifest = m


def run_s01_episode(fixture, model, transport, *, provider='openrouter', cap_inr=sa.CAP_INR, length_policy=None,
                    text_layer='v7', config_over=None, api_key='proxy-injected', sleep=time.sleep, clock=time.monotonic):
    """One S01 v0.6 episode through the real runner with the length-aware agent. Same raw private record as `eval19_v3`.

    `provider` is 'openrouter' (config from `llm_adapter`, ':free' ids only) or 'sarvam' (config from `sarvam_adapter`)."""
    from .agent_runner_v6 import ObservableRunnerV6
    from .dynamic_demo_v6 import factory
    if provider not in ('openrouter', 'sarvam'):
        raise ValueError('provider must be openrouter or sarvam')
    if text_layer not in ('v6', 'v7'):
        raise ValueError('text_layer must be v6 or v7')
    sink = []
    runner = ObservableRunnerV6(factory(fixture, sink)())
    horizon = fixture['horizon_days']
    prompt = ev4.S01_SYSTEM_PROMPT_V4 if text_layer == 'v7' else ev3.S01_SYSTEM_PROMPT_V3
    if provider == 'sarvam':
        cfg = sa.s01_config(model, horizon, cap_inr=cap_inr, **{'system_prompt': prompt, **(config_over or {})})
    else:
        cfg = ev3.s01_config(model, horizon, **{'system_prompt': prompt, **(config_over or {})})
    runner._world.reset()
    cls = LengthAwareAgentV7 if text_layer == 'v7' else LengthAwareAgentV6
    agent = cls(cfg, runner.tool_definitions(), transport=transport, api_key=api_key, sleep=sleep, clock=clock,
                length_policy=length_policy)
    _stamp(agent, sa.agent_manifest_fields(cfg) if provider == 'sarvam' else None)
    transcript = runner.run(agent, reset=False)
    return {'fixture_id': fixture['fixture_id'], 'model': model, 'manifest': agent.manifest,
            'transcript': la.redact(transcript, (api_key,)), 'telemetry': agent.telemetry(),
            'observed': copy.deepcopy(agent.observed), 'world': sink[0]}
