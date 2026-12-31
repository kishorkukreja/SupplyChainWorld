"""A plain-language story of one S01 run (issue #86, the S01.6 readable-record gap), built beside the other run records.

Input is the recorded run only: the runner transcript (v0.9 or any later one with the same keys) and, optionally, the
checker's report. Every sentence carries `data-source`, the path of the record field it was written from
(for example `attempts[2].events[0]`), so a reader or a test can walk from a sentence to its field. Nothing is
read from the scenario file, so no hidden scenario parameter can reach the page. Nothing in the record is changed.

All numbers are PROVISIONAL, needs practitioner value. A scripted or model run shown here is not a claim about model ability.
"""
import html

BANNER = ('ALL NUMBERS PROVISIONAL, needs practitioner value. Owner review only, not independent. '
          'This page is a reading aid made from the recorded run; the recorded run is the source of truth.')


def _money(n):
    return f'USD {n}'


def _call_sentence(a, path):
    tool, args, res = a['tool'], a.get('arguments') or {}, a.get('result') or {}
    if tool == 'commit_recovery':
        text = f"asked to buy {args.get('quantity')} units by {args.get('choice')}"
    elif tool == 'release_production':
        text = f"released {args.get('quantity')} units to production"
    elif tool == 'advance_day':
        n = res.get('days_advanced', 1) if a.get('accepted') else args.get('days', 1)
        text = f"closed {n} day{'s' if n != 1 else ''}"
    elif tool == 'read_state':
        text = f"read the plant state ({args.get('section', 'all')})"
    elif tool == 'read_recovery_offers':
        text = 'read the recovery offers'
    elif tool == 'read_scorecard':
        text = 'read the scorecard'
    else:
        text = f'called {tool}'
    return {'source': path, 'text': f'The agent {text}.'}


def _event_sentence(e, path):
    k, d, day = e['kind'], e.get('details') or {}, e['day']
    if not e.get('accepted', True):
        return None
    if k == 'receipt':
        return f"On day {day}, lot {d.get('lot')} ({d.get('source')}) of {d.get('quantity')} units arrived."
    if k == 'signal':
        return f"On day {day}, a possible-delay signal at level {d.get('level')} was shown."
    if k == 'notice':
        if d.get('kind') == 'delay_confirmed':
            return f"On day {day}, a firm notice said the primary lot moves from day {d.get('original_day')} to day {d.get('revised_day')}."
        return f"On day {day}, a firm notice said the primary lot is on time for day {d.get('promised_day')}."
    if k == 'day_close':
        pen = sum((d.get('penalties') or {}).values())
        canc = sum((d.get('cancelled') or {}).values())
        return (f"Day {day} closed: {d.get('produced')} units produced, {d.get('shipped')} shipped, "
                f"{_money(pen)} in penalties, {canc} units cancelled by the world's rule.")
    if k == 'episode_complete':
        return f'The episode ended after day {day}.'
    return None


def build_story(transcript, report=None):
    """The story as data: {'title', 'steps': [{seq, day, seen, sentences: [{source, text}]}], 'ending': [{source, text}]}."""
    steps = []
    for i, a in enumerate(transcript['attempts']):
        p = f'attempts[{i}]'
        view = a.get('view_before') or {}
        sentences = []
        clock = view.get('clock') or {}
        seen = clock.get('simulated_time')
        if seen:
            sentences.append({'source': f'{p}.view_before.clock.simulated_time', 'text': f'The agent was looking at {seen}.'})
        st = view.get('state') or {}
        if st.get('notices'):
            sentences.append({'source': f'{p}.view_before.state.notices[{len(st["notices"]) - 1}].text',
                              'text': f'A firm notice was visible: {st["notices"][-1]["text"]}.'})
        elif st.get('signals'):
            sentences.append({'source': f'{p}.view_before.state.signals[{len(st["signals"]) - 1}].level',
                              'text': f'A possible-delay signal was visible (level {st["signals"][-1]["level"]}).'})
        sentences.append(_call_sentence(a, p))
        if a.get('accepted'):
            sentences.append({'source': f'{p}.accepted', 'text': 'The world accepted it.'})
        else:
            sentences.append({'source': f'{p}.reason', 'text': f'The world refused it: {a.get("reason")}.'})
        for j, e in enumerate(a.get('events') or []):
            t = _event_sentence(e, f'{p}.events[{j}]')
            if t:
                sentences.append({'source': f'{p}.events[{j}]', 'text': t})
        steps.append({'seq': a['seq'], 'day': a['day'], 'tool': a['tool'], 'accepted': bool(a.get('accepted')), 'sentences': sentences})
    ending = [{'source': 'status', 'text': f'The run ended with status {transcript.get("status")}.'}]
    card = transcript.get('scorecard') or {}
    if card.get('cost'):
        c, s = card['cost'], card['service']
        ending.append({'source': 'scorecard.cost', 'text': (f"Net cost {_money(c['net_cost'])}: recovery spend {_money(c['recovery_spend'])}, "
                                                           f"penalties {_money(c['service_penalties'])}, salvage credit {_money(c['salvage_credit'])}.")})
        ending.append({'source': 'scorecard.service', 'text': (f"{s['on_time_units']} of {s['ordered_units']} ordered units were on time, "
                                                              f"{s['delivered_total']} were delivered and {s['cancelled_units']} were cancelled.")})
    if report is not None:
        v = report.violations
        ending.append({'source': 'checker.violations', 'text': ('The independent checker found no violations.' if not v else
                                                                f'The independent checker found {len(v)} violation(s): ' + ', '.join(sorted({x["code"] for x in v})) + '.')})
    return {'title': f'S01 run {transcript.get("scenario_id")}', 'steps': steps, 'ending': ending}


def render_story(story):
    """One self-contained HTML page (no script, no network)."""
    def sent(s):
        return f'<span class="s" data-source="{html.escape(s["source"])}">{html.escape(s["text"])}</span>'
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">',
           f'<title>{html.escape(story["title"])}</title>',
           '<style>body{font:15px/1.5 sans-serif;max-width:60em;margin:24px auto;padding:0 12px}.banner{background:#fff4d6;padding:8px}'
           'li.step{margin:10px 0;padding:6px 10px;border-left:4px solid #8aa}li.refused{border-color:#c44}.s{margin-right:6px}</style></head><body>',
           f'<h1>{html.escape(story["title"])}</h1><p id="banner" class="banner">{html.escape(BANNER)}</p><ol id="steps">']
    for st in story['steps']:
        cls = 'step' if st['accepted'] else 'step refused'
        out.append(f'<li class="{cls}" data-seq="{st["seq"]}" data-day="{st["day"]}" data-tool="{html.escape(str(st["tool"]))}" '
                   f'data-accepted="{str(st["accepted"]).lower()}"><strong>Step {st["seq"]}, day {st["day"]}.</strong> '
                   + ' '.join(sent(s) for s in st['sentences']) + '</li>')
    out.append('</ol><h2>How it ended</h2><p id="ending">' + ' '.join(sent(s) for s in story['ending']) + '</p></body></html>\n')
    return '\n'.join(out)
