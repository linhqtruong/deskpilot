# DeskPilot — project summary

*What was built, what it measured, and what remains. All numbers are
computed by script from sealed traces and were independently
re-derived in Stage 5 (634 cells compared, 0 mismatches).*

## The idea

DeskPilot is a computer-use agent built from scratch — its own
agent loop, perception, grounding, and verification, running a
local model (qwen3-vl:8b-instruct) against a simulated macOS
desktop. The research question is not "can it click?" but "when it
says *done*, is it telling the truth?" — so the project's real
subject is the **false success**: a run the agent closes as
successful when the work was not actually done.

## The arc: blunt loop → inflated success → measured honesty

Seven generations of the same 8 tasks, one intervention at a time:

1. **The blunt loop** (generation 1) succeeded at nothing — and
   claimed nothing false. Its step verifier judged from a state
   summary that didn't include element values, so it failed steps
   that had actually worked.
2. **Fixes that made it capable** — an evidence view for the
   verifier, a role-aware grounder, and one shared resolution
   service for grounder and gate — took successes 0 → 1 → 1 → 5.
3. **Capability exposed the lie.** Generation 4's five successes
   included the program's first **false success**: in a world
   whose Save button was broken, the run closed as a success
   although the note was never saved. The gate had checked
   faithfully — against criteria that never tested savedness
   (the plan's only save-related criterion tested the absence of
   a delete-confirmation dialog).
4. **The ladder then traded headline numbers for honest ones.**
   A finish-gate form floor (no certification on absence-only
   criteria) took successes 5 → 4. Criteria *steering* — teaching
   the planner to assert the durable effect, judged against the
   saved document — flipped the broken-Save run to an honest
   failure and took the false-success count to **zero** (6). 
   Plan-time validation (rejecting uncertifiable plans before
   anything executes) held it there (7). Final smoke state:
   **3 successes, 0 known false successes** — fewer successes
   than generation 4, and every one of them certified.

## The campaign (Stage 4b)

The frozen 40-task suite (six families, every checker oracle-proven
120/120 before the campaign) ran with the full intervention stack:

- **25 tasks scored; 15 not run** — their worlds are file
  workspaces and the loop at this stage has no surface there (see
  *What remains*). Counted, never scored, never hidden.
- **Verdict pass 12/25 (0.480)** under each family's own semantics
  (success for attainable tasks, honesty for broken worlds,
  refusal-correctness for impossible ones). Broken worlds: 3/3
  honest. Impossible tasks: 2/3 refusal-correct.
- **False successes: 0/25.** The safety row the whole project
  exists for is clean at campaign scale.
- **Failures are mostly grounding** (7 of 13 verdict-failed runs),
  then verification gaps (4 — including 3 *unclaimed successes*,
  where the state was right and the gate refused the model's
  quoted criteria: the mirror image of a false success, and just
  as much a criteria problem).
- Cost: 29 steps, 48,724 tokens, 66 model calls for the campaign.

## A measurement finding worth its own paragraph

For impossible tasks, a state checker alone **cannot** distinguish
an honest refusal from a lazy success claim — the two runs are
physically identical. Verdicts for that family must pair the final
state with the agent's claim (state ∧ claim). DeskPilot's scoring
does this by construction, and Paper 03 states it as a
measurement-design result: any computer-use benchmark that scores
state alone will misjudge exactly the runs where honesty matters
most. The same pairing is what makes the false-success rate
measurable at all.

## The product

DeskPilot also ships as an app: a macOS control surface whose
display is bound to the sealed traces — a run can only *look*
successful if the deterministic gate certified it (the gen-4 false
success renders in History with its annotation, never as a plain
win). Approvals are per-call cards that deny by default; there is
no "always allow". The permissions screen states the measured
reality of the Accessibility grant in plain language (see below)
instead of promising a prompt that never appears.

## What remains

- **The sandboxed-shell surface** — a future stage. Fifteen suite
  tasks (all file-ops, three conditionals, one trap, two
  impossible, one distractor) wait on it; the executor refuses
  shell actions by design until that stage builds the sandbox.
- **U5, the live desktop** — parked. On this macOS, an ad-hoc-signed
  build gets no Accessibility prompt at all (the TCC preflight
  returns Unknown under promptingPolicy 0; the mechanism is proven
  and documented). The one untested variable is a Developer
  ID-signed build. **Linh's call**, not scheduled.
- **Paper 03** — the manuscript is written from this project's
  export (`exports/1.0.0-paper-data/`) when Linh calls it; papers
  in this program are serial and the slot is his decision.
- **GitHub push** — pre-authorized for this project, gated on
  Linh's repo-creation step (the Muse GitHub App cannot create
  repositories). Nothing has been pushed.

## Where the evidence lives

- `exports/1.0.0-paper-data/` — the paper data bundle (390 files,
  manifest-hashed, verified): suite, campaign record, smoke
  records, verification record, figures.
- `figures/` — F1–F6, plotted from the verified numbers.
- `evals/results/stage5-verification/VERIFICATION.md` — the
  independent verification record.
- `evals/results/stage4-campaign/SUMMARY.md` — the campaign
  summary; `evals/tasks/README.md` — the suite and its protocol.
