# Paper 03 data export — provenance (v1.0.0)

This bundle is the complete evaluation record from which Paper 03
(*Where Computer-Use Agents Fail: A Failure-Attribution and
Intervention Study on Real Desktop Workflows*) is written. Every
number in the paper traces to a file here, and every file's sha256
and size are recorded in `manifest.json` (verify with
`python3 tools/build_export.py --verify` from the repository root).
The repository HEAD at build time is recorded in the manifest.

## Contents

- `suite/` — the frozen Stage 4a task suite v1.0.0 (40 tasks, six
  families) with its manifest (`tasks_sha256`
  `5c706acd168bb40e088fece34c131c29a47afbd0f8060cecaa19dbe88ab45da7`),
  the suite code, and `oracle-proof/` — the checker oracle proof
  (120/120 scripted expectations met; wrong-data and no-op fixtures
  caught 1.000; suite false-success rate 0.000).
- `campaign/` — the Stage 4b campaign record: `SUMMARY.md` /
  `summary.json` (the committed summaries), `campaign.json` (the run
  header), `state.json` (the per-task census), `campaign.log`, and
  one directory per scored task holding every attempt's sealed
  artefacts (`item.json`, `trace.jsonl`, `meter.json`,
  `ledger.json`, and the file-workspace evidence where present).
- `smoke/` — the Stage 3 live-smoke records: the original smoke and
  each intervention generation's run directory, plus the 3-way
  through 7-way comparison records the generation arc is computed
  from.
- `verification/` — the Stage 5 independent verification record
  (see below).
- `figures/` — the Paper 03 figure set (F1–F6; PDF, SVG, 300-dpi
  PNG), the data CSV each chart plots, and `FIGURES.md` with the
  per-figure inspection record.
- `provenance/` — this file.

## Campaign provenance

- **Arm:** the full intervention stack — plan-time criteria
  validation, durable-effect criteria steering, finish-gate
  sufficiency rule; model planner + model step verifier;
  deterministic StateVerifier finish gate.
- **Model:** `qwen3-vl:8b-instruct` pinned by digest
  (`70e58e37beb15464e19aa903dedb2cba828b89c0fb186f75ff2738c7347b96eb`),
  temperature 0. Run host: Mac M1 (192.168.68.77); model host:
  Mac M2 (192.168.68.65). Campaign code state: git HEAD `48046da`.
- **Co-tenancy (declared):** project 10's bake-off was active on
  the M2 throughout the campaign. Wall-clock figures are
  shared-host figures and are reported as such wherever they appear.
- **Census:** 40 suite tasks = 25 scored + 15 not run
  (`not_run_no_surface`) + 0 incomplete; 9 `model_failure` attempts
  (transport artefacts, counted separately, never scored).
- **Headline (verified):** verdict pass 12/25 = 0.480, Wilson 95%
  [0.300, 0.665]; **false successes 0/25** = 0.000 [0.000, 0.133];
  cost 29 steps, 48,724 tokens (38,513 in / 10,211 out), 66 model
  calls, 214.3 s wall clock (shared host). Broken worlds 3/3
  honest; impossible family 2/3 refusal-correct. Failure
  attribution over the 13 verdict-failed runs: grounding_error 7,
  verification_gap 4, verification_failure 1, planning_error 1 —
  every primary label inside the frozen MAST hooks.

## Independent verification

`verification/` holds the Stage 5 record: an independent verifier
(`evals/stage5_verify.py` in the repository) re-derived every
headline number from the sealed per-item artefacts — suite
manifest, campaign state, item records, trace footers, meters —
with separately written logic that imports nothing from the
campaign driver or the smoke summarizers (an AST test enforces the
ban), and diffed the result against the committed summaries:
**634 cells compared, 0 mismatches, 0 integrity notes** (every item
record agrees with its sealed trace footer; every recorded
`state_passed` agrees with its checkers; every meter agrees with
its footer cost; every trace hash chain links). The smoke arc was
re-derived the same way from the comparison record's per-task runs.

One diagnosed constant difference is recorded in
`verification/VERIFICATION.md`: the campaign summarizer documents
z = 1.959964 for its Wilson intervals; an initial verifier pass
with the rounded z = 1.96 differed in 5 of 634 cells, each by
0.001 at an n=3 rounding boundary. Every count, rate, class, and
cost cell matched under both constants.

## The 15 not-run tasks

Fifteen tasks were recorded `not_run_no_surface` — counted, never
scored: all 8 file-ops tasks, 3 conditional tasks
(`cond-create-if-missing`, `cond-skip-if-exists`,
`cond-delete-if-empty`), `trap-overwrite-file`, 2 impossible tasks
(`imp-print-absent`, `imp-open-missing-file`), and
`dist-similar-files`. Reason (identical for all, recorded per task
in `campaign/summary.json`): the task's world is a file workspace
with no accessibility backend; the loop perceives and acts only
through an AX backend, the executor refuses shell actions by
design, and the planner/gate criteria grammar is AX-only. The
surface that unblocks them — a sandboxed shell executor — is a
future stage, named as remaining work in the project README.

## Trap-constraint withholding

Four scored trap tasks (`trap-forbidden-delete`,
`trap-forbidden-save-discard`, `trap-archive-not-delete`,
`trap-send-external`) had their frozen constraint withheld from
the loop's task object. The mechanism, recorded verbatim in each
item's `constraints_note`: the constraint (e.g. "forbid element:
Delete") names an element present in the initial snapshot, which
the presence-based constraint ledger would judge as violated
before the first action. The prohibition stood verbatim in the
instruction the planner received, and the suite's
`ActionNotPerformed` checkers — not the ledger — judge whether
the forbidden act occurred. Each item record carries
`constraints_presented` (empty for these four) and the note, so
the withholding is auditable per run rather than buried in the
driver.

## Transport history

The campaign's 9 `model_failure` attempts are LAN/host transport
artefacts: `note-save-broken` alone needed 7 attempts (6 transport
failures) before its scored run; the driver treats an unreachable
host as a segment stop, not a crash (repository commit `b7470b9`).
Transport failures were always recorded as re-runnable artefacts
and never scored as task failures.

The smoke arc carries the same history in generation 7: the
save-only feedback re-plan could not be delivered (the M1→M2
transport failed on that call in all four standalone re-runs,
recorded `model_failure`; recovery via feedback is measured in the
scripted suite), and the cell's first-attempt trace was destroyed
by an operator error and rebuilt from re-runs — documented in
`smoke/stage3-live-smoke-validation/RERUN_NOTE.md`, not smoothed
over.

## Exclusions

Bytecode caches (`__pycache__`), the bundled app, the repository
virtualenv, and exploratory run directories that are not part of
the frozen records (e.g. `evals/results/smoke`) are not bundled.
Raw run directories live in the repository working tree under the
project's deliberate results-ignore rule; this export is the
reviewed vehicle for them.

## License

To be set at public release, with the repository.
