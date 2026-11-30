"""Shared helpers for the eval19-5 tests: mocked model transports that read the v0.7 changes-only messages, and a plan whose queue is
cut down for speed. No network, no key. The mock reads ONLY what a model is sent (system prompt, base view, deltas)."""
import json

from supplychainworld.agent_runner_v5 import scripted_policy_v5
from supplychainworld.agent_runner_v7 import VIEW_KEYS, apply_observation

KEY = 'sk-TESTKEY-0123456789abcdef'
MODEL = 'test/mock-model:free'


def reply(tool, args, usage=(100, 10), finish='tool_calls'):
    msg = {'role': 'assistant', 'content': None,
           'tool_calls': [{'id': 'c1', 'type': 'function', 'function': {'name': tool, 'arguments': json.dumps(args)}}]}
    body = {'choices': [{'message': msg, 'finish_reason': finish}],
            'usage': {'prompt_tokens': usage[0], 'completion_tokens': usage[1], 'total_tokens': sum(usage)}}
    return 200, {}, json.dumps(body).encode()


def cut_reply(max_tokens, content=''):
    body = {'choices': [{'message': {'role': 'assistant', 'content': content}, 'finish_reason': 'length'}],
            'usage': {'prompt_tokens': 100, 'completion_tokens': max_tokens, 'total_tokens': 100 + max_tokens}}
    return 200, {}, json.dumps(body).encode()


def view_from_messages(msgs):
    """The complete view a model that tracks changes holds, rebuilt from one request: the base view, then every delta."""
    base = json.loads(msgs[1]['content'].split(': ', 1)[1])['observation']
    view = {k: base[k] for k in VIEW_KEYS}
    step = base['step']
    for m in msgs[2:]:
        if m['role'] != 'tool':
            continue
        d = json.loads(m['content'])
        d.pop('read_state_result', None)
        view = apply_observation(view, d)
        step = d['step']
    return view, step


class PolicyModelV5:
    """A fake model that plays a declared scripted policy from the changes-only messages it is sent. It never reads anything but the
    request body. One policy instance per episode: a new episode is recognised by a request at step 0 after a later step."""

    def __init__(self, policy='combo_on_alert', fail_zero=True):
        self.policy, self.agents, self.last_step, self.cache, self.bodies = policy, {}, {}, {}, []
        self.fail_zero = fail_zero

    def __call__(self, request):
        text = request['body'].decode()
        self.bodies.append(text)
        body = json.loads(text)
        model = body['model']
        view, step = view_from_messages(body['messages'])
        if step == 0 and self.last_step.get(model, 0) > 0 or model not in self.agents:
            self.agents[model] = scripted_policy_v5(self.policy)
            self.cache[model] = {}
        self.last_step[model] = step
        if step not in self.cache[model]:
            call = self.agents[model]({'state': view['state'], 'rules': view['rules'], 'clock': view['clock'],
                                       'last_outcome': view['last_outcome']})
            if call['tool'] == 'release_production' and call['arguments']['quantity'] < 1 and self.fail_zero:
                call = {'tool': 'advance_day', 'arguments': {}}
            self.cache[model][step] = call
        call = self.cache[model][step]
        return reply(call['tool'], call['arguments'])


def constant(status, body=b''):
    return lambda request: (status, {}, body)
