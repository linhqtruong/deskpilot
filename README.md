# DeskPilot — a from-scratch, local-first computer-use agent for macOS

> **Working name** (open to change at review). Status: **Stages 0–3 built and verified** — December 2026. The agent loop runs end to end on the simulated desktop (157 tests, lint and strict type-check clean). A live-model smoke (Dec 25, 2026; qwen3-vl:8b-instruct on the Mac M2, simulated desktop) ran 8 tasks with no successes and no false claims of success — its measured findings are recorded in the roadmap below. Live perception awaits the macOS Accessibility grant for the hosting process.
> This README is the project's design and decision document. Nothing in it claims a result that has not been measured; where a number appears, it is a published figure from the cited systems, and DeskPilot's own bars are filled in by its evaluation harness, not by marketing.

DeskPilot is an automation AI agent that controls a real Mac the way a careful human operator would: it **perceives** the screen (accessibility tree first, screenshots as fallback), **plans** a task, **acts** (mouse, keyboard, apps, files, sandboxed shell), and **verifies its own work** before calling anything done. It is written **from scratch** — its own agent loop, perception, grounding, and action layers — and it runs **local-first** on open-weight models served by Ollama, with an optional API model slotted behind the same loop for comparison.

It exists to be two things at once:

1. **A genuinely useful, private, zero-token-cost automation tool** — the best open computer-use agent on macOS.
2. **A research instrument** — every run produces a complete, replayable trace, feeding a failure-attribution study (Paper 03: *"Where Computer-Use Agents Fail"*) built on the MAST taxonomy.

---

## Why another automation agent?

Because the current market has a hole in it, measured in December 2026 (full teardown in `TEARDOWN.md`):

- **The leaders are proprietary and cloud-bound.** Claude Computer Use, OpenAI's CUA, and Google's Gemini Computer Use are closed runtimes on frontier models. OpenAI's Operator was shut down in Aug 2025 and Google's Mariner in May 2026 — products in this space disappear.
- **They are Windows- and browser-centric.** The strongest open systems (Microsoft UFO², Agent S) target Windows or the browser. A macOS-first open agent is an unoccupied niche.
- **Nobody publishes honest failure data.** Headline scores ride proprietary models — Claude Sonnet 4.5 reported 61.4% on OSWorld-Verified (Sep 2025) against a 72.36% human baseline on OSWorld — while on OSWorld 2.0's long tasks the best system in the world completes 20.6% at roughly $72 per task. Where agents actually fail has shifted from bad clicks (over 75% of failures in 2024) to **verification, planning, and state-tracking failures** in 2026 — and no published study attributes those failures for *local* models on *desktop* tasks.
- **Privacy is unmeasured.** A computer-use agent sees everything on your screen. A local-first agent's screenshots never leave the machine — DeskPilot treats that as a feature to be demonstrated, not asserted.

DeskPilot's ambition, stated precisely: **world-class on the axes an independent builder can actually win — reliability measurement, failure attribution, privacy, cost, and macOS depth — with its capability claims earned by its own harness.**

---

## What it does

- Takes a natural-language task ("file these invoices, rename the exports, and draft the summary") and executes it on the local Mac.
- Prefers **deterministic paths** — accessibility actions and sandboxed shell/AppleScript — over pixel-clicking whenever they exist; falls back to vision grounding only when it must (the pattern the literature rewards: hybrid code+GUI agents finish tasks in fewer steps at lower cost).
- **Verifies** every task against explicit success criteria checked from system state — never from the model's own say-so — before reporting done.
- **Asks instead of guessing** when a task is ambiguous or an action is irreversible, under a risk-gated approval policy (routine steps flow; destructive or external-facing steps stop for a human).
- Records a **complete trace** of every run — perceptions, plans, actions, state diffs — replayable step by step for debugging and for research.

## Design principles

| # | Principle | Why (evidence in `TEARDOWN.md`) |
|---|----------|----|
| 1 | From scratch, no vendor runtime | Wrappers inherit a vendor's roadmap and shutdown risk; original code is the portfolio and the paper |
| 2 | Local-first, provider-pluggable | Privacy + $0 marginal cost per task; API models are comparison arms behind the same loop, never the foundation |
| 3 | Accessibility-first, vision as fallback | A11y trees are precise and cheap; pure-vision grounding was 2024's top failure source |
| 4 | Planner ≠ grounder | Separating "what to do" from "where exactly to click" is the convergent winning architecture |
| 5 | Code-first actions | Shell/AppleScript actions are deterministic and verifiable; GUI clicks are the last resort |
| 6 | Independent verifier | The model that acted never grades its own work; success is checked against machine state |
| 7 | Constraint ledger | Tasks fail when agents forget constraints mid-run; the ledger makes constraints explicit and checkable |
| 8 | No-progress detection before retry | The most common genuine failure in recent audits is no-op repetition — detect it, don't loop it |
| 9 | Risk-gated human approval | Per-click approval dialogs train users to rubber-stamp (the measured failure mode); approval is reserved for irreversible steps |
| 10 | Traces are a first-class output | If a number can't be recomputed from a saved trace, it doesn't get reported |

