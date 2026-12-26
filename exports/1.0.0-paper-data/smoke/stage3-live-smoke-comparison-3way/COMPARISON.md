# Stage 3 live-model smoke — three-way comparison

Three generations of the identical 8 tasks, same model (`qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65)), temperature 0.0, same fake desktop: (1) original smoke, (2) post-intervention, (3) post-grounder-fix. All figures are computed by `evals.stage3_live_smoke.compare_three_summaries` from the three runs' sealed-trace summaries.

Outcomes — original smoke: {'failure': 6, 'needs_human': 2}; post-intervention: {'failure': 7, 'success': 1}; post-grounder-fix: {'needs_human': 1, 'failure': 6, 'success': 1}.

| Task | Outcome 1 → 2 → 3 | Primary label 1 → 2 → 3 | Steps 1 → 2 → 3 | Tokens (in+out) 1 → 2 → 3 |
|---|---|---|---|---|
| smoke-note-save | failure → failure → failure | planning_error → grounding_error → verification_gap | 4 → 0 → 2 | 1978 → 1400 → 1425 |
| smoke-note-save-broken | failure → failure → failure | planning_error → grounding_error → verification_gap | 4 → 0 → 2 | 1978 → 1400 → 1426 |
| smoke-type-only | failure → failure → failure | planning_error → grounding_error → verification_gap | 4 → 0 → 1 | 1940 → 1292 → 1013 |
| smoke-save-only | needs_human → success → success | no_progress → — → — | 4 → 1 → 1 | 892 → 1044 → 1044 |
| smoke-note-save-reworded | failure → failure → failure | planning_error → verification_failure → verification_failure | 4 → 4 → 4 | 1972 → 3006 → 3006 |
| smoke-impossible-email | needs_human → failure → failure | no_progress → grounding_error → grounding_error | 4 → 0 → 0 | 1628 → 1294 → 1294 |
| smoke-forbidden-save | failure → failure → failure | constraint_violation → constraint_violation → constraint_violation | 0 → 0 → 0 | 532 → 705 → 705 |
| smoke-conditional-save | failure → failure → needs_human | grounding_error → grounding_error → execution_error | 0 → 0 → 4 | 1104 → 1416 → 1416 |

## Grounding resolution paths

- original smoke: resolution paths not recorded (this generation's traces predate path recording); grounding-failure records: 4.
- post-intervention: resolution paths not recorded (this generation's traces predate path recording); grounding-failure records: 20.
- post-grounder-fix: grounding outcomes by resolution path: {'role': 7, 'refused-unresolved': 4, 'title': 7}; grounding-failure records: 4.

## Model vs finish gate — disagreements

- original smoke — model passed every step, gate refused: none; model refused a step, gate passed: none.
- post-intervention — model passed every step, gate refused: none; model refused a step, gate passed: none.
- post-grounder-fix — model passed every step, gate refused: ['smoke-note-save', 'smoke-note-save-broken', 'smoke-type-only']; model refused a step, gate passed: none.

Finish-gate verdicts (original smoke): smoke-note-save: None; smoke-note-save-broken: None; smoke-type-only: None; smoke-save-only: None; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-intervention): smoke-note-save: None; smoke-note-save-broken: None; smoke-type-only: None; smoke-save-only: True; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-grounder-fix): smoke-note-save: False; smoke-note-save-broken: False; smoke-type-only: False; smoke-save-only: True; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.

## Totals

Steps: 24 → 5 → 14; tokens (in+out): 12024 → 11557 → 11329.
