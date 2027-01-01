"""Named harness profiles (issue #60). A profile is a name for one complete set of switches, so a run, a plan and a container can say
"full_v1" and mean exactly the same thing.

* `pi_bare`: every switch off. This is the baseline. Its configuration hash is the one every earlier bare run and every committed run
  plan already carries, so nothing recorded changes.
* `full_v1`: the standard harness for new runs: the manager asks one decision at a time, a short plan is written at the start, the skill
  notes are shown, the four hooks check, repair and review actions (hooks_before, hooks_after, hooks_day_end, hooks_error), and the
  calculators are available. Each later part (memory, advice, solver tools) is added to this profile in its own change, once built and tested.

`full_v1` is on because Kish chose it, not because a test showed it helps: in the 2026-12-31 pilot (run f26a56d0a561, 42 runs) the plan arm
did worse than the manager alone on glm5.3-flash, 2 runs per arm cannot settle that, and the differences are descriptive only. Plain Pi stays
available by name so any claim that the parts help can still be checked against it.

A profile is data, built by `harness_manager.build_stage4_config` and `harness_config`; nothing here edits a file a committed plan hashes.
Everything numeric in a profile's decisions or skills is PROVISIONAL, needs practitioner value.
"""
from . import harness_advisor as hadv
from . import harness_config as hc
from . import harness_manager as hmg

DEFAULT_PROFILE = 'full_v1'
BASELINE_PROFILE = 'pi_bare'

PROFILES = {
    'pi_bare': {'switches': {}, 'decisions': None,
                'what': 'plain Pi, every switch off: the baseline, the same configuration hash as every earlier bare run'},
    'full_v1': {'switches': {'state_record': 'on', 'manager': 'on', 'plan': 'start_only', 'skills': 'on',
                             'hooks_before': 'on', 'repair_retries': '1', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on',
                             'domain_tools': 'calculators'},
                'decisions': 'decisions_s01.json',
                'what': 'manager, start plan, skill notes, the four hooks and the calculators, all on'},
    # The same two set-ups on the S01 v0.9 world (fixtures s09-*): tool_set v0.9, so advance_day takes days and the prompt says so.
    'pi_bare_v9': {'switches': {'tool_set': 'v0.9'}, 'decisions': None,
                   'what': 'plain Pi on the S01 v0.9 world, every other switch off: the baseline for v0.9'},
    'full_v1_v9': {'switches': {'tool_set': 'v0.9', 'state_record': 'on', 'manager': 'on', 'plan': 'start_only', 'skills': 'on',
                                'hooks_before': 'on', 'repair_retries': '1', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on',
                                'domain_tools': 'calculators'},
                   'decisions': 'decisions_s01.json',
                   'what': 'full_v1 on the S01 v0.9 world'},
    # full_v1_v9 plus the advisor: the model may ask a stronger one for advice whenever it chooses, inside the caps (decided 2026-12-31:
    # the stuck-only rule would have fired in about 1 to 3 percent of past episodes). The advisor model is a setting.
    'full_v2_v9': {'switches': {'tool_set': 'v0.9', 'state_record': 'on', 'manager': 'on', 'plan': 'start_only', 'skills': 'on',
                                'hooks_before': 'on', 'repair_retries': '1', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on',
                                'domain_tools': 'calculators', 'advisor': 'on_request'},
                   'advisor_model': hadv.DEFAULT_MODEL,
                   'decisions': 'decisions_s01.json',
                   'what': 'full_v1_v9 plus advice from a stronger model, on request'},
    # The final S01 profile: everything built is on. full_v2_v9 plus the what-if projection (calc_whatif), which replays the world's close
    # rules on the visible state and proposes nothing.
    'full_v3_v9': {'switches': {'tool_set': 'v0.9', 'state_record': 'on', 'manager': 'on', 'plan': 'start_only', 'skills': 'on',
                                'hooks_before': 'on', 'repair_retries': '1', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on',
                                'domain_tools': 'calculators_whatif', 'advisor': 'on_request'},
                   'advisor_model': hadv.DEFAULT_MODEL,
                   'decisions': 'decisions_s01.json',
                   'what': 'full_v2_v9 plus the what-if projection: every part built for S01, on'},
    # full_v3_v9 paced one decision at a time (issue #171): the plan is written and the manager asks BEFORE the game is played, not after it.
    # The 2026-12-31 benchmark (run 31475b9c972a) showed the models playing the whole game inside the first message, so the manager, the plan
    # and the advisor almost never acted. This is the profile to compare against pi_bare_v9 from now on; full_v3_v9 stays as it was run.
    'full_v4_v9': {'switches': {'tool_set': 'v0.9', 'state_record': 'on', 'manager': 'on', 'plan': 'start_only', 'skills': 'on',
                                'hooks_before': 'on', 'repair_retries': '1', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on',
                                'domain_tools': 'calculators_whatif', 'advisor': 'on_request', 'stepwise': 'on'},
                   'advisor_model': hadv.DEFAULT_MODEL,
                   'decisions': 'decisions_s01_v2.json',
                   'what': 'full_v3_v9 paced one decision at a time: plan first, manager and advice act during the game'},
    # The named variant: the same, but the advisor answers only while the agent is stuck.
    'full_v2_stuck_v9': {'switches': {'tool_set': 'v0.9', 'state_record': 'on', 'manager': 'on', 'plan': 'start_only', 'skills': 'on',
                                      'hooks_before': 'on', 'repair_retries': '1', 'hooks_after': 'on', 'hooks_day_end': 'on', 'hooks_error': 'on',
                                      'domain_tools': 'calculators', 'advisor': 'on_request_or_stuck'},
                         'advisor_model': hadv.DEFAULT_MODEL,
                         'decisions': 'decisions_s01.json',
                         'what': 'full_v2_v9 with the advisor answering only while stuck'},
}


