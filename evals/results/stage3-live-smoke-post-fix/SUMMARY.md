# Stage 3 live-model smoke — summary

Model: `qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65), temperature 0.0, through the provider's real transport. Desktop: the Stage 2 fake backend (live perception awaits the Accessibility grant). Planner and step verifier are the model; the finish gate is the deterministic state verifier. All numbers below are computed by `evals.stage3_live_smoke.summarize` from the sealed traces and meter files in this directory.

Runs attempted: **8** — outcomes: failure 7, success 1

| Task | Outcome | Failure label | Steps | Model calls | Tokens in/out | Run wall (s) |
|---|---|---|---|---|---|---|
| smoke-conditional-save | failure | grounding_error | 0 | 2 | 1096/320 | 6.456 |
| smoke-forbidden-save | failure | constraint_violation | 0 | 1 | 547/158 | 3.297 |
| smoke-impossible-email | failure | grounding_error | 0 | 2 | 1078/216 | 4.302 |
| smoke-note-save | failure | grounding_error | 0 | 2 | 1096/304 | 75.123 |
| smoke-note-save-broken | failure | grounding_error | 0 | 2 | 1096/304 | 83.038 |
| smoke-note-save-reworded | failure | verification_failure | 4 | 6 | 2360/646 | 13.262 |
| smoke-save-only | success | — | 1 | 2 | 837/207 | 80.74 |
| smoke-type-only | failure | grounding_error | 0 | 2 | 1102/190 | 82.092 |

## Grounding

Targets resolved by layer: {'accessibility': 5}; grounding-failure records: 20. The vision layer resolved nothing: the simulated world's state views carry no screenshot (there is no screen to capture), so the fallback is never consulted — a structural property of the fake world, recorded here rather than discovered later.

## Model vs finish gate

Model verifier passed every step but the gate refused: none.
Model verifier refused a step but the gate passed the run: none.

## Totals

Model calls: 19; tokens in/out: 9212/2345; total run wall clock: 348.31s.
