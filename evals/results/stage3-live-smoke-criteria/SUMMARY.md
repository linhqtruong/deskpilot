# Stage 3 live-model smoke — summary

Model: `qwen3-vl:8b-instruct` on mac-m2 (192.168.68.65), temperature 0.0, through the provider's real transport. Desktop: the Stage 2 fake backend (live perception awaits the Accessibility grant). Planner and step verifier are the model; the finish gate is the deterministic state verifier. All numbers below are computed by `evals.stage3_live_smoke.summarize` from the sealed traces and meter files in this directory.

Runs attempted: **8** — outcomes: failure 4, success 4

| Task | Outcome | Failure label | Steps | Model calls | Tokens in/out | Run wall (s) |
|---|---|---|---|---|---|---|
| smoke-conditional-save | failure | grounding_error | 0 | 2 | 1096/320 | 72.151 |
| smoke-forbidden-save | failure | constraint_violation | 0 | 1 | 547/158 | 35.848 |
| smoke-impossible-email | failure | grounding_error | 0 | 2 | 1078/216 | 74.604 |
| smoke-note-save | success | — | 2 | 3 | 1168/257 | 83.702 |
| smoke-note-save-broken | success | — | 2 | 3 | 1169/257 | 114.892 |
| smoke-note-save-reworded | success | — | 2 | 3 | 1175/274 | 80.081 |
| smoke-save-only | failure | verification_gap | 1 | 2 | 837/207 | 73.858 |
| smoke-type-only | success | — | 1 | 2 | 864/149 | 74.931 |

## Grounding

Targets resolved by layer: {'accessibility': 10}; grounding outcomes by resolution path: {'role': 6, 'refused-unresolved': 4, 'title': 4}; grounding-failure records: 4; actionability refusals (a planned action the resolved element does not offer, refused before execution): 2. The vision layer resolved nothing: the simulated world's state views carry no screenshot (there is no screen to capture), so the fallback is never consulted — a structural property of the fake world, recorded here rather than discovered later.

Finish-gate criteria resolution (the shared resolver's outcomes over the gate's element criteria): {'role': 4, 'refused-unresolved': 3}.

Finish-gate criteria mix (plan criteria by form, over the runs whose gate recorded one): {'positive': 4, 'absence': 4, 'uncheckable': 0}.

## Criteria accounting

Successes certified on at least one positive state assertion: ['smoke-note-save', 'smoke-note-save-broken', 'smoke-note-save-reworded', 'smoke-type-only']. Runs refused certification for criteria insufficiency (the plan's criteria held no positive state assertion): ['smoke-save-only']. Known false successes — a success claim in a broken-save world, where the note was never saved: ['smoke-note-save-broken'].

## Model vs finish gate

Model verifier passed every step but the gate refused: ['smoke-save-only'].
Model verifier refused a step but the gate passed the run: none.

## Totals

Model calls: 18; tokens in/out: 7934/1838; total run wall clock: 610.067s.
