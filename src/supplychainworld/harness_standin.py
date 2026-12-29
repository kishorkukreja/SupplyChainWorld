"""A stand-in model server for harness tests (stage 1, issue #57). Standard library only.

It speaks the OpenAI chat-completions protocol on 127.0.0.1 and answers from a fixed script, so Pi can be driven end to
end with no real model, no key and no network beyond this machine. It records every request it receives, so a test can
assert what Pi sent (system prompt, tool list, how many calls). It is a test double at the network edge, not a model:
nothing it does says anything about model ability.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_ID = 'standin-1'


def tool_step(name, arguments, call_id=None):
    return {'tool_call': {'name': name, 'arguments': arguments, 'id': call_id}}


def text_step(text):
    return {'text': text}


class StandinServer:
    """Serves `script` (a list of steps, one per model request, in order). When the script runs out it answers with the
    text `exhausted`, so a runaway loop ends instead of hanging."""

    def __init__(self, script=(), policy=None):
        self.script = list(script)
        self.policy = policy            # optional callable(request_body) -> step; overrides the script
        self.requests = []
        self._lock = threading.Lock()
        self._cursor = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401 - silence the default stderr access log
                pass

            def do_GET(self):
                body = json.dumps({'object': 'list', 'data': [{'id': MODEL_ID, 'object': 'model'}]}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                try:
                    req = json.loads(raw)
                except ValueError:
                    self.send_response(400)
                    self.end_headers()
                    return
                step = owner._take(req, self.path)
                if req.get('stream'):
                    owner._send_stream(self, step, req)
                else:
                    owner._send_json(self, step)

        self._httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    # ---- lifecycle
    @property
    def base_url(self):
        return 'http://127.0.0.1:%d/v1' % self._httpd.server_address[1]

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._httpd.shutdown()
        self._httpd.server_close()

    # ---- internals
    def _take(self, req, path):
        with self._lock:
            self.requests.append({'path': path, 'body': req})
            if self.policy is not None:
                step = self.policy(req)
            else:
                step = self.script[self._cursor] if self._cursor < len(self.script) else text_step('exhausted')
            self._cursor += 1
            return step

    @staticmethod
    def _message(step, index):
        if 'tool_call' in step:
            tc = step['tool_call']
            call = {'id': tc.get('id') or 'call_%d' % index, 'type': 'function',
                    'function': {'name': tc['name'], 'arguments': json.dumps(tc['arguments'])}}
            return {'role': 'assistant', 'content': None, 'tool_calls': [call]}, 'tool_calls'
        return {'role': 'assistant', 'content': step['text']}, 'stop'

    def _send_json(self, h, step):
        message, finish = self._message(step, self._cursor)
        body = json.dumps({'id': 'cmpl-%d' % self._cursor, 'object': 'chat.completion', 'model': MODEL_ID,
                           'choices': [{'index': 0, 'message': message, 'finish_reason': finish}],
                           'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}).encode()
        h.send_response(200)
        h.send_header('Content-Type', 'application/json')
        h.send_header('Content-Length', str(len(body)))
        h.end_headers()
        h.wfile.write(body)

    def _send_stream(self, h, step, req):
        message, finish = self._message(step, self._cursor)
        base = {'id': 'cmpl-%d' % self._cursor, 'object': 'chat.completion.chunk', 'model': MODEL_ID}
        delta = {'role': 'assistant'}
        if message.get('tool_calls'):
            tc = message['tool_calls'][0]
            delta['tool_calls'] = [{'index': 0, 'id': tc['id'], 'type': 'function', 'function': tc['function']}]
        else:
            delta['content'] = message['content']
        chunks = [dict(base, choices=[{'index': 0, 'delta': delta, 'finish_reason': None}]),
                  dict(base, choices=[{'index': 0, 'delta': {}, 'finish_reason': finish}])]
        if (req.get('stream_options') or {}).get('include_usage'):
            chunks.append(dict(base, choices=[], usage={'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}))
        h.send_response(200)
        h.send_header('Content-Type', 'text/event-stream')
        h.send_header('Cache-Control', 'no-cache')
        h.end_headers()
        for c in chunks:
            h.wfile.write(('data: %s\n\n' % json.dumps(c)).encode())
        h.wfile.write(b'data: [DONE]\n\n')
        h.wfile.flush()


NO_RESULT = 'No result provided'    # what stock Pi puts in the conversation for a tool call that never got a result


def _text_of(content):
    if isinstance(content, list):
        return ''.join(p.get('text', '') for p in content if isinstance(p, dict))
    return content or ''


def planned_calls_policy(plan, final_text='done'):
    """A stateless policy for resume tests: `plan` is a list of (call_id, tool_name, arguments). The next call is the
    first planned call that has no real tool result in the conversation yet (a result of "No result provided" counts as
    none, like a careful model that asks again); when all have results, a final text. Because it reads only the
    conversation, a restarted Pi that repeats or skips a model request still gets a sensible answer."""
    def policy(req):
        tools = [m for m in req.get('messages', []) if m.get('role') == 'tool']
        for call_id, name, arguments in plan:
            mine = [m for m in tools if str(m.get('tool_call_id', '')).split('-r')[0] == call_id]
            if not any(_text_of(m.get('content')).strip() != NO_RESULT for m in mine):
                return tool_step(name, arguments, call_id if not mine else '%s-r%d' % (call_id, len(mine)))
        return text_step(final_text)
    return policy
