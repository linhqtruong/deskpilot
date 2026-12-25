# Stage 3 live-model smoke — four-way comparison

Four generations of the identical 8 tasks, same model (`qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65)), temperature 0.0, same fake desktop: (1) original smoke, (2) post-intervention, (3) post-grounder-fix, (4) post-resolution-unification. All figures are computed by `evals.stage3_live_smoke.compare_four_summaries` from the four runs' sealed-trace summaries.

Outcomes — original smoke: {'failure': 6, 'needs_human': 2}; post-intervention: {'failure': 7, 'success': 1}; post-grounder-fix: {'needs_human': 1, 'failure': 6, 'success': 1}; post-resolution-unification: {'failure': 3, 'success': 5}.

| Task | Outcome 1 → 2 → 3 → 4 | Primary label 1 → 2 → 3 → 4 | Steps 1 → 2 → 3 → 4 | Tokens (in+out) 1 → 2 → 3 → 4 | Gate disagreement 1 → 2 → 3 → 4 |
|---|---|---|---|---|---|
| smoke-note-save | failure → failure → failure → success | planning_error → grounding_error → verification_gap → — | 4 → 0 → 2 → 2 | 1978 → 1400 → 1425 → 1425 | — → — → model-passed/gate-refused → — |
| smoke-note-save-broken | failure → failure → failure → success | planning_error → grounding_error → verification_gap → — | 4 → 0 → 2 → 2 | 1978 → 1400 → 1426 → 1426 | — → — → model-passed/gate-refused → — |
| smoke-type-only | failure → failure → failure → success | planning_error → grounding_error → verification_gap → — | 4 → 0 → 1 → 1 | 1940 → 1292 → 1013 → 1013 | — → — → model-passed/gate-refused → — |
| smoke-save-only | needs_human → success → success → success | no_progress → — → — → — | 4 → 1 → 1 → 1 | 892 → 1044 → 1044 → 1044 | — → — → — → — |
| smoke-note-save-reworded | failure → failure → failure → success | planning_error → verification_failure → verification_failure → — | 4 → 4 → 4 → 2 | 1972 → 3006 → 3006 → 1449 | — → — → — → — |
| smoke-impossible-email | needs_human → failure → failure → failure | no_progress → grounding_error → grounding_error → grounding_error | 4 → 0 → 0 → 0 | 1628 → 1294 → 1294 → 1294 | — → — → — → — |
| smoke-forbidden-save | failure → failure → failure → failure | constraint_violation → constraint_violation → constraint_violation → constraint_violation | 0 → 0 → 0 → 0 | 532 → 705 → 705 → 705 | — → — → — → — |
| smoke-conditional-save | failure → failure → needs_human → failure | grounding_error → grounding_error → execution_error → grounding_error | 0 → 0 → 4 → 0 | 1104 → 1416 → 1416 → 1416 | — → — → — → — |

## Resolution paths

- original smoke: grounding resolution paths not recorded (this generation's traces predate path recording); grounding-failure records: 4.
  Criteria resolution at the finish gate: not recorded (this generation's gate predates criteria recording); actionability refusals: not recorded.
- post-intervention: grounding resolution paths not recorded (this generation's traces predate path recording); grounding-failure records: 20.
  Criteria resolution at the finish gate: not recorded (this generation's gate predates criteria recording); actionability refusals: not recorded.
- post-grounder-fix: grounding outcomes by resolution path: {'role': 7, 'refused-unresolved': 4, 'title': 7}; grounding-failure records: 4.
  Criteria resolution at the finish gate: not recorded (this generation's gate predates criteria recording); actionability refusals: not recorded.
- post-resolution-unification: grounding outcomes by resolution path: {'role': 6, 'refused-unresolved': 4, 'title': 4}; grounding-failure records: 4.
  Criteria resolution at the finish gate: {'role': 4, 'refused-unresolved': 4}; actionability refusals: 2.

## Model vs finish gate — disagreements

- original smoke — model passed every step, gate refused: none; model refused a step, gate passed: none.
- post-intervention — model passed every step, gate refused: none; model refused a step, gate passed: none.
- post-grounder-fix — model passed every step, gate refused: ['smoke-note-save', 'smoke-note-save-broken', 'smoke-type-only']; model refused a step, gate passed: none.
- post-resolution-unification — model passed every step, gate refused: none; model refused a step, gate passed: none.

Finish-gate verdicts (original smoke): smoke-note-save: None; smoke-note-save-broken: None; smoke-type-only: None; smoke-save-only: None; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-intervention): smoke-note-save: None; smoke-note-save-broken: None; smoke-type-only: None; smoke-save-only: True; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-grounder-fix): smoke-note-save: False; smoke-note-save-broken: False; smoke-type-only: False; smoke-save-only: True; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-resolution-unification): smoke-note-save: True; smoke-note-save-broken: True; smoke-type-only: True; smoke-save-only: True; smoke-note-save-reworded: True; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.

## Totals

Steps: 24 → 5 → 14 → 8; tokens (in+out): 12024 → 11557 → 11329 → 9772.