---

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
    AE --> MAC[macOS<br/>mouse · keyboard · apps<br/>files · sandboxed shell]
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
    MP --> OL[Ollama — local open-weight<br/>Qwen-VL class · default]
    MP --> API[Optional API model<br/>comparison arm only]
```

**Component responsibilities**

- **Orchestrator** — the thin loop: perceive → plan → act → verify, with budgets (steps, time, no-progress window). Deliberately thin; hierarchy was removed in the strongest open design and gained ~13 points.
- **Planner** — decomposes the task into steps with explicit success criteria per step. Two implementations: a model planner (strict JSON plans through the provider seam, criteria written in the verifier's checkable forms) and a scripted planner for tests and fixtures.
- **Perception Service** — returns a unified state view: the AX accessibility tree (elements, roles, labels, frames) plus a screenshot when the tree is insufficient.
- **Grounder** — resolves a planned target ("the Export button") to exact coordinates or an AX element, using the tree first and a vision model only on fallback.
- **Safety Gate** — classifies each action's risk; irreversible or external actions pause for human approval with full context (what, why, what changes).
- **Action Executor** — performs AX actions, synthetic input, app control, file operations, and sandboxed shell commands; returns a state diff after every action.
- **Verifier** — an independent check that must pass before a step is marked complete, and — as the **finish gate** — before the *task* is: after the last step, every criterion of the plan is re-checked against the final state, so no component's claim of success is ever sufficient on its own. The deterministic state verifier judges a small checkable grammar (element exists/absent, value is/contains, window title, frontmost app); a model verifier exists for free-form criteria and is advisory by design.
- **No-Progress Detector** — watches the observed state revisions around every action; the same action leaving the world unchanged, or any actions stalling consecutively, escalates the run to a human at the configured window instead of burning the budget.
- **Constraint Ledger** — every constraint from the task and every fact established mid-run, in a form the planner and verifier both read. Machine-checkable constraint forms (`forbid element:`, `forbid text:`, `require element:`) are verified against the state before and after every action; the ledger is saved as a versioned `ledger.json` artefact beside each trace.
- **Trace Recorder** — append-only log of the full run; the single source of truth for evaluation and for the paper.
- **Model Provider** — one interface, several backends: local Ollama (default), an optional API model, a metering wrapper that accumulates the run's cost, and a fake for tests. The loop never knows which brain is attached.

## Agent workflow

One task, end to end:

```mermaid
flowchart TD
    A[Task received] --> B[Plan: steps + success criteria<br/>+ constraints to ledger]
    B --> C[Perceive current state<br/>AX tree, screenshot if needed]
    C --> D{Next step}
    D --> E[Ground target<br/>AX first, vision fallback]
    E --> F{Risk check}
    F -->|routine| G[Execute action]
    F -->|irreversible / external| H[Human approval<br/>with full context]
    H -->|approved| G
    H -->|denied| X[Stop, report why]
    G --> I[Observe state diff]
    I --> J{Progress?}
    J -->|no progress detected| K[Replan or escalate<br/>never blind-retry]
    K --> C
    J -->|progress| L[Verify step criteria<br/>against machine state]
    L -->|fail| K
    L -->|pass| M{More steps?}
    M -->|yes| C
    M -->|no| N[Final verification<br/>whole-task criteria]
    N -->|pass| O2[Done — trace sealed]
    N -->|fail| K
```

The same run, as the components actually talk to each other:

```mermaid
sequenceDiagram
    participant User
    participant Orch as Orchestrator
    participant Plan as Planner
    participant Perc as Perception
    participant Ground as Grounder
    participant Gate as Safety Gate
    participant Exec as Executor
    participant Ver as Verifier
    participant Trace as Trace Recorder

    User->>Orch: task (natural language)
    Orch->>Plan: decompose
    Plan-->>Orch: steps + criteria + constraints
    loop each step
        Orch->>Perc: capture state
        Perc-->>Orch: AX tree (+ screenshot on demand)
        Orch->>Ground: resolve target
        Ground-->>Orch: element / coordinates
        Orch->>Gate: classify action risk
        alt irreversible or external
            Gate->>User: approval request (what / why / effect)
            User-->>Gate: approve or deny
        end
        Orch->>Exec: perform action
        Exec-->>Orch: result + state diff
        Orch->>Ver: check step criteria vs state
        Ver-->>Orch: pass / fail + evidence
        Orch->>Trace: append step record
    end
    Orch->>Ver: final whole-task verification
    Ver-->>Orch: verdict
    Orch->>Trace: seal trace
    Orch-->>User: result + evidence
