"""Langfuse tracing for recorded S01 episodes, version 2, beside `tracing.py` (frozen and hashed; not edited). OFF by default.

Same behaviour as `tracing.py`, in every respect but two, so that Langfuse can be filtered by model:

* the trace carries the tag `model:<id>`, and
* the trace name is `run-s01-episode-<id>` (version 1 used `run-s01-episode` for every model).

Everything else is the version 1 code, called as is: the trace shape (one agent observation, a generation and a tool observation per
step, checker results as separate scores), the deterministic trace id (so the same recorded run exported twice is one trace, and the id
is the same one version 1 would give), the sanitising of strings, the refusal to send a plan that contains a private string, and the
rule that `trace_episode` never raises. The plan is built by `tracing.build_trace_plan` and only the name, the tag, the schema label
and (optionally) the wording of one score comment are changed afterwards; the new strings pass through the same `sanitize` and the
same private-string check.

Safety is unchanged: tracing is on only when SCW_LANGFUSE=1 and the Langfuse keys and host are set in the environment; this module
never reads, prints or stores a key value; only the agent-visible record is used (`raw['world']` is never read); a failure in tracing
costs nothing. A model id is data from the roster, but it is still treated as untrusted text: it is cut to ASCII, limited in length
and sanitised before it is used as a tag or a name. Nothing here claims model ability. Business numbers in scores are PROVISIONAL,
needs practitioner value.
"""
import copy
import json

from . import tracing as t1

PLAN_SCHEMA = 'scw-trace-plan-2'
NAME_PREFIX = t1.ROOT_NAME + '-'
TAG_PREFIX = 'model:'
MAX_MODEL_CHARS = 120
DEFAULT_CHECKER_LABEL = 'independent v0.6 checker'     # the version 1 wording, kept so the default behaviour is identical

# re-exported unchanged
ENABLE_ENV, REQUIRED_ENV = t1.ENABLE_ENV, t1.REQUIRED_ENV
TraceLeakError, TracingUnavailable = t1.TraceLeakError, t1.TracingUnavailable
sanitize, trace_id_for, tracing_client, export_plan = t1.sanitize, t1.trace_id_for, t1.tracing_client, t1.export_plan


def _model_text(model):
    """The model id as safe, short ASCII text (secret-looking strings are replaced like everywhere else in a trace)."""
    return t1.sanitize(t1._ascii(model if isinstance(model, str) else repr(model), MAX_MODEL_CHARS))


def trace_name(model):
    return NAME_PREFIX + _model_text(model)


def model_tag(model):
    return TAG_PREFIX + _model_text(model)


def build_trace_plan(raw, grade, *, run_label='', environment='development', private_strings=(), checker_label=None):
    """The version 1 plan with the model tag and the model name in the trace name. Raises TraceLeakError as version 1 does."""
    plan = copy.deepcopy(t1.build_trace_plan(raw, grade, run_label=run_label, environment=environment,
                                             private_strings=private_strings))
    model = raw['model']
    plan['schema'] = PLAN_SCHEMA
    plan['root']['name'] = trace_name(model)
    plan['tags'] = list(plan['tags']) + [model_tag(model)]
    if checker_label is not None:
        label = t1.sanitize(t1._ascii(checker_label, 120))
        for s in plan['scores']:
            if s['name'] == 'verifier_feasible':
                s['comment'] = label
    text = json.dumps([plan['root']['name'], plan['tags'], plan['scores']])   # the new strings get the same private-string check
    for n, s in enumerate(private_strings):
        if s and s in text:
            raise TraceLeakError('private string #%d would be sent' % n)
    return plan


def trace_episode(raw, grade, client, *, run_label='', private_strings=(), propagate=None, checker_label=None):
    """Export one episode if tracing is on. Never raises: a Langfuse problem must not cost a finished run."""
    if client is None:
        return {'exported': False, 'reason': 'tracing off'}
    try:
        plan = build_trace_plan(raw, grade, run_label=run_label, private_strings=private_strings, checker_label=checker_label)
        return {'exported': True, 'trace_id': export_plan(plan, client, propagate=propagate)}
    except Exception as exc:  # noqa: BLE001 - only the class name is kept, a message could carry request data
        return {'exported': False, 'reason': 'error', 'error_class': type(exc).__name__}
