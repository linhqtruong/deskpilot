# Stage 5 — independent verification record

Re-derived from the sealed per-item artefacts (suite manifest,
campaign state, item records, trace footers, meters) with
separately written logic that imports nothing from the campaign
driver or the smoke summarizers, and diffed cell by cell against
the committed summaries. The seven-generation smoke arc was
re-derived from the comparison record's per-task runs and diffed
against its committed aggregates.

- Cells compared: 634
- Mismatches: 0
- Campaign integrity notes: 0

Interval constant: Wilson intervals use z = 1.959964 (the exact
97.5th percentile), the constant the campaign summarizer
documents. An initial pass of this verifier with the rounded
z = 1.96 differed in 5 of 634 cells, each by 0.001 at an n=3
rounding boundary (0.561 vs 0.562, 0.438 vs 0.439) — a constant
difference, diagnosed cell by cell and recorded here; every
count, rate, class, and cost cell matched under both constants.

## Campaign (re-derived)

- Census: {'suite_tasks': 40, 'scored': 25, 'not_run_no_surface': 15, 'incomplete': 0, 'model_failure_attempts': 9}
- Verdict pass: 12/25 — rate 0.48, Wilson [0.3, 0.665]
- False successes: 0 — rate 0.0, Wilson [0.0, 0.133]
- Cost: 29 steps, 48724 tokens (38513 in / 10211 out), 66 model calls, 214.3s wall clock (shared host)
- Attribution (primary, verdict-failed rows): {'grounding_error': 7, 'verification_gap': 4, 'verification_failure': 1, 'planning_error': 1}

## Smoke arc (re-derived, generations 1-7)

- Successes: [0, 1, 1, 5, 4, 3, 3]
- Known false successes: [0, 0, 0, 1, 1, 0, 0]
- Steps: [24, 5, 14, 8, 8, 8, 7]
- Tokens: [12024, 11557, 11329, 9772, 9772, 12087, 11671]
