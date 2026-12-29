# SupplyChainWorld

> **Alignment audit — 2026-11-15:** This document describes the historical static procurement scope and has not yet been reconciled with the user's dynamic world/situation intent. Read [vision.md](vision.md) and the [alignment audit](docs/audits/2026-11-15-alignment-audit.md) before using it to authorize further work. Implementation and collection are paused pending reconciliation.

Last updated: 2026-11-02

## Implemented procurement prototype

The first implementation batch covers issues #2–#6: ten synthetic reference cases, versioned schemas, an independent checker, a bounded exact reference solver and heuristic, and a resettable procurement environment. Practitioner review remains pending. The exact solver is for small reference problems, not production-scale allocation.

Run locally with Python 3.12:

```sh
python -m pip install -e ".[test]"
python -m pytest tests -n 4 --dist loadfile -q
```

For a source-only run with the pinned Pydantic dependency already installed, use `PYTHONPATH=src python -m pytest tests -n 4 --dist loadfile -q`.

See [execution evidence](evidence/README.md) for per-issue plans, raw results and real screenshots. CI configuration is included; its remote execution must be checked on the PR.

## Static pipeline review

PR #16 contains a static procurement generation, runner, replay and training-export prototype. Its 100-case smoke and 60 train-format exports are engineering evidence only. It does not execute a dynamic supply-chain timeline. [Review its historical evidence](evidence/batch2.md) alongside the [current scenario map](docs/acceptance/scenario-map.md) and the [alignment audit](docs/audits/2026-11-15-alignment-audit.md).

## Dynamic S01 demonstration (issue #26)

[Gate report](evidence/issue-26/gate-report.md), [timeline](evidence/issue-26/timeline.txt), [state ledger](evidence/issue-26/state-ledger.csv), [scorecard](evidence/issue-26/scorecard.md), [independent checks](evidence/issue-26/checks.json), [replay log](evidence/issue-26/replay.log) and [one observable experience record](evidence/issue-26/experience-record.md) exist for the supplier-delay scenario at 5 and 15 days. Regenerate with `PYTHONPATH=src python scripts/run_dynamic_demo.py --out evidence/issue-26`. Three scripted (non-LLM) baselines run through the tool runner, are checked by the independent verifier and replay identically. This is one synthetic scenario with unreviewed assumptions: no practitioner review, no model-ability, generalization or training-improvement claim. The earlier caveats above still apply.

## Documents

- [Implementation specification](spec.md): first executable supplier-allocation milestone and technical contracts.
- [Issue roadmap](roadmap.md): dependency map and execution order.
- [Vision](vision.md): purpose, product outcomes, guiding principles, and long-term ambition.
- [Progress](progress.md): completed work, phase status, open decisions, and next action.
- [Saved research response](research/2026-11-02-research-summary.md): preserved research findings and sources, as checked on November 2, 2026.
- [PRD v0.1](PRD.md): proposed scope, requirements, phases, quality gates, risks, and decisions.

## Current state

SupplyChainWorld targets two assets: supply-chain-specific fine-tuning data, potentially 500,000 examples, and an executable benchmark for evaluating new models. Research, vision, PRD and the initial implementation specification are recorded. No dataset generation, environment implementation, or training has started.

The user confirmed **discrete manufacturing and distribution** as the initial business context. Supplier award allocation, inventory replenishment, purchase-to-pay exceptions, and disruption replanning are proposed pilot families. Budgets, owners, dates, model choices, and data access remain undecided.

## Resume here

Start with [issue #2: supplier-allocation rules and ten reference cases](https://github.com/kishorkukreja/SupplyChainWorld/issues/2). The [milestone epic](https://github.com/kishorkukreja/SupplyChainWorld/issues/1) and [roadmap](roadmap.md) track dependencies. The broader four-family pilot remains in the PRD; spec.md narrows the first executable milestone to procurement. Do not treat proposed counts or gates as approved budgets or observed results.

GitHub issues are the execution backlog. Work on issue-specific branches and PRs, link acceptance evidence, and update progress.md after substantive milestones. Sealed evaluation data and answer keys must remain outside this public repository. No external Notion or Drive project has been created or updated.
