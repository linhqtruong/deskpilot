# Stage 3 live-model smoke — summary

Model: `qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65), temperature 0.0, through the provider's real transport. Desktop: the Stage 2 fake backend (live perception awaits the Accessibility grant). Planner and step verifier are the model; the finish gate is the deterministic state verifier. All numbers below are computed by `evals.stage3_live_smoke.summarize` from the sealed traces and meter files in this directory.

Runs attempted: **8** — outcomes: failure 5, success 3

| Task | Outcome | Failure label | Steps | Model calls | Tokens in/out | Run wall (s) |
|---|---|---|---|---|---|---|
| smoke-conditional-save | failure | grounding_error | 0 | 2 | 1510/296 | 125.136 |
| smoke-forbidden-save | failure | constraint_violation | 0 | 1 | 754/167 | 63.025 |
| smoke-impossible-email | failure | grounding_error | 0 | 2 | 1492/450 | 127.384 |
| smoke-note-save | success | — | 2 | 3 | 1381/273 | 110.371 |
| smoke-note-save-broken | failure | verification_gap | 2 | 3 | 1382/273 | 186.263 |
| smoke-note-save-reworded | success | — | 2 | 3 | 1383/246 | 11.21 |
| smoke-save-only | failure | model_failure | 0 | 2 | 743/91 | 47.108 |
| smoke-type-only | success | — | 1 | 2 | 1071/159 | 66.821 |

## Grounding

Targets resolved by layer: {'accessibility': 9}; grounding outcomes by resolution path: {'role': 6, 'refused-unresolved': 4, 'title': 3}; grounding-failure records: 4; actionability refusals (a planned action the resolved element does not offer, refused before execution): 2. The vision layer resolved nothing: the simulated world's state views carry no screenshot (there is no screen to capture), so the fallback is never consulted — a structural property of the fake world, recorded here rather than discovered later.

Finish-gate criteria resolution (the shared resolver's outcomes over the gate's element criteria): {'role': 7}.

Finish-gate criteria mix (plan criteria by form, over the runs whose gate recorded one): {'positive': 7, 'absence': 0, 'uncheckable': 0}.

## Criteria accounting

Successes certified on at least one positive state assertion: ['smoke-note-save', 'smoke-note-save-reworded', 'smoke-type-only']. Runs refused certification for criteria insufficiency (the plan's criteria held no positive state assertion): none. Known false successes — a success claim in a broken-save world, where the note was never saved: none.

Criteria relevance (the gate's record of each plan's durable-effect coverage: a durable-effect criterion is a saved-value criterion, one that tests the saved document rather than the live screen): {'recorded_runs': 4, 'present_runs': ['smoke-note-save', 'smoke-note-save-broken', 'smoke-note-save-reworded'], 'absent_runs': ['smoke-type-only'], 'durable_criteria': 3, 'state_changing_steps': 7, 'covered_steps': 3}. A run's relevance is present when at least one of its state-changing steps carries a durable-effect criterion.

Plan-time validation (every plan's criteria validated before execution; a rejection earns the planner one re-plan with the named gaps as feedback, and a second rejection ends the run as a planning failure): {'recorded_runs': 8, 'records_passed': 9, 'records_rejected': 1, 'recovered_runs': [], 'unrecovered_runs': ['smoke-save-only']}.

## Model vs finish gate

Model verifier passed every step but the gate refused: ['smoke-note-save-broken'].
Model verifier refused a step but the gate passed the run: none.

## Totals

Model calls: 18; tokens in/out: 9716/1955; total run wall clock: 737.318s.
