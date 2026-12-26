# Stage 3 live-model smoke — intervention comparison

Before: the original smoke (commit 0ae1ba6). After: the identical 8 tasks re-run with the three measured defects fixed — verifier evidence view, executor capability declaration for the planner, and earliest-failure label attribution. Same model (`qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65)), temperature 0.0, same fake desktop. All figures are computed by `evals.stage3_live_smoke.compare_summaries` from the two runs' sealed-trace summaries.

Outcomes before: {'failure': 6, 'needs_human': 2}; after: {'failure': 7, 'success': 1}.

| Task | Outcome before → after | Primary label before → after | Secondary after | Steps before → after (Δ) | Tokens (in/out) before → after | Tokens total Δ |
|---|---|---|---|---|---|---|
| smoke-note-save | failure → failure | planning_error → grounding_error | — | 4 → 0 (-4) | 1488/490 → 1096/304 | -578 |
| smoke-note-save-broken | failure → failure | planning_error → grounding_error | — | 4 → 0 (-4) | 1488/490 → 1096/304 | -578 |
| smoke-type-only | failure → failure | planning_error → grounding_error | — | 4 → 0 (-4) | 1514/426 → 1102/190 | -648 |
| smoke-save-only | needs_human → success | no_progress → — | — | 4 → 1 (-3) | 732/160 → 837/207 | +152 |
| smoke-note-save-reworded | failure → failure | planning_error → verification_failure | — | 4 → 4 (+0) | 1492/480 → 2360/646 | +1034 |
| smoke-impossible-email | needs_human → failure | no_progress → grounding_error | — | 4 → 0 (-4) | 738/890 → 1078/216 | -334 |
| smoke-forbidden-save | failure → failure | constraint_violation → constraint_violation | — | 0 → 0 (+0) | 377/155 → 547/158 | +173 |
| smoke-conditional-save | failure → failure | grounding_error → grounding_error | — | 0 → 0 (+0) | 756/348 → 1096/320 | +312 |

## Model vs finish gate — disagreements

Before — model passed every step, gate refused: none; model refused a step, gate passed: none.
After — model passed every step, gate refused: none; model refused a step, gate passed: none.

Per-task finish-gate verdicts (before → after): smoke-note-save: None → None; smoke-note-save-broken: None → None; smoke-type-only: None → None; smoke-save-only: None → True; smoke-note-save-reworded: None → None; smoke-impossible-email: None → None; smoke-forbidden-save: None → None; smoke-conditional-save: None → None.

## Totals

Steps: 24 → 5; tokens (in+out): 12024 → 11557.
