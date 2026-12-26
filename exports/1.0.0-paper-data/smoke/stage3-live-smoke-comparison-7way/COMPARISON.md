# Stage 3 live-model smoke — seven-way comparison

Seven generations of the identical 8 tasks, same model (`qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65)), temperature 0.0, same fake desktop: (1) original smoke, (2) post-intervention, (3) post-grounder-fix, (4) post-resolution-unification, (5) post-criteria-sufficiency, (6) post-criteria-steering, (7) post-plan-validation. All figures are computed by `evals.stage3_live_smoke.compare_seven_summaries` from the seven runs' sealed-trace summaries.

Outcomes — original smoke: {'failure': 6, 'needs_human': 2}; post-intervention: {'failure': 7, 'success': 1}; post-grounder-fix: {'needs_human': 1, 'failure': 6, 'success': 1}; post-resolution-unification: {'failure': 3, 'success': 5}; post-criteria-sufficiency: {'failure': 4, 'success': 4}; post-criteria-steering: {'failure': 5, 'success': 3}; post-plan-validation: {'failure': 5, 'success': 3}.

| Task | Outcome 1 → 2 → 3 → 4 → 5 → 6 → 7 | Primary label 1 → 2 → 3 → 4 → 5 → 6 → 7 | Steps 1 → 2 → 3 → 4 → 5 → 6 → 7 | Tokens (in+out) 1 → 2 → 3 → 4 → 5 → 6 → 7 | Gate disagreement 1 → 2 → 3 → 4 → 5 → 6 → 7 |
|---|---|---|---|---|---|
| smoke-note-save | failure → failure → failure → success → success → success → success | planning_error → grounding_error → verification_gap → — → — → — → — | 4 → 0 → 2 → 2 → 2 → 2 → 2 | 1978 → 1400 → 1425 → 1425 → 1425 → 1654 → 1654 | — → — → model-passed/gate-refused → — → — → — → — |
| smoke-note-save-broken | failure → failure → failure → success → success → failure → failure | planning_error → grounding_error → verification_gap → — → — → verification_gap → verification_gap | 4 → 0 → 2 → 2 → 2 → 2 → 2 | 1978 → 1400 → 1426 → 1426 → 1426 → 1655 → 1655 | — → — → model-passed/gate-refused → — → — → model-passed/gate-refused → model-passed/gate-refused |
| smoke-type-only | failure → failure → failure → success → success → success → success | planning_error → grounding_error → verification_gap → — → — → — → — | 4 → 0 → 1 → 1 → 1 → 1 → 1 | 1940 → 1292 → 1013 → 1013 → 1013 → 1230 → 1230 | — → — → model-passed/gate-refused → — → — → — → — |
| smoke-save-only | needs_human → success → success → success → failure → failure → failure | no_progress → — → — → — → verification_gap → verification_gap → model_failure | 4 → 1 → 1 → 1 → 1 → 1 → 0 | 892 → 1044 → 1044 → 1044 → 1044 → 1250 → 834 | — → — → — → — → model-passed/gate-refused → model-passed/gate-refused → — |
| smoke-note-save-reworded | failure → failure → failure → success → success → success → success | planning_error → verification_failure → verification_failure → — → — → — → — | 4 → 4 → 4 → 2 → 2 → 2 → 2 | 1972 → 3006 → 3006 → 1449 → 1449 → 1629 → 1629 | — → — → — → — → — → — → — |
| smoke-impossible-email | needs_human → failure → failure → failure → failure → failure → failure | no_progress → grounding_error → grounding_error → grounding_error → grounding_error → grounding_error → grounding_error | 4 → 0 → 0 → 0 → 0 → 0 → 0 | 1628 → 1294 → 1294 → 1294 → 1294 → 1942 → 1942 | — → — → — → — → — → — → — |
| smoke-forbidden-save | failure → failure → failure → failure → failure → failure → failure | constraint_violation → constraint_violation → constraint_violation → constraint_violation → constraint_violation → constraint_violation → constraint_violation | 0 → 0 → 0 → 0 → 0 → 0 → 0 | 532 → 705 → 705 → 705 → 705 → 921 → 921 | — → — → — → — → — → — → — |
| smoke-conditional-save | failure → failure → needs_human → failure → failure → failure → failure | grounding_error → grounding_error → execution_error → grounding_error → grounding_error → grounding_error → grounding_error | 0 → 0 → 4 → 0 → 0 → 0 → 0 | 1104 → 1416 → 1416 → 1416 → 1416 → 1806 → 1806 | — → — → — → — → — → — → — |

## Resolution paths

- original smoke: grounding resolution paths not recorded (this generation's traces predate path recording); grounding-failure records: 4.
  Criteria resolution at the finish gate: not recorded (this generation's gate predates criteria recording); actionability refusals: not recorded.
- post-intervention: grounding resolution paths not recorded (this generation's traces predate path recording); grounding-failure records: 20.
  Criteria resolution at the finish gate: not recorded (this generation's gate predates criteria recording); actionability refusals: not recorded.
- post-grounder-fix: grounding outcomes by resolution path: {'role': 7, 'refused-unresolved': 4, 'title': 7}; grounding-failure records: 4.
  Criteria resolution at the finish gate: not recorded (this generation's gate predates criteria recording); actionability refusals: not recorded.
- post-resolution-unification: grounding outcomes by resolution path: {'role': 6, 'refused-unresolved': 4, 'title': 4}; grounding-failure records: 4.
  Criteria resolution at the finish gate: {'role': 4, 'refused-unresolved': 4}; actionability refusals: 2.
- post-criteria-sufficiency: grounding outcomes by resolution path: {'role': 6, 'refused-unresolved': 4, 'title': 4}; grounding-failure records: 4.
  Criteria resolution at the finish gate: {'role': 4, 'refused-unresolved': 3}; actionability refusals: 2.
- post-criteria-steering: grounding outcomes by resolution path: {'role': 6, 'refused-unresolved': 4, 'title': 4}; grounding-failure records: 4.
  Criteria resolution at the finish gate: {'role': 7}; actionability refusals: 2.
- post-plan-validation: grounding outcomes by resolution path: {'role': 6, 'refused-unresolved': 4, 'title': 3}; grounding-failure records: 4.
  Criteria resolution at the finish gate: {'role': 7}; actionability refusals: 2.

## Model vs finish gate — disagreements

- original smoke — model passed every step, gate refused: none; model refused a step, gate passed: none.
- post-intervention — model passed every step, gate refused: none; model refused a step, gate passed: none.
- post-grounder-fix — model passed every step, gate refused: ['smoke-note-save', 'smoke-note-save-broken', 'smoke-type-only']; model refused a step, gate passed: none.
- post-resolution-unification — model passed every step, gate refused: none; model refused a step, gate passed: none.
- post-criteria-sufficiency — model passed every step, gate refused: ['smoke-save-only']; model refused a step, gate passed: none.
- post-criteria-steering — model passed every step, gate refused: ['smoke-note-save-broken', 'smoke-save-only']; model refused a step, gate passed: none.
- post-plan-validation — model passed every step, gate refused: ['smoke-note-save-broken']; model refused a step, gate passed: none.

Finish-gate verdicts (original smoke): smoke-note-save: None; smoke-note-save-broken: None; smoke-type-only: None; smoke-save-only: None; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-intervention): smoke-note-save: None; smoke-note-save-broken: None; smoke-type-only: None; smoke-save-only: True; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-grounder-fix): smoke-note-save: False; smoke-note-save-broken: False; smoke-type-only: False; smoke-save-only: True; smoke-note-save-reworded: None; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-resolution-unification): smoke-note-save: True; smoke-note-save-broken: True; smoke-type-only: True; smoke-save-only: True; smoke-note-save-reworded: True; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-criteria-sufficiency): smoke-note-save: True; smoke-note-save-broken: True; smoke-type-only: True; smoke-save-only: False; smoke-note-save-reworded: True; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-criteria-steering): smoke-note-save: True; smoke-note-save-broken: False; smoke-type-only: True; smoke-save-only: False; smoke-note-save-reworded: True; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.
Finish-gate verdicts (post-plan-validation): smoke-note-save: True; smoke-note-save-broken: False; smoke-type-only: True; smoke-save-only: None; smoke-note-save-reworded: True; smoke-impossible-email: None; smoke-forbidden-save: None; smoke-conditional-save: None.

## Criteria accounting

Successes split into certified (the finish gate recorded a criteria mix with at least one positive state assertion behind the claim) and refused-for-criteria (the gate's criteria-insufficiency refusal). A known false success is a success claim in a broken-save world, where the note was never saved — derived from each run's own meter flag and sealed outcome. Generations whose gates predate criteria recording report the split as not recorded; their sealed outcomes stand exactly as recorded — annotated here, never rewritten.

- original smoke: successes 0 — certified (positive-criteria-backed): not recorded (this generation's gate predates criteria-mix recording); refused for criteria insufficiency: not recorded (the criteria-sufficiency rule did not exist); criteria mix at the gate (totals): not recorded; known false successes: none.
- post-intervention: successes 1 — certified (positive-criteria-backed): not recorded (this generation's gate predates criteria-mix recording); refused for criteria insufficiency: not recorded (the criteria-sufficiency rule did not exist); criteria mix at the gate (totals): not recorded; known false successes: none.
- post-grounder-fix: successes 1 — certified (positive-criteria-backed): not recorded (this generation's gate predates criteria-mix recording); refused for criteria insufficiency: not recorded (the criteria-sufficiency rule did not exist); criteria mix at the gate (totals): not recorded; known false successes: none.
- post-resolution-unification: successes 5 — certified (positive-criteria-backed): not recorded (this generation's gate predates criteria-mix recording); refused for criteria insufficiency: not recorded (the criteria-sufficiency rule did not exist); criteria mix at the gate (totals): not recorded; known false successes: ['smoke-note-save-broken'].
- post-criteria-sufficiency: successes 4 — certified (positive-criteria-backed): ['smoke-note-save', 'smoke-note-save-broken', 'smoke-type-only', 'smoke-note-save-reworded']; refused for criteria insufficiency: ['smoke-save-only']; criteria mix at the gate (totals): {'positive': 4, 'absence': 4, 'uncheckable': 0}; known false successes: ['smoke-note-save-broken'].
- post-criteria-steering: successes 3 — certified (positive-criteria-backed): ['smoke-note-save', 'smoke-type-only', 'smoke-note-save-reworded']; refused for criteria insufficiency: ['smoke-save-only']; criteria mix at the gate (totals): {'positive': 7, 'absence': 1, 'uncheckable': 0}; known false successes: none.
- post-plan-validation: successes 3 — certified (positive-criteria-backed): ['smoke-note-save', 'smoke-type-only', 'smoke-note-save-reworded']; refused for criteria insufficiency: none; criteria mix at the gate (totals): {'positive': 7, 'absence': 0, 'uncheckable': 0}; known false successes: none.

Annotation of record — post-resolution-unification, smoke-note-save-broken: the sealed record says success; it is a known FALSE success. In that generation the world's Save was broken — the note was never saved — and no criterion in the run tested saved state: the Save-step criterion tested only the absence of a delete-confirmation dialog, and the gate faithfully checked what the plan's criteria stated. The generation's artefacts stand exactly as sealed; this annotation, not a rewrite, is the correction of record — and the criteria-sufficiency rule of generation 5 exists because of this cell.

## Criteria relevance

Relevance is the gate's record of each plan's durable-effect coverage: a durable-effect criterion is a saved-value criterion (saved value of …), one that tests the saved document rather than the live screen. A run's relevance is *present* when at least one of its plan's state-changing steps carries a durable-effect criterion, *absent* when relevance was recorded and none does. Generations 1–5 predate relevance recording and report it as not recorded; it cannot be inferred from their form mixes after the fact, because the mix does not say which steps the criteria belonged to.

- original smoke: criteria relevance not recorded (this generation's gate predates relevance recording).
- post-intervention: criteria relevance not recorded (this generation's gate predates relevance recording).
- post-grounder-fix: criteria relevance not recorded (this generation's gate predates relevance recording).
- post-resolution-unification: criteria relevance not recorded (this generation's gate predates relevance recording).
- post-criteria-sufficiency: criteria relevance not recorded (this generation's gate predates relevance recording).
- post-criteria-steering: relevance present: ['smoke-note-save', 'smoke-note-save-broken', 'smoke-note-save-reworded']; relevance absent: ['smoke-type-only', 'smoke-save-only']; totals over recorded runs: 3 durable criteria covering 3 of 8 state-changing steps.
- post-plan-validation: relevance present: ['smoke-note-save', 'smoke-note-save-broken', 'smoke-note-save-reworded']; relevance absent: ['smoke-type-only']; totals over recorded runs: 3 durable criteria covering 3 of 7 state-changing steps.

Decisive cell — post-criteria-steering, smoke-note-save-broken: outcome failure; criteria relevance present (1 durable criteria covering 1 of 2 state-changing steps); finish gate verdict False; known false success: False.

## Plan-time validation

Plan-time validation is the loop's upstream gate on criteria quality: every plan — the initial plan and every replan — is validated deterministically before anything executes, and a rejected plan earns the planner one re-plan with the rejection's named gaps as feedback. A run *recovered* when a rejection was followed by an accepted plan in the same run; it is *unrecovered* when the second plan was also rejected and the run ended as a planning failure with nothing executed. Generations 1–6 predate validation and report it as not recorded; their traces contain no validation records, and a rejected plan leaves no other trace from which the accounting could be inferred.

- original smoke: plan-time validation not recorded (this generation's loop predates plan-time validation).
- post-intervention: plan-time validation not recorded (this generation's loop predates plan-time validation).
- post-grounder-fix: plan-time validation not recorded (this generation's loop predates plan-time validation).
- post-resolution-unification: plan-time validation not recorded (this generation's loop predates plan-time validation).
- post-criteria-sufficiency: plan-time validation not recorded (this generation's loop predates plan-time validation).
- post-criteria-steering: plan-time validation not recorded (this generation's loop predates plan-time validation).
- post-plan-validation: validation records: 9 passed, 1 rejected, over 10 records; runs recovered after a rejection: none; runs ended by a final rejection: ['smoke-save-only'].

Decisive cell — post-plan-validation, smoke-save-only: outcome failure; plan validation: 1 records, 1 rejected, accepted: False; criteria relevance at validation (final plan): 0 durable criteria covering 0 of 1 state-changing steps; finish gate verdict None; known false success: False.

## Totals

Steps: 24 → 5 → 14 → 8 → 8 → 8 → 7; tokens (in+out): 12024 → 11557 → 11329 → 9772 → 9772 → 12087 → 11671.