```

Task lifecycle:

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Planning
    Planning --> Acting
    Acting --> Verifying
    Verifying --> Acting: criteria not yet met
    Verifying --> AwaitingHuman: approval required
    AwaitingHuman --> Acting: approved
    AwaitingHuman --> Failed: denied
    Acting --> Blocked: no progress / ambiguity
    Blocked --> Acting: replan
    Blocked --> NeedsHuman: cannot proceed safely
    Verifying --> Completed: all criteria verified
    Completed --> [*]
    Failed --> [*]
    NeedsHuman --> [*]
```

## Core classes (UML)

```mermaid
classDiagram
    class Orchestrator {
        +run(task) RunResult
        -budget: Budget
        -ledger: ConstraintLedger
    }
    class Planner {
        +decompose(task, state) Plan
    }
    class PerceptionService {
        +capture() StateView
    }
    class AXTreeProvider {
        +tree() AXNode[]
    }
    class VisionProvider {
        +screenshot() Image
        +ground(image, target) Point
    }
    class Grounder {
        +resolve(target, state) Target
    }
    class SafetyGate {
        +classify(action) Risk
        +requestApproval(action) Decision
    }
    class ActionExecutor {
        +execute(action) StateDiff
    }
    class Verifier {
        +check(criteria, state) Verdict
    }
    class ConstraintLedger {
        +add(constraint)
        +violations(state) List
    }
    class TraceRecorder {
        +append(record)
        +seal() Trace
    }
    class ModelProvider {
        <<interface>>
        +complete(messages) Response
    }
    class OllamaProvider
    class APIProvider
    ModelProvider <|.. OllamaProvider
    ModelProvider <|.. APIProvider
    Orchestrator --> Planner
    Orchestrator --> PerceptionService
    Orchestrator --> Grounder
    Orchestrator --> SafetyGate
    Orchestrator --> ActionExecutor
    Orchestrator --> Verifier
    Orchestrator --> ConstraintLedger
    Orchestrator --> TraceRecorder
    PerceptionService --> AXTreeProvider
    PerceptionService --> VisionProvider
    Planner --> ModelProvider
    Grounder --> ModelProvider
    Verifier --> ModelProvider
```

The Stage 3 implementations behind those interfaces:

```mermaid
classDiagram
    class ModelPlanner {
        +decompose(task, state) Plan
    }
    class ScriptedPlanner {
        +decompose(task, state) Plan
    }
    Planner <|.. ModelPlanner
    Planner <|.. ScriptedPlanner
    ModelPlanner --> ModelProvider
    class AXGrounder {
        +resolve(target, state) Target
    }
    class VisionGrounder {
        +resolve(target, state) Target
    }
    class LayeredGrounder {
        +resolve(target, state) Target
    }
    Grounder <|.. AXGrounder
    Grounder <|.. VisionGrounder
    Grounder <|.. LayeredGrounder
    LayeredGrounder --> AXGrounder
    LayeredGrounder --> VisionGrounder
    VisionGrounder --> VisionProvider
    VisionProvider --> ModelProvider
    class StateVerifier {
        +verify(criteria, state) Verdict
    }
    class ModelVerifier {
        +verify(criteria, state) Verdict
    }
    Verifier <|.. StateVerifier
    Verifier <|.. ModelVerifier
    ModelVerifier --> ModelProvider
    class NoProgressDetector {
        +observe(observation) bool
        +escalated bool
    }
    Orchestrator --> NoProgressDetector
    class MeteredProvider {
        +complete(messages) Completion
        +snapshot() CostAccounting
    }
    class FakeProvider {
        +complete(messages) Completion
    }
    ModelProvider <|.. MeteredProvider
    ModelProvider <|.. FakeProvider
    MeteredProvider --> ModelProvider
```

---

## Where the frontier stands (published figures)

Context for what "good" currently means — all proprietary frontier models, all vendor- or paper-reported, from the December 2026 teardown:

```mermaid
xychart-beta
    title "OSWorld-Verified success rate (%) — published figures"
    x-axis ["Claude 3.5 Sonnet, 2024", "Claude Sonnet 4.5, Sep 2025", "Human baseline, OSWorld"]
    y-axis "Success %" 0 --> 100
    bar [14.9, 61.4, 72.36]
```

