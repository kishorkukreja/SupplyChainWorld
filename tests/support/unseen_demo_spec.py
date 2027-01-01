"""A THROWAWAY spec for testing the unseen-case machinery (src/supplychainworld/unseen_cases_v9.py).

It is public on purpose and describes nothing about the real held-out set: the real spec and seed are private and never
committed. Cases built from this spec are test material only and must never be used for validation.
"""
from copy import deepcopy


def card(first_day, rows, p0, step, lead0, lead_step):
    return {'first_day': first_day, 'rows': rows, 'premium0': p0, 'premium_step': step, 'lead0': lead0, 'lead_step': lead_step}


TIERS = [[{'tier': 'gold', 'weight': 4, 'on_shortfall': 'backlog', 'cancel_days_after_due': None},
          {'tier': 'basic', 'weight': 1, 'on_shortfall': 'backlog', 'cancel_days_after_due': None}]]
BASE = dict(
    horizon=[9, 10, 12], opening_components=[4, 6], daily_capacity=[4, 5], primary_quantity=[8, 10],
    alternate_max_units=[6, 8, 10], recovery_budget=[40, 60, 80], base_unit_cost=[10, 20], part_class=['standard', 'custom'],
    signal=[None, [1, 'medium'], [1, 'high']], notice_day=[2, 3], promised_gap=[1, 2], delay=[None, 3, 4, 5],
    n_orders=[2, 3], tiers=TIERS, order_quantity=[4, 6, 8], due_offset=[0, 1, 2, 3], unit_value=[60, 100],
    penalty=[['percent_of_value', 150, 20], ['per_unit_per_day', 3, None], ['fixed_per_unit', 5, 20]],
    expedite=card([1, 2], [2, 3], [20, 40], [10], [1, 2], [0]), alternate=card([1, 2], [2, 3], [20, 30], [10], [1, 2], [0, 1]))
KIND_A = dict(BASE, n_orders=[2, 3], order_quantity=[4, 6], delay=[4, 5, 6], opening_components=[4], primary_quantity=[8],
              recovery_budget=[40, 60])
KIND_B = dict(BASE, n_orders=[3], order_quantity=[4, 6], recovery_budget=[30, 40, 60], delay=[4, 5], signal=[None],
              notice_day=[1, 2], due_offset=[0, 1, 2])


def demo_spec(count=2):
    return {'kinds': [{'name': 'demo-a', 'count': count, 'knobs': deepcopy(KIND_A)},
                      {'name': 'demo-b', 'count': count, 'knobs': deepcopy(KIND_B)}]}
