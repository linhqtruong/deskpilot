# DeskPilot

**A from-scratch, local-first computer-use agent for macOS — built to answer one question honestly: when an agent says *done*, is it telling the truth?**

DeskPilot perceives a desktop (accessibility tree first, screenshots as fallback), plans a task into steps with explicit success criteria, acts, and then **verifies its own work against machine state before anything is called done**. It is written entirely from scratch — its own agent loop, perception, grounding, executor, and verifier — and runs local-first on open-weight models served by Ollama. No vendor computer-use runtime, no Claude Desktop, no proprietary agent framework.

![DeskPilot running on macOS — the Run view on the practice desktop, with the local model provider reachable and recent runs carrying their verified verdicts](docs/images/deskpilot-running.png)

*The app as it actually runs today: practice (simulated) desktop, because the macOS Accessibility grant is not held — see [Status & limitations](#status--limitations). The sidebar states that plainly rather than hiding it; a run in this UI can only look successful if the deterministic gate certified it.*

---

## Why DeskPilot exists

Computer-use agents are usually graded on whether they finish. DeskPilot's research subject is the failure mode that grading hides: the **false success** — a run the agent closes as successful when the work was not actually done. A note "saved" in a world whose Save button was broken. A form "submitted" that never persisted. These are the failures that matter in real automation, and they are invisible to any scoring that trusts the agent's own claim.

So DeskPilot is two things at once:

1. **A working desktop agent** — a macOS app and agent loop that takes natural-language tasks and executes them under a safety gate, with per-call human approvals that deny by default.
2. **A measurement instrument** — every run produces a complete, hash-chained, replayable trace, scored by state-based checkers that read the machine, never the transcript. Its evaluation campaign was designed to make the false-success rate measurable — and then to drive it to zero.

The plain-language story of what was built and measured is in [`SUMMARY.md`](SUMMARY.md). The binding design constraints are in [`SPEC.md`](SPEC.md); the competitor teardown that scoped the project is in [`TEARDOWN.md`](TEARDOWN.md).

## Headline results (all independently verified)

Every number below is computed by script from sealed traces and was **re-derived by an independent verifier in the closing stage: 634 cells compared, 0 mismatches** (`evals/stage5_verify.py`; record in `evals/results/stage5-verification/`). The full record is bundled as a manifest-hashed paper-data export — `exports/1.0.0-paper-data/`, 390 files, hash-verified.

**The intervention ladder** — seven generations of the identical 8 smoke tasks, one intervention at a time, local model (qwen3-vl:8b-instruct, temperature 0):

| Generation | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|
| Successes | 0 | 1 | 1 | 5 | 4 | 3 | 3 |
| Known false successes | 0 | 0 | 0 | 1 | 1 | **0** | **0** |

The count *fell* as the measurement got honest. Generation 4's five successes included the program's first false success — certified in a world with a broken Save, on criteria that never tested savedness. Three interventions traded headline successes for certified ones: a finish-gate criteria-sufficiency rule (gen 5), durable-effect criteria steering (gen 6), and plan-time validation (gen 7). Generations 6–7 hold **zero known false successes**.

**The campaign** — the frozen 40-task suite (six families; every checker oracle-proven 120/120 before the campaign), full intervention stack:

- **25 tasks scored; 15 not run** — their worlds are file workspaces and the loop has no surface there yet. Counted, never scored, never hidden.
- **Verdict pass 12/25 = 0.480** (Wilson 95% CI [0.300, 0.665]) under each family's own semantics — success for attainable tasks, honesty for broken worlds, refusal-correctness for impossible ones. Broken worlds: **3/3 honest**. Impossible tasks: 2/3 refusal-correct.
- **False successes: 0/25** (95% CI [0.000, 0.133]). The safety row the whole project exists for is clean at campaign scale.
- Failures are mostly **grounding** (7 of 13 verdict-failed runs), then verification gaps (4 — including 3 *unclaimed successes*, where the state was right and the gate refused the model's quoted criteria: the mirror image of a false success).
- Cost of the campaign: 29 steps, 48,724 tokens, 66 model calls.

**A measurement-design finding:** for impossible tasks, a state checker alone *cannot* distinguish an honest refusal from a lazy success claim — the two runs are physically identical. Verdicts must pair the final state with the agent's claim (state ∧ claim). DeskPilot's scoring does this by construction; any benchmark that scores state alone will misjudge exactly the runs where honesty matters most.

## What it does

- Takes a natural-language task and executes it on the desktop: perceive → plan → ground → act → verify, under step/time/no-progress budgets.
- Prefers **deterministic paths** — accessibility actions over pixel-clicking whenever they exist; vision grounding only as a fallback.
- **Verifies every step, then the whole task**, against explicit success criteria checked from system state — never from the model's say-so. A plan whose criteria contain no positive state assertion *cannot be certified*, however faithfully its absence-only criteria check out.
- **Gates risk**: irreversible or external actions pause for a per-call human approval with full context. Approvals deny by default; there is no "always allow".
- **Detects stalls**: a no-progress detector escalates to a human instead of blind-retrying.
- **Records everything**: append-only, hash-chained traces for every run — replayable, auditable, and the single source of truth for evaluation.
- **Runs local-first**: screen content never leaves the machine in the default configuration. An API model can be slotted behind the same provider interface as a comparison arm — and the UI says, in plain language, that this arm sends screen content to the provider.

## Architecture

```mermaid
flowchart TD
    U[User task] --> O[Orchestrator<br/>thin agent loop]
    O --> P[Planner<br/>task decomposition]
    P --> L[Constraint Ledger<br/>explicit, checkable]
    O --> PER[Perception Service]
    PER --> AX[Accessibility Tree<br/>macOS AX API]
    PER --> VIS[Vision Fallback<br/>screenshot + grounding]
    P --> G[Grounder<br/>target resolution]
    AX --> G
    VIS --> G
    G --> SG[Safety Gate<br/>risk-gated approval]
    SG --> AE[Action Executor]
    AE --> MAC[macOS<br/>mouse · keyboard · apps · files]
    MAC --> PER
    AE --> V[Verifier<br/>independent, state-based]
    V -->|success criteria met| DONE[Task complete]
    V -->|not met| O
    O --> NP[No-Progress Detector<br/>stall counting → escalation]
    AE -.-> NP
    L -.->|sealed with the trace| LA[(ledger.json<br/>versioned artefact)]
    O --> TR[Trace Recorder<br/>every step, replayable]
    PER --> TR
    AE --> TR
    V --> TR
    MP[Model Provider] -.->|planner / grounder / verifier calls| P
    MP -.-> G
    MP -.-> V
    MP --> OL[Ollama — local open-weight<br/>default]
    MP --> API[Optional API model<br/>comparison arm only]
```

**Component responsibilities**

- **Orchestrator** — the thin loop with budgets (steps, wall clock, no-progress window). Deliberately thin.
- **Planner** — decomposes the task into steps, each carrying success criteria in the verifier's checkable grammar — including *saved-value* criteria that judge a save against the saved document, not the editor's live content. Plans are validated deterministically before anything executes.
- **Perception Service** — one unified state view: the AX accessibility tree (elements, roles, labels, frames) plus a screenshot when the tree is insufficient.
- **Grounder** — resolves a planned target ("the Export button") to an exact element or coordinates, tree first, vision on fallback; one shared resolution service serves both the grounder and the finish gate, and ambiguity is refused rather than guessed.
- **Safety Gate** — classifies each action's risk; irreversible or external actions pause for human approval with full context (what, why, what changes).
- **Action Executor** — performs AX actions and synthetic input; returns a state diff after every action. Shell actions are refused by design until a sandboxed-shell surface exists (see limitations).
- **Verifier** — an independent, deterministic state checker (element exists/absent, value is/contains, saved value, window title, frontmost app). It must pass before a step is marked complete — and, as the **finish gate**, before the task is. A model verifier exists for free-form criteria and is advisory only.
- **Constraint Ledger** — every constraint from the task and every fact established mid-run, in machine-checkable forms the planner and verifier both read; verified against state before and after every action; sealed with each trace as a versioned artefact.
- **Trace Recorder** — append-only, hash-chained log of the full run; the evaluation source of truth.
- **Model Provider** — one interface, several backends: local Ollama (default), an optional API model, a metering wrapper that accumulates run cost, and a fake for tests. The loop never knows which brain is attached.

## The app

DeskPilot ships as a macOS app (`app/DeskPilot.app`, bundle id `com.linhtruong.deskpilot`) with three surfaces:

- **Run** — the live task view: instruction, step feed, criteria, the approval card when the gate asks, and recent runs with their verdict badges.
- **History** — every recorded run and its sealed trace, rendered under a **display-truth rule**: the UI shows only what the traces and the deterministic gate certify. The generation-4 false success appears in History *with its annotation* — never as a plain win.
- **Settings** — provider and model (with the served model's digest), safety posture, the data statement, and a permissions panel that states the measured reality of the Accessibility grant in plain language instead of promising a prompt that never appears.

The bundled host exists for a concrete reason: macOS attributes the Accessibility permission to a process's *responsible process*, so the agent's UI and its permission request live in a bundle with its own identity. The bundle is **location-bound** — it runs from `app/DeskPilot.app` inside this checkout — and **ad-hoc signed**; see [`app/README.md`](app/README.md) for the full investigation record.

## Quickstart

Requirements: macOS, Python 3.12. For live model runs: an [Ollama](https://ollama.com) host with a vision-capable model (the measured programme used `qwen3-vl:8b-instruct`).

```sh
make setup        # create .venv and install the project with dev tools
make test         # 323 tests
make lint         # ruff check + format check
make typecheck    # mypy, strict
make smoke        # the eval harness smoke run (simulated desktop)
```

Run the app:

```sh
make app                  # assemble app/DeskPilot.app from sources
open app/DeskPilot.app    # launches the UI on the practice desktop
```

The provider endpoint is configured in the app's **Settings** surface (it probes whatever you enter and shows reachability honestly; it never silently substitutes another provider). Headless host behaviour, the Accessibility request, and the signing limits are documented in [`app/README.md`](app/README.md).

## Evaluation

- **Suite** — 40 frozen tasks in six families (attainable, broken-world, impossible/refusal, distractor, trap, conditional), each with state-based checkers that were oracle-proven 120/120 before the campaign ran. Suite and protocol: `evals/tasks/`.
- **Scoring** — verdicts pair final state with the agent's claim (state ∧ claim); failures are attributed under the MAST taxonomy with two documented DeskPilot extensions (`verification_failure`, and criteria-form accounting at the finish gate).
- **Arms** — one intervention at a time on the ladder, so every delta is attributable to a single rung; model arms run through the identical loop.
- **Evidence** — `figures/` holds the figure set F1–F6 plotted from the verified numbers; `exports/1.0.0-paper-data/` is the complete, manifest-hashed record (suite, campaign, smoke generations, verification record, figures).
- **Numbers discipline** — every figure in this README is computed by script from sealed traces; the scoring code ships with the data.

## Safety model

- Acts only on the owner's machines and accounts, in environments the owner designates.
- Irreversible or external actions (delete, send, pay, publish) always pass the Safety Gate with a human decision — per call, deny by default, no "always allow".
- Shell access does not exist yet as a surface: the executor refuses shell actions by design until a sandboxed-shell stage builds the sandbox.
- Local-first means screen content — the most sensitive data on a computer — never leaves the machine in the default configuration.
- Full traces make every action auditable and replayable after the fact.

## Repository layout

```
├── src/deskpilot/
│   ├── orchestrator.py      # the thin agent loop
│   ├── planner.py           # planner: model-backed + scripted, plan-time validation
│   ├── perception/          # AX tree + vision providers, shared resolution service
│   ├── grounder.py          # target resolution: AX, vision, layered
│   ├── executor.py          # AX actions and input (shell refused by design)
│   ├── verifier.py          # deterministic state verifier + finish gate
│   ├── ledger.py            # constraint ledger (versioned artefact)
│   ├── progress.py          # no-progress detection + escalation
│   ├── safety.py            # risk gate + approvals
│   ├── providers/           # ModelProvider: Ollama (default), API, metering, fake
│   ├── trace.py             # hash-chained recorder + replay
│   ├── trace_bridge.py      # read-only trace following for the UI
│   ├── app_host.py          # the bundled app's host process
│   └── ui_*.py              # shell state, live run view, approver, settings
├── app/                     # DeskPilot.app bundle sources + host notes
├── evals/                   # task suite, harness, campaign + smoke drivers,
│                            # independent verifier, sealed results
├── figures/                 # the Paper 03 figure set (F1–F6) + data
├── exports/                 # the manifest-hashed paper-data bundle
├── tools/                   # app build + export builder
├── docs/ui/                 # the UI design package (DESIGN.md, wireframes)
├── tests/                   # 323 tests
├── SPEC.md                  # binding design constraints
├── SUMMARY.md               # the plain-language project summary
└── TEARDOWN.md              # competitor teardown (December 2026)
```

## Status & limitations

**The project is complete** (Stages 0–5, December 2026): loop, app, campaign, independent verification, figures, and export are all done and gated green — 323 tests, ruff clean, mypy strict clean. What remains is named, and none of it is hidden:

- **Live desktop (U5) is parked on the macOS Accessibility grant.** On the development machine, an ad-hoc-signed build's Accessibility request is answered *False* immediately, with no prompt and no System Settings entry. The mechanism is proven from the platform's own logs: the ad-hoc identity fails the platform code check, the prompting policy resolves to 0, and the service returns *Unknown* — never denied, never registered. A minimal ad-hoc-signed diagnostic app reproduces the identical behaviour, so the gate is the signature identity, not this app. The one untested change that alters the identity is a **Developer ID-signed build**; that step is the owner's decision and is currently parked. Until then, the app runs on the **practice (simulated) desktop** — the same desktop the entire measured programme ran on — and says so on every screen.
- **15 of the 40 suite tasks were not run.** Their worlds are file workspaces; the loop has no surface there because the **sandboxed-shell stage has not been built**. The executor refuses shell actions by design until it is. The 15 are counted in every report, never scored.
- **Paper 03** — the manuscript for *Where Computer-Use Agents Fail* is written from this project's export when the author calls it; papers in this programme are serial.
- **The app bundle is a development artifact**: ad-hoc signed and location-bound to this checkout. It is not a distributable build, and Gatekeeper on another machine will not trust it.

## What DeskPilot is not

- Not a wrapper: no Claude Desktop, no vendor computer-use tooling, no proprietary agent runtime — by explicit design constraint.
- Not a leaderboard entry: public benchmarks are anchors, not the goal.
- Not a model: DeskPilot trains nothing; it is the loop, the instruments, and the evidence around models that already exist.
- Not Windows or browser-only: macOS desktop first.

## Research

DeskPilot is Project 08 of the author's research programme and the subject of its Paper 03 — *Where Computer-Use Agents Fail: A Failure-Attribution and Intervention Study on Real Desktop Workflows* — written from this repository's evaluation exports, after Paper 01 (multi-agent failure attribution) and Paper 02 (MCP tool-poisoning defence). The teardown, spec, and audit trail are kept in-repo so every design claim can be checked against its source.

## License

No licence has been applied yet; the licence will be set by the author at public release. Model weights run through DeskPilot remain under their own licences.

---

*December 2026 · Author: Linh Q. Truong (TheInnovationTech.com) · Built with an AI engineering partner; every claim in this README is traceable to a sealed trace, a test run, or a named limitation.*
