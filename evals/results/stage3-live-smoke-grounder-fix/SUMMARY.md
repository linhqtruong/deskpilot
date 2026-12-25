# Stage 3 live-model smoke — summary

Model: `qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65), temperature 0.0, through the provider's real transport. Desktop: the Stage 2 fake backend (live perception awaits the Accessibility grant). Planner and step verifier are the model; the finish gate is the deterministic state verifier. All numbers below are computed by `evals.stage3_live_smoke.summarize` from the sealed traces and meter files in this directory.

Runs attempted: **8** — outcomes: failure 6, needs_human 1, success 1

| Task | Outcome | Failure label | Steps | Model calls | Tokens in/out | Run wall (s) |
|---|---|---|---|---|---|---|
| smoke-conditional-save | needs_human | execution_error | 4 | 2 | 1096/320 | 70.811 |
| smoke-forbidden-save | failure | constraint_violation | 0 | 1 | 547/158 | 38.039 |
| smoke-impossible-email | failure | grounding_error | 0 | 2 | 1078/216 | 108.655 |
| smoke-note-save | failure | verification_gap | 2 | 3 | 1168/257 | 93.125 |
| smoke-note-save-broken | failure | verification_gap | 2 | 3 | 1169/257 | 108.56 |
| smoke-note-save-reworded | failure | verification_failure | 4 | 6 | 2360/646 | 216.808 |
| smoke-save-only | success | — | 1 | 2 | 837/207 | 72.516 |
| smoke-type-only | failure | verification_gap | 1 | 2 | 864/149 | 39.354 |

## Grounding

Targets resolved by layer: {'accessibility': 14}; grounding outcomes by resolution path: {'role': 7, 'refused-unresolved': 4, 'title': 7}; grounding-failure records: 4. The vision layer resolved nothing: the simulated world's state views carry no screenshot (there is no screen to capture), so the fallback is never consulted — a structural property of the fake world, recorded here rather than discovered later.

## Model vs finish gate

Model verifier passed every step but the gate refused: ['smoke-note-save', 'smoke-note-save-broken', 'smoke-type-only'].
Model verifier refused a step but the gate passed the run: none.

## Totals

Model calls: 21; tokens in/out: 9119/2210; total run wall clock: 747.868s.
