# Stage 3 live-model smoke — summary

Model: `qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65), temperature 0.0, through the provider's real transport. Desktop: the Stage 2 fake backend (live perception awaits the Accessibility grant). Planner and step verifier are the model; the finish gate is the deterministic state verifier. All numbers below are computed by `evals.stage3_live_smoke.summarize` from the sealed traces and meter files in this directory.

Runs attempted: **8** — outcomes: failure 6, needs_human 2

| Task | Outcome | Failure label | Steps | Model calls | Tokens in/out | Run wall (s) |
|---|---|---|---|---|---|---|
| smoke-conditional-save | failure | grounding_error | 0 | 2 | 756/348 | 6.574 |
| smoke-forbidden-save | failure | constraint_violation | 0 | 1 | 377/155 | 3.049 |
| smoke-impossible-email | needs_human | no_progress | 4 | 2 | 738/890 | 16.501 |
| smoke-note-save | failure | planning_error | 4 | 6 | 1488/490 | 9.807 |
| smoke-note-save-broken | failure | planning_error | 4 | 6 | 1488/490 | 9.029 |
| smoke-note-save-reworded | failure | planning_error | 4 | 6 | 1492/480 | 9.126 |
| smoke-save-only | needs_human | no_progress | 4 | 2 | 732/160 | 3.109 |
| smoke-type-only | failure | planning_error | 4 | 6 | 1514/426 | 8.126 |

## Grounding

Targets resolved by layer: {'accessibility': 24}; grounding-failure records: 4. The vision layer resolved nothing: the simulated world's state views carry no screenshot (there is no screen to capture), so the fallback is never consulted — a structural property of the fake world, recorded here rather than discovered later.

## Model vs finish gate

Model verifier passed every step but the gate refused: none.
Model verifier refused a step but the gate passed the run: none.

## Totals

Model calls: 31; tokens in/out: 8585/3439; total run wall clock: 65.321s.
