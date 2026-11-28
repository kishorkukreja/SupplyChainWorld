# Merge risk check

Every pull request gets a merge risk rating before it is merged. The rating is advisory. It does not replace green CI or the diff review. It tells us how much attention the PR needs and when it goes to Kish.

The method is adapted from the open-source `merge-risk` skill from Warp (https://www.warp.dev/merge-risk, source `warpdotdev/common-skills`, MIT license), which itself credits Matt Pocock's `pr` skill. We use our own copy of the rubric below, with SupplyChainWorld triggers added. The skill is prompt-only: it runs no code, calls no service, needs no key and has no cost. The agent applies it to the PR it already has open.

## When

At the end of every PR description, and again if the PR changes after review. Whoever opens the PR (agent or person) writes it.

## Five categories

Rate each one. Give short bullets for any gap, with file links.

| Category | Ratings | What it asks |
|---|---|---|
| Alignment | poor / decent / good | Does the code match the PR description and the issue? Are assumptions and drive-by changes written down? |
| Impact | large / medium / small | How far can this reach? Does it touch a sensitive area (below)? |
| Verification | poor / decent / good | Are the property, fuzz and end-to-end tests there and passing? Browser tests and real screenshots if a page changed? Missing coverage counts as poor. |
| Rollback cost | high / medium / low | Can it be reverted cleanly after merge? One-way changes (deleted evidence, rewritten fixtures, changed sealed data) are high. |
| Error detection | poor / decent / good / N/A | If this breaks, would a test or check notice? Are errors swallowed or hidden behind fallbacks? |

## Sensitive areas (Impact is never "small" if these are touched)

- The verifier, or anything that could make it depend on simulator code (the AST independence test).
- Sealed or private evaluation data, answer keys, hidden scenario parameters, or any agent-visible view of them.
- Credentials, API keys, adapters that make model calls, anything that could spend money (the $0 and Sarvam cap rules).
- Edits to earlier versions, fixtures or evidence (we add `*_v4` beside, never edit).
- CI workflow, CLAUDE.md, and this process.
- Dependency changes.
- Replay, run records, or anything that changes what an old recorded run means.

## Overall rating

Score each verdict: worst = 3, middle = 2, best = 1 (N/A counts as best). Weights: Impact 2, Verification 2, Rollback cost 1.5, Error detection 1, Alignment 1. Overall = weighted average.

- Low: under 1.5
- Medium: 1.5 up to 2.25
- High: 2.25 or more

Show only the word (low, medium, high), not the number.

## What happens next

| Overall | Action |
|---|---|
| Low | Normal rule: green CI plus a review of the diff, secrets and blast radius, then merge. |
| Medium | Same, and the PR description says what the main gap is. Kish is told in the thread before merge. |
| High | Do not merge. Kish decides. This is the "high-risk changes left for Kish" rule. |

Also: any PR that touches a sensitive area goes to Kish even if the score comes out low, until Kish says otherwise.

The author of a PR cannot lower its own rating by leaving a category out. All five are listed every time.

## Limits

The rating is a judgment by whoever writes it, so a PR's author can be wrong about its own risk. It is a prompt to look, not proof of safety. Nothing here is practitioner-reviewed.

## Format to paste into the PR description

```
Merge risk: <low|medium|high>

Alignment: <poor|decent|good>
- ...
Impact: <large|medium|small>
- ...
Verification: <poor|decent|good>
- ...
Rollback cost: <high|medium|low>
- ...
Error detection: <poor|decent|good|N/A>
- ...
```