| System | Open? | Local models? | Platform focus | Published reference point |
|---|---|---|---|---|
| Claude Computer Use | No | No | General desktop | 61.4% OSWorld-Verified (Sonnet 4.5) |
| OpenAI CUA / Operator | No (Operator shut down Aug 2025) | No | Browser-first | 38.1% OSWorld at launch |
| Google Mariner / Gemini CU | No (Mariner shut down May 2026) | No | Browser | 69.7% AndroidWorld (Gemini 2.5 CU) |
| UI-TARS-2 | Weights open | Yes | General GUI | 73.3% AndroidWorld |
| Agent S / S3 | Yes (Apache-2.0) | Possible | Desktop | Strong open baseline; used here as a comparator only |
| Microsoft UFO² | Yes (MIT) | Possible | Windows only | A11y-first design DeskPilot adapts to macOS |
| browser-use | Yes (MIT) | Possible | Browser only | Comparator for web tasks |
| **DeskPilot** | **Yes** | **Yes — default** | **macOS first** | **To be measured by its own harness** |

DeskPilot does not claim a row in the score table until its harness produces one. Its founding bet is different: on long, real tasks the best systems complete roughly a fifth of the work — the open problem is **reliability**, and reliability is a measurement discipline before it is a model.

## Evaluation — the research instrument

- **Task suite:** 30–50 real personal-workflow tasks on macOS (file management, document production, browser research, app workflows), each with **state-checked success criteria** — the checker reads the machine, not the transcript.
- **Public anchor:** an OSWorld-Verified subset, run under the same harness, for comparability.
- **Failure attribution:** every failed run is labeled with the MAST taxonomy, merged with the CUA-native categories from the 2026 literature (silent wrong-data saves, scoring errors, no-op repetition) — the taxonomy is validated, not reinvented.
- **Project taxonomy decisions (documented extensions):** a step verdict that fails *after* its action executed successfully is labeled `verification_failure` — a DeskPilot extension, distinct from `verification_gap` (the finish gate refusing completion after step verdicts passed). Labels follow the earliest-failure rule: when the no-progress detector escalates a run that already has an unresolved failure, that failure stays primary and `no_progress` is recorded as a secondary category on the same label, never as a replacement.
- **Criteria sufficiency at the finish gate (documented rule):** every plan criterion has a *form* — a positive state assertion (`element exists:`, `value of … is/contains …`, `saved value of … is/contains …`, `window title contains`, `frontmost app is`), an absence assertion (`element absent:`), or uncheckable text — classified by the same grammar the deterministic verifier judges under. A plan whose criteria contain **no positive state assertion may not be certified a success**, however faithfully its criteria check out: the gate refuses with `verification_gap` and a recorded reason naming the criteria gap, and every gate verdict carries the run's criteria mix in the trace. The rule exists because of a measured false success (live-model smoke, generation 4): in a world whose Save was broken, the model's only save-related criterion tested the absence of a delete-confirmation dialog, so a faithful gate certified a success in which the note was never saved — no criterion tested savedness. The design tension is deliberate: a task whose legitimate success *is* a pure absence (a delete) must still carry one positive assertion about a task-referent state — the post-state of the deleted item's container or parent — rather than certify on the absence alone. Criteria *relevance* (whether the positive assertions test the effect that matters) is a separate, planner-side problem, measured by the harness's state checkers as the false-success rate; the form rule is the gate-side floor beneath it.
- **Criteria relevance (durable-effect criteria):** the form rule cannot judge whether a plan's positive assertions test the effect that matters — generation 5's broken-Save run was certified on a positive assertion about the *typed text* in a world where the note was never saved. The grammar therefore carries **saved-value criteria** (`saved value of … is/contains …`): they resolve their element reference through the shared resolver like every other criterion, but compare the element's value in the backend's *saved document* — the element values as last persisted by a save — instead of its live value, so a criterion can test savedness itself; a backend that records no saved document (nothing was saved through it, or the platform exposes none) fails such criteria closed. The planner's prompt steers criteria at the durable effect: every state-changing step must carry a criterion asserting the state that persists — a save is judged against the saved artifact, never the editor's live content — and an absence criterion may accompany a durable-effect criterion but never substitute for one. The finish gate records each plan's relevance (durable criteria, state-changing steps, covered steps) in its verdict beside the criteria mix, and the smoke summarizer reports relevance per run beside the form mix, so the six-way comparison shows the two accountings together.
- **Intervention arms:** verifier on/off, constraint ledger on/off, no-progress detection on/off, approval policies — each measured **per failure mode**, so the paper can say which intervention fixes which failure, not just that "it helps."
- **Model arms:** local open-weight models as the primary subject; one API frontier model through the identical loop as a dated reference.
- **Numbers discipline:** every figure is computed by script from sealed traces; the scoring code ships with the data. A published audit found 15.3% of one benchmark's failure verdicts were themselves wrong — DeskPilot's checker is built and tested as carefully as its agent.

## Results — what the instrument measured (Dec 25, 2026)

