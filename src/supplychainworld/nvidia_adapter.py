"""The NVIDIA API catalog as a model route, beside the OpenRouter and Sarvam ones (issue #135). Off by default: only a plan that names a model of
`NVIDIA_MODELS` can reach it, and only through the model shim and the live transport (the one place a request leaves the machine).

The route is the owner's trial key on `integrate.api.nvidia.com` (OpenAI-style chat completions). It is not billed per token, so nothing is
priced here and no INR is counted; the USD ceiling stays 0 as for OpenRouter: a reply that reports a non-zero cost stops the provider.
Only two models may be named, by exact id. The trial terms (the NVIDIA trial terms of service, linked from the owner's account page; no plan file or document of ours names this route yet) allow internal testing only, bar distributing
the models' output (4.2) and let NVIDIA use inputs to improve its models (3.3): so nothing sealed is ever sent (the harness sends only the
agent's own view, which the context builder already scans), and committed records hold counts and verdicts only, never a prompt or a reply.
A 5xx (an HTTP 502 was seen) is retried by `llm_adapter.chat_request`, which this config feeds. The model ids are a different host and a
different build from the OpenRouter routes of the same families, so every record names the route.
"""
from . import llm_adapter as la

ENDPOINT = 'https://integrate.api.nvidia.com/v1/chat/completions'
CREDENTIAL_ENV = 'NVIDIA_API_KEY'
NVIDIA_MODELS = ('nvidia/nemotron-3-ultra-550b-a55b', 'qwen/qwen4-35b-a3b')
ROUTE = 'nvidia-api-catalog-trial'


class NvidiaModelNotAllowed(la.ModelNotAllowedError):
    error_class = 'model_not_allowed'


class NvidiaConfig(la.AdapterConfig):
    """An `AdapterConfig` for an exact NVIDIA model id. The OpenRouter free-id rule does not apply (these ids carry no `:free`); this one
    does: the id must be one of `NVIDIA_MODELS`, exactly, and the endpoint is fixed."""

    def __init__(self, model, **kw):
        if type(model) is not str or model not in NVIDIA_MODELS:
            raise NvidiaModelNotAllowed('model id %r refused: only %s may use the NVIDIA route' % (model, ', '.join(NVIDIA_MODELS)))
        if kw.get('endpoint', ENDPOINT) != ENDPOINT:
            raise NvidiaModelNotAllowed('the NVIDIA route has one fixed endpoint')
        kw['endpoint'] = ENDPOINT
        kw['pricing'] = {'prompt': '0', 'completion': '0'}       # the trial key is not billed per token; a reported cost still stops the run
        super().__init__(model, **kw)
        self.free_basis = 'nvidia_trial_key'
        self.route = ROUTE