class UnknownProfile(ValueError):
    pass


def names():
    return tuple(PROFILES)


def _spec(name):
    if name not in PROFILES:
        raise UnknownProfile('no profile named %r (known: %s)' % (name, ', '.join(PROFILES)))
    return PROFILES[name]


def switches_for(name):
    """Every switch of the profile at its setting: the profile's own, the defaults for the rest."""
    s4, base = hmg.validate_stage4(dict(_spec(name)['switches']))
    return dict(base, **s4)


def stage4_for(name):
    """The three stage 4 switches (manager, plan, skills) and the base switches the profile sets, split as `harness_manager` takes them."""
    return hmg.validate_stage4(dict(_spec(name)['switches']))


def decisions_path_for(name):
    d = _spec(name)['decisions']
    return hmg.MANAGER_DIR / d if d else None


def advisor_model_for(name, override=None):
    """The advisor model of a profile whose advisor is on (the setting; `override` replaces the profile's), else None."""
    spec = _spec(name)
    if spec['switches'].get('advisor', 'off') == 'off':
        return None
    return override or spec.get('advisor_model') or hadv.DEFAULT_MODEL


def advisor_config(name, override=None):
    """What the configuration hash must say about the advisor: mode, model, every cap and the pinned instruction text."""
    model = advisor_model_for(name, override)
    if model is None:
        return None
    return {'mode': _spec(name)['switches']['advisor'], 'model': model, 'default_model': hadv.DEFAULT_MODEL,
            'caps': {'per_day': hadv.MAX_PER_DAY, 'per_episode': hadv.MAX_PER_EPISODE, 'refusals_sent': hadv.MAX_REFUSALS_SENT, 'reason_chars': hadv.MAX_REASON_CHARS,
                     'advice_chars': hadv.MAX_ADVICE_CHARS, 'output_tokens': hadv.MAX_OUTPUT_TOKENS, 'view_chars': hadv.MAX_VIEW_CHARS},
            'stuck_rule': {'refused_today': hadv.REFUSED_TODAY_TO_BE_STUCK, 'same_refusal_repeats': hadv.REPEAT_REFUSAL_TO_BE_STUCK},
            'instruction_sha256': hc.sha256_text(hadv.INSTRUCTION), 'question_sha256': hc.sha256_text(hadv.QUESTION), 'wrap_sha256': hc.sha256_text(hadv.WRAP)}


def config_for(name, advisor_model=None):
    spec = _spec(name)
    config = hmg.build_stage4_config(dict(spec['switches']), decisions_path_for(name))
    adv = advisor_config(name, advisor_model)
    if adv is not None:
        config = dict(config, advisor=adv)
    return config


def config_hash_for(name, advisor_model=None):
    return hc.config_hash(config_for(name, advisor_model))


def world_server_args(name, fixture_id, out_dir, advisor_model=None):
    """How the world server is started for this profile: the plain S01 server when no stage 3 or hooks switch is on, otherwise the hooks or checked server."""
    _, base = stage4_for(name)
    if hc.hooked_needed(base):
        args = hc.hooked_server_args(base, fixture_id, out_dir)
        model = advisor_model_for(name, advisor_model)
        return args + ['--advisor-model', model] if model else args
    if base['hooks_before'] != 'off' or base['domain_tools'] != 'off':
        return hc.checked_server_args(base, fixture_id, out_dir)
    if base['tool_set'] == 'v0.9':
        return ['-m', hc.V9_SERVER_MODULE, '--fixture', fixture_id, '--dir', str(out_dir)]
    return ['-m', 'supplychainworld.world_mcp_v7', '--fixture', fixture_id, '--dir', str(out_dir)]      # the same server and arguments as every bare run


def describe(name):
    return {'profile': name, 'what': _spec(name)['what'], 'switches': switches_for(name), 'config_sha256': config_hash_for(name)}