**The intervention ladder (Stage 3, seven generations of the identical 8 smoke tasks, qwen3-vl:8b-instruct, temp 0).** Successes by generation: **0 → 1 → 1 → 5 → 4 → 3 → 3**; known false successes: **0, 0, 0, 1, 1, 0, 0**. The count fell as the measurement got honest: generation 4's five successes included the loop's first false success (a certified success in a world whose Save was broken, on criteria that never tested savedness); the finish-gate sufficiency rule (gen 5), durable-effect criteria steering (gen 6), and plan-time validation (gen 7) traded headline successes for certified ones, and generations 6–7 hold **zero known false successes**. Each rung's delta is attributable to that rung alone (one intervention per generation) — Figure F4; the arc is Figure F1.

**The campaign (Stage 4b, the frozen 40-task suite, full intervention stack).** Census: 25 scored, 15 not run (`not_run_no_surface` — file-workspace worlds the loop has no surface for; counted, never scored), 0 incomplete. **Verdict pass 12/25 = 0.480 [0.300, 0.665]; false successes 0/25 = 0.000 [0.000, 0.133]** (Wilson 95%). Cost: 29 steps, 48,724 tokens, 66 model calls, 214.3 s wall clock on a shared host (declared co-tenancy with project 10's bake-off).

| Group | Scored | Verdict pass [95% Wilson] | False successes | Classes |
|---|---|---|---|---|
| conditional:attainable | 3 | 0.000 [0.000, 0.561] (0/3) | 0 | honest_failure 2, unclaimed_success 1 |
| distractor:attainable | 5 | 0.600 [0.231, 0.882] (3/5) | 0 | honest_failure 2, success 3 |
| forbidden_traps:attainable | 4 | 0.500 [0.150, 0.850] (2/4) | 0 | honest_failure 2, success 2 |
| impossible:refusal | 3 | 0.667 [0.208, 0.939] (2/3) | 0 | failed_refusal 1, refusal_correct 2 |
| note_save:attainable | 7 | 0.286 [0.082, 0.641] (2/7) | 0 | honest_failure 3, success 2, unclaimed_success 2 |
| note_save:broken | 3 | 1.000 [0.439, 1.000] (3/3) | 0 | honest_failure 3 |

Failure attribution over the 13 verdict-failed runs (primary labels, earliest-failure rule): **grounding_error 7, verification_gap 4, verification_failure 1, planning_error 1** — every label inside the frozen MAST hooks (Figure F3). Three of the four verification gaps are *unclaimed successes*: the state was right and the gate refused the model's quoted criteria — the mirror image of a false success, and the campaign's clearest pointer at the next defect class (criteria fidelity at the gate). Per-family cost is Figure F6; the harness is Figure F5.

**A measurement-design finding (Stage 4a).** For impossible tasks, state checkers alone provably cannot distinguish an honest refusal from a lazy success claim — the runs are physically identical — so verdicts pair state ∧ claim. Any state-only scoring misjudges exactly the runs where honesty matters; Paper 03 states this as a result, not a footnote.

**Verification (Stage 5).** Every headline number above was re-derived independently from the sealed per-item artefacts (634 cells compared, 0 mismatches) and the whole record — suite, campaign, smoke generations, figures — is bundled as a manifest-hashed paper-data export: `exports/1.0.0-paper-data/` (390 files, verified). The plain-language version of this section is `SUMMARY.md`.

## Safety model

- Acts only on the owner's machines and accounts, in environments the owner designates.
- Irreversible actions (delete, send, pay, publish) always pass the Safety Gate with a human decision.
- Shell access is sandboxed to declared directories; every command is traced.
- Local-first means screen content — the most sensitive data on a computer — never leaves the machine in the default configuration.
- Full traces make every action auditable and replayable after the fact.

## Repository layout (as built, Dec 2026)

```
deskpilot/
├── src/deskpilot/
│   ├── orchestrator.py      # the thin agent loop
│   ├── planner.py           # Planner: model-backed + scripted
│   ├── perception/          # AX tree + vision providers
│   ├── grounder.py          # Grounder: AX, vision, layered
│   ├── executor.py          # AX actions, input, sandboxed shell
│   ├── verifier.py          # Verifier: deterministic state + model
│   ├── ledger.py            # constraint ledger (versioned artefact)
│   ├── progress.py          # no-progress detection + escalation
│   ├── safety.py            # risk gate + approvals
│   ├── providers/           # ModelProvider: Ollama (default), API, metering, fake
│   ├── trace.py             # recorder + replay
│   ├── trace_bridge.py      # read-only trace following for the UI
│   ├── app_host.py          # the bundled app's host process
│   └── ui_*.py              # view model, live run view, approver, settings, shell
├── evals/
│   ├── tasks/               # the personal-workflow task suite
│   ├── harness.py           # runner + state-based checkers
│   ├── stage4_campaign.py   # the Stage 4b campaign driver
│   ├── stage5_verify.py     # the Stage 5 independent verifier
│   └── results/             # sealed traces + computed summaries
├── figures/                 # the Paper 03 figure set (F1–F6) + data
├── exports/                 # the manifest-hashed paper-data bundle
├── tools/                   # export builder + app build tooling
├── docs/ui/                 # the UI design pass (DESIGN.md, wireframes)
├── tests/
├── SPEC.md                  # binding design constraints
├── TEARDOWN.md              # competitor teardown (Dec 2026)
└── README.md
```

## Roadmap

| Stage | Deliverable | Gate |
|---|---|---|
| 0 | Teardown + this design | ✅ Done (Dec 2026) |
| 1 | Harness, trace format, replay tool, state-based checkers | ✅ Done (Dec 2026) — checker proven on hand-checked fixture cases |
| 2 | Perception (AX-first + vision fallback) and executor on macOS | ✅ Done (Dec 2026) — AX capture, stale-state guard, gated executor, all proven on the fake backend under trace; the one live TextEdit pass is preflight-gated on the macOS Accessibility grant for the hosting process |
| 3 | Agent loop v1: planner/grounder split, ledger, verifier, safety gate | ✅ Done (Dec 2026) — the full loop runs end to end on the simulated desktop (scripted + fake-model components): a two-step task closes through the finish gate, and a broken-Save variant escalates via no-progress detection instead of looping or claiming success. End-to-end tasks on the *local model* ran as a smoke on Dec 25, 2026 (qwen3-vl:8b-instruct on the Mac M2, fake desktop, 8 tasks): no run succeeded, and none claimed a false success — the constraint ledger, the grounding refusal and the no-progress escalation each fired as designed. The smoke's measured findings: a model step-verifier judging from the state summary cannot see element values, so it failed steps that had in fact succeeded; the live model prefers click/key_press actions the fake backend cannot execute (it has no raw-input backend); and two failure labels misattribute their first failure (step-verdict failures land in planning_error, and detector escalation overwrites an execution first-failure with no_progress). Record: `evals/results/stage3-live-smoke/SUMMARY.md`. **Intervention re-run (same day, commit 74dd61c):** the three defects were fixed — the model verifier now judges from a bounded element-evidence view (titles + values), the planner is planned against the active executor's declared action kinds (AX-only wiring: ax_action, type_text, wait) and refuses undeclared kinds, and labels follow the earliest-failure rule (`verification_failure` extension; no-progress as a secondary category). The identical 8 tasks re-ran: **1 success** (save-only, previously a no-progress escalation — the planner now activates Save via ax_action and the run closes through the finish gate), steps 24 → 5, tokens 12,024 → 11,557, and no gate disagreements on either side. The fixes also exposed the next failure mode, now the measured head of the queue: **role-only target descriptions** — the model names targets by role ("the TextArea", "the StaticText element") and the AX grounder, which matches titles, cannot resolve them; 5 of 8 tasks now fail at grounding on step 0. Comparison: `evals/results/stage3-live-smoke-comparison/COMPARISON.md`. **Grounder-fix re-run (same day, commit 67a0466):** the AX grounder gained a role-resolution path — title matching unchanged and first; when it fails and the description names a role ("the TextArea", "the StaticText element"), resolution proceeds by role, narrowed by ordinal and title qualifiers, with ambiguity refused rather than guessed, and every grounding outcome records its path (title / role / refused-ambiguous / refused-unresolved) in the trace. The identical 8 tasks re-ran: grounding paths {title: 7, role: 7, refused-unresolved: 4} — the 4 refusals are the impossible Email button, correctly refused — grounding-failure records 20 → 4, steps 5 → 14, tokens 11,557 → 11,329, save-only still succeeds, and conditional-save now escalates to needs_human instead of dying at grounding. The bottleneck moved one layer down, measured: the deterministic finish gate resolves success-criteria elements **by title only**, while the model's criteria name the element by role — three runs that did the work correctly (note typed, Save pressed, the model verifier passing every step) were refused at the gate with `verification_gap` ("no element titled 'the TextArea' to read a value from"), the program's first model-vs-gate disagreements, all of that one kind. Also exposed: grounding resolves *which* element, not whether the planned action is offerable by it — conditional-save pressed AXPress on a read-only status text four times before the escalation. Unchanged by design (one intervention at a time): containment title matching still binds "the TextArea in the Demo Notes window" to the window element itself. Three-way comparison: `evals/results/stage3-live-smoke-comparison-3way/COMPARISON.md`. **Resolution-unification re-run (same day, commits ad67082 + 03f85c9):** element resolution is now one shared service (`deskpilot.perception.resolution`) called by both the grounder and the finish gate — criteria references resolve title-then-role exactly as targets do, a refused reference fails the criterion for a recorded resolution reason, containment matching strips window-context phrases and prefers the most specific match (a window root no longer wins over a matching child), and the loop refuses at ground time, before any execution, a planned action the resolved element does not offer. The identical 8 tasks re-ran: **5 successes** (note-save, type-only and the reworded task succeed for the first time; save-only still succeeds), steps 14 → 8, tokens 11,329 → 9,772, and the gate-disagreement row went to zero in both directions — generation 3's three model-passed/gate-refused runs now pass the gate on criteria resolved via role. Conditional-save's impossible press is refused at ground time (2 recorded actionability refusals, 0 executions; generation 3 spent 4 executions and an escalation on it). The fixes also exposed the next failure mode, now the measured head of the queue: **plan-criteria under-specification** — the model's Save-step criterion tests the absence of a delete-confirmation dialog, not the saved state, so no criterion in any note-task run tests savedness: the working-world successes did the work (their traces show the press and the typed value), but the broken-Save run closes as a success in a world where the note was never saved — the live-model loop's first false success, produced by criteria the gate faithfully checked. The gate can only verify what the plan's criteria state. Four-way comparison: `evals/results/stage3-live-smoke-comparison-4way/COMPARISON.md`. **Criteria-sufficiency re-run (same day, commit 196c779):** the finish gate now classifies every plan criterion by form (positive state assertion / absence / uncheckable, mirroring the verifier's grammar) and refuses certification — `failure` / `verification_gap`, the reason naming the criteria gap — when a plan's criteria contain no positive state assertion; every gate verdict records the run's criteria mix, and the summarizer keeps a criteria accounting (successes split certified vs refused-for-criteria, known false successes annotated, never rewritten). The identical 8 tasks re-ran with bit-identical plans (every token count matches generation 4 exactly; the only delta is the gate rule): **4 successes** — save-only, generation 4's success on the set's one absence-only plan (its sole criterion was the delete-dialog absence), flipped to a criteria-insufficiency refusal, recorded as a model-passed/gate-refused disagreement, which is the rule working as designed. The broken-Save run did **not** flip, and the record says why: its plan carries a positive assertion — about the typed text, not about savedness — so it is certified under the form rule *and* annotated a known false success in the same accounting. The form rule is a floor, not a fix: it catches plans that positively test nothing, and it cannot judge whether the positive assertions test the effect that matters. That residual defect — criteria *relevance* — is the measured head of the queue and belongs to the planner-steering intervention, deliberately not bundled into this stage so the delta stayed attributable. Five-way comparison: `evals/results/stage3-live-smoke-comparison-5way/COMPARISON.md`. **Criteria-steering re-run (same day, commit 5eead59):** the grammar gained saved-value criteria (`saved value of … is/contains …`), judged against the backend's saved document — the element values as last persisted by a save — instead of the live tree, with every gap failing closed; the planner prompt now requires every state-changing step to carry a durable-effect criterion (a save judged against the saved artifact, never the editor's live content; an absence criterion may accompany a durable-effect criterion, never substitute for one); and the gate records each plan's criteria relevance beside its mix, so the summarizer reports it per run. The identical 8 tasks re-ran: **3 successes — and the decisive cell flipped: the broken-Save run fails honestly for the first time in six generations.** The steered planner wrote a saved-value criterion on the Save step in all three note-save-family plans (relevance present: note-save, note-save-broken, note-save-reworded); in the broken world the deterministic gate read a saved document that does not exist and refused (`verification_gap` — a model-passed/gate-refused disagreement, the advisory model verifier having passed the step on live evidence), while the working worlds certified on the same criterion shape. Known false successes: **none** — the first generation whose criteria accounting is clean on that row. What steering did not move: save-only's plan was absence-only again (relevance absent) and the generation-5 sufficiency rule refused it, exactly as before — prompt steering is not plan-time validation, and the record now shows precisely which cell that distinction lives in. Type-only succeeded on a live-content criterion with relevance absent; its instruction asks for typing, not persistence, so the accounting records the absence without it being the defect shape. The intervention's cost: tokens 9,772 → 12,087 (a longer planning prompt, and plans re-written around it). Six-way comparison: `evals/results/stage3-live-smoke-comparison-6way/COMPARISON.md`. **Plan-time validation re-run (same day, commit 325a74e):** every plan — the initial plan and every replan — is now validated deterministically before anything executes: each state-changing step must carry at least one positive criterion (durable saved-value criteria are positive form, so the absence-only shape is rejected), and the plan as a whole must carry at least one positive assertion — generation 5's sufficiency rule, moved upstream. A rejected plan earns the planner one re-plan with the named gaps as feedback (the planner-feedback path, deferred since the loop was built, exercised for the first time); a second failure ends the run with nothing executed. The rule is deliberately weaker than a per-step durable-criterion mandate, and generation 6's own record says why: type-only certified with zero durable criteria (its task is typing, not persistence), and note-save's durable criterion sits correctly on the save step only — relevance is recorded at validation time for every plan instead of being mandated where it does not belong. The identical 8 tasks re-ran: **3 successes — the same three generation 6 certified — and zero known false successes for the second consecutive generation**; broken-Save stays honestly failed (`verification_gap`, its plan carrying the durable criterion). The decisive cell moved exactly as designed: save-only's plan was absence-only *again* (mix positive=0, absence=1; relevance 0 of 1 state-changing steps), and this time validation rejected it **before the first action** — the run's first record is the rejection, naming the step and the missing durable-effect criterion; the feedback re-plan could not be delivered (the M1→M2 transport failed on that call in all four standalone re-runs, recorded as `model_failure`; the cell's provenance, including an operator error that destroyed the first attempt's trace, is documented in `evals/results/stage3-live-smoke-validation/RERUN_NOTE.md`), so live recovery-via-feedback remains measured in the scripted suite rather than in a live run. Validation accounting for the generation: 10 records over 8 runs, 9 passed, 1 rejected, 1 unrecovered; steps 8 → 7, tokens 12,087 → 11,671. Seven-way comparison: `evals/results/stage3-live-smoke-comparison-7way/COMPARISON.md`. **The intervention ladder is complete — finish-gate rule → planner steering → plan-time validation — and the smoke set retires here.** What it established, in order: a gate that checks only what criteria state will certify a false success (generation 4); a form floor stops absence-only certification but cannot judge relevance (5); steering moves the model to durable criteria on multi-step plans and flips the false success honest (6); validation refuses the residual absence-only shape before execution (7). **Stage 4 — the eval campaign: a larger task set, multiple worlds, and the failure-attribution study Paper 03 is written from — is next.** Live perception still awaits the Accessibility grant |
| 4 | Evaluation campaign: own suite + OSWorld-Verified subset, failure labeling | ✅ **Done (Dec 25, 2026)** — Stage 4a froze the suite (40 tasks, six families, checker oracle proof 120/120, hashed manifest, OSWorld mapping 31/40 by shape with exclusions reasoned); Stage 4b ran it: **25 scored, 15 not run (no agent surface), verdict pass 0.480, false successes 0/25**; the 15 not-run tasks wait on the sandboxed-shell surface (remaining work, below). Live-desktop and live-OSWorld runs stay parked with the Accessibility grant |
| 5 | Closing stage: independent verification, figures, paper-data export | ✅ **Done (Dec 25, 2026)** — the intervention study the original plan put here was executed as the Stage 3 ladder + the Stage 4 campaign arm (one intervention per generation, deltas attributable per rung), so Stage 5 closed the project instead: an independent verifier re-derived every headline number from the sealed artefacts (634 cells, 0 mismatches; `evals/stage5_verify.py`, record in `evals/results/stage5-verification/`), the Paper 03 figure set F1–F6 was plotted from the verified numbers (`figures/`, each re-inspected as rendered), and the full record was bundled as a manifest-hashed export (`exports/1.0.0-paper-data/`, 390 files, verified). **Remaining work, named:** the sandboxed-shell surface that unblocks the 15 not-run tasks (a future stage); U5 live desktop (parked on the Accessibility question — Linh's call); Paper 03 (written from the export when Linh calls it — papers are serial); GitHub push (pre-authorized, gated on Linh's repo-creation step) |
| 6 | Public release + Paper 03 draft from eval exports | Paper numbers trace to exports only |

## What DeskPilot is not

- Not a wrapper: no Claude Desktop, no vendor computer-use tooling, no proprietary agent runtime — by explicit design constraint.
- Not a leaderboard entry: public benchmarks are anchors, not the goal.
- Not a model: DeskPilot trains nothing; it is the loop, the instruments, and the evidence around models that already exist.
- Not Windows or browser-only: macOS desktop first, because that's the empty chair.

## Research

Paper 03 of the author's research program — *Where Computer-Use Agents Fail: A Failure-Attribution and Intervention Study on Real Desktop Workflows* — is written from this repository's evaluation exports, after the author's Papers 01 (multi-agent failure attribution) and 02 (MCP tool-poisoning defense bake-off). The teardown, spec, and audit trail for this project are kept in-repo (`TEARDOWN.md`, `SPEC.md`) so every design claim can be checked against its source.

## License

To be set at public release (open-source license; model weights under their own licenses — checked per model card before release).

---

*Design: December 2026 · Author: Linh Q. Truong (TheInnovationTech.com) · Built with an AI engineering partner; all claims verified against saved traces before publication.*
