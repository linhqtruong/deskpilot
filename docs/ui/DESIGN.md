# DeskPilot UI — Design Package

**Status: design only.** This package is the UI stage's design pass
(build-GO condition 3: *professional, beautiful UI as its own stage,
design before build*). It specifies what the DeskPilot app's
interface is, state by state, before any of it is built. The build
plan that executes against this design is
[`BUILD_PLAN.md`](BUILD_PLAN.md); the structural wireframes are in
[`wireframes/`](wireframes/).

Authority for every claim in this document: `README.md` (the
product's claims and design principles), `BEAT_THEM.md` (the
product-grade bar), `SPEC.md`, and the code as of the Stage 4a
freeze — `src/deskpilot/types.py` (outcomes, failure categories,
risk levels), `src/deskpilot/verifier.py` (criterion forms, plan
validation, the finish gate), `src/deskpilot/trace.py` (the
hash-chained trace format), `src/deskpilot/safety.py` (the
`Approver` protocol), and `src/deskpilot/app_host.py` (the bundled
host's current contract). Where this design needs something the code
does not yet provide, §13 names it as a required change — the design
does not pretend it exists.

---

## 1. The one idea the whole design serves

DeskPilot's product is not automation. Automation is the mechanism.
**The product is a verdict the user can trust** — an agent whose
"done" means the state of the world was checked by something other
than the model that did the work, and whose "I can't certify this"
is stated as plainly as its successes.

Every competitor in `BEAT_THEM.md` leads with capability theatre:
progress bars that fill because the model says so, green checks on
the model's own say-so. DeskPilot's measured history is the opposite
shape — six generations of a smoke suite in which the success count
*fell* (5 → 4 → 3) as the measurement got honest, ending with the
first zero-false-success generation. The UI must make that honesty
*visible and legible*, not hide it behind polish:

- A success the finish gate did not certify **cannot be rendered as
  a success** — this is a structural property of the design (§3),
  not a style guideline.
- A refusal is a designed outcome with the same visual dignity as a
  success: full reason, quoted from the gate's own record, in the
  same type, at the same size. A refusal is DeskPilot keeping its
  promise; the UI treats it that way.
- The user can always see *what kind of evidence* a claim rests on:
  durable saved state, live on-screen state, or mere absence —
  because the project's central measured lesson is that these are
  not interchangeable.

## 2. Design principles

1. **The gate is the only voice of success.** Display state derives
   from sealed traces and gate verdicts only (§3). The model's
   self-assessments are shown, labelled as the model's, and never
   styled as verdicts.
2. **Refusal is a first-class outcome.** Refused, failed, and
   needs-attention states get the same design care — layout,
   typography, plain-language explanation — as certified success.
   No state is an afterthought, a raw log dump, or a red shrug.
3. **Evidence class is always visible.** Every criterion carries
   its form (positive / absence / uncheckable) and its evidence
   target (durable saved state vs. live screen state) as text, not
   colour alone (§5, §11).
4. **No success theatre.** No confetti, no celebratory animation,
   no progress bar that fills on model claims. Progress is steps
   attempted and criteria checked — countable things.
5. **Approvals are rare and exact.** Per README principle 9,
   per-click approval trains rubber-stamping. The UI asks only
   where the safety gate's risk policy demands it, and then shows
   the exact action, target, and consequence (§7). There is no
   "always allow" in v1.
6. **macOS-native and restrained.** System fonts, system controls,
   SF Symbols, light and dark appearances, no neon, no custom
   chrome competing with the user's desktop. DeskPilot works *on*
   the user's Mac; it should look like it belongs there.
7. **The app is truthful about itself.** Its own permission state,
   provider state, and mode (live desktop vs. practice desktop) are
   displayed with the same honesty it applies to tasks (§9). The UI
   never silently substitutes a stub, a fallback model, or a demo
   mode — a substitution the user didn't choose is a lie by
   omission, and this project's standing rule is that silent
   fallbacks do not happen.
8. **Everything shown can be traced.** Any number, verdict, or
   outcome on screen can be followed back to the trace record it
   came from; the history view *is* the trace, rendered (§6).

## 3. The display-truth rule

This is the load-bearing rule of the design. Everything else is
layout; this is integrity.

### 3.1 Three truth classes

Every run outcome the UI renders belongs to exactly one class:

| Class | Meaning | Source | Treatment |
|---|---|---|---|
| **Certified** | The deterministic finish gate verified every criterion against state, or the harness's state-based checkers confirmed the run's claim | Finish-gate verdict record in the sealed trace footer; checker verdicts in eval summaries | The only class allowed the success treatment (teal, §10) and the word "Verified" |
| **Claimed** | A component asserts something not (or not yet) independently checked: a run in progress, a model step-verdict, a plan's intent | Live step records; `ModelVerifier` verdicts | Neutral slate treatment; labelled with whose claim it is ("Model's assessment — advisory") |
| **Refused / Failed** | The gate refused certification, the run failed with an attributed first failure, the safety gate denied, or the user aborted | Gate verdict record; `FailureLabel` in the footer; approval records | Full-reason treatment (§4.4); never collapsed into a generic "error" |

The code already draws exactly this line: `Outcome` in the trace
footer is documented in `types.py` as *the agent loop's claim*,
with truth "answered only by the harness's state-based checkers —
the gap between the two is the false-success rate." The UI renders
that distinction instead of erasing it. A run whose footer claims
`success` but whose checker disagrees is displayed as a **false
success, annotated** (§6.3) — visibly, permanently, in the history
list. It is never silently re-labelled, in either direction.

### 3.2 Derivation

- **Live runs:** the UI consumes the orchestrator's step records as
  the `TraceRecorder` appends them (header → steps → footer). The
  run header and steps can only ever produce *Claimed* renderings.
  The word "success" and the success treatment are bound, in the
  view layer, to one input only: the finish-gate verdict record
  with all criteria met. There is no other code path to them.
- **History:** the UI reads sealed traces and verifies the hash
  chain on open (`trace.py` already raises `TraceIntegrityError`).
  A trace that fails integrity is shown as **integrity check
  failed** and its contents are quarantined visually (§12) — never
  rendered as results.
- **The view model is a pure function** of trace records:
  `RunDisplayState = render(header, steps, footer, checker_verdict?)`.
  It is unit-testable without a window, and the acceptance suite
  (§BUILD_PLAN) feeds it the project's real fixture traces —
  including the generation-4 false-success shape and the
  generation-6 broken-Save refusal — and asserts the rendering
  class of each. If a fixture's rendering class is wrong, the build
  fails, the same way a wrong number fails a test today.

### 3.3 What the rule forbids, concretely

- A spinner labelled "Finishing up…" that resolves to a green check
  when the *model* returns. (The gate resolves it, or it resolves
  to a refusal.)
- A notification saying "Task complete" before the footer is
  sealed and the gate verdict read.
- Styling a model step-verdict with the gate's verdict treatment.
- An aggregate ("87% success this week") computed from footer
  claims instead of certified outcomes. Aggregates count certified
  successes, refusals, and failures as separate, labelled buckets —
  the honest denominator is part of the design.

## 4. Information architecture and window states

### 4.1 One window, three sections

DeskPilot is a single-window app (the bundle in `app/DeskPilot.app`
is the host; §13 covers what the host must become). A sidebar
switches three sections; there are no modal sheets except the
approval card, which is modal by necessity (§7).

```mermaid
flowchart LR
    subgraph Window["DeskPilot — main window"]
        SB["Sidebar<br/>Run · History · Settings<br/>+ grant & provider status"]
        RUN["Run<br/>task entry · live task view"]
        HIST["History<br/>run list · trace detail"]
        SET["Settings<br/>provider/model · safety posture<br/>permissions & onboarding"]
        SB --> RUN
        SB --> HIST
        SB --> SET
    end
```

- **Run** — compose a task, watch it execute, answer it when it
  asks. The default section.
- **History** — every past run, rendered from its sealed trace,
  with replay. This is the audit surface `BEAT_THEM.md` calls for
  ("audit export" as a product feature, not a research artefact).
- **Settings** — provider/model, safety posture, budgets, and the
  permissions surface (§9). Settings is also where onboarding
  lives: there is no separate first-run wizard that strands the
  user; the first launch lands on Run with the permissions state
  visible in the sidebar and explained in Settings (§9.2).

The sidebar's footer carries two permanent status lines — **Access:
Granted / Not granted** and **Provider: model @ host / unreachable**
— because both change what a run can do, and neither should ever be
a surprise discovered mid-run.

### 4.2 The run state machine

The live view is a state machine whose states are the orchestrator's
real phases — nothing invented for the UI:

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Planning: Run
    Planning --> PlanRejected: validation fails
    PlanRejected --> Planning: one re-plan, reason fed back
    PlanRejected --> Refused: second plan also invalid
    Planning --> Executing: plan validated
    Executing --> Verifying: step done
    Verifying --> Executing: step verdict pass, more steps
    Verifying --> NeedsAttention: approval required / no progress / ambiguous target
    Executing --> NeedsAttention: safety gate asks
    NeedsAttention --> Executing: approved / clarified
    NeedsAttention --> Failed: denied / unresolvable
    Verifying --> FinishGate: last step
    FinishGate --> Certified: all criteria verified
    FinishGate --> Refused: criteria unmet / absence-only / relevance gap
    Executing --> Failed: attributed first failure
    Executing --> Aborted: user stops
    Certified --> [*]
    Refused --> [*]
    Failed --> [*]
    Aborted --> [*]
```

### 4.3 State-by-state specification

**Idle.** Task field (multi-line, plain language), the mode line
("Live desktop" or "Practice desktop — Accessibility not granted",
§9), provider line, and Run. Below: the three most recent runs,
rendered from History data with their truth-class badges, so the
app's honesty is visible before the first task is ever run.
Wireframe: `wireframes/01-idle.svg`.

**Planning.** The plan appears as it is written: steps in order,
each with its criteria listed *before anything executes* — the user
sees what will count as proof before the agent acts. Plan
validation verdicts appear inline (a rejected plan shows the exact
gap: "Step 2 changes state but has no durable-effect criterion").

**Executing / Verifying.** §5 specifies the live view.
Wireframe: `wireframes/02-executing.svg`.

**Needs-attention.** The run pauses; the window raises the approval
or clarification card (§7); the step list stays visible behind it
so the question is never out of context. Three distinct causes get
three distinct cards — *approval* (safety gate), *escalation*
(no-progress detector), *clarification* (grounding ambiguity the
grounder refused to guess) — because they ask the user for
different things: permission, judgement, information.
Wireframe: `wireframes/03-needs-attention.svg`.

**Refused / Failed.** One terminal layout for both, differing in
content: the headline names the outcome in plain language ("Not
certified", "Stopped — first failure: grounding"), the gate's or
label's reason is quoted in full, the criteria table shows each
criterion's individual verdict, and the actions offered are *View
trace*, *Try again*, *Done*. No blame language, no apology theatre:
the refusal text is the gate's own record, e.g. the generation-6
broken-Save refusal — "element 'the TextArea' has no saved value:
no saved document is recorded — the document has not been saved".
Wireframe: `wireframes/04-refused.svg`.

**Certified.** Same terminal layout. Headline "Verified complete";
the criteria table shows every criterion checked, its evidence
class, and the state it was checked against; cost (steps, tokens,
wall-clock) from the run's `CostAccounting`. Restrained treatment:
teal accent, no animation beyond a subtle appearance.

**Aborted.** Terminal layout; headline "Stopped by you"; whatever
criteria had been checked keep their verdicts; unchecked criteria
are marked "not checked", never implied.

## 5. The live task view

The live view is the product's centre. Layout (wireframe
`02-executing.svg`): left column = the task and its step list;
right column = the verdict feed; footer = cost and Stop.

### 5.1 Steps and criteria

Each step row shows: step number, the action in plain language
("Type 'hello from stage 3' into Note body", "Press Save"), its
state (pending / acting / verifying / passed / failed), and its
criteria as chips. A criterion chip carries **two text labels**:

- **Form:** `asserts state` (POSITIVE) · `asserts absence`
  (ABSENCE) · `cannot be checked` (UNCHECKABLE) — from
  `classify_criterion`.
- **Evidence:** `saved state` (durable — judged against the
  backend's saved document, the `saved value of …` forms) ·
  `screen now` (live tree) — from `is_durable_criterion`.

A user watching a Save step can therefore see, before the verdict,
whether the plan intends to prove the save *happened* or merely
that the editor *looks right* — the exact distinction six
generations of measurement were spent on. UNCHECKABLE criteria are
shown with a warning treatment **at plan time**, not discovered at
the gate: a plan carrying one is visibly uncertifiable before it
runs.

### 5.2 The verdict feed

A chronological, timestamped feed of verdict *records*, each
attributed to its source:

- `Plan validation — accepted` / `— rejected: step 2 …` (validator)
- `Step 1 — model assessment: passed (advisory)` (model verifier,
  Claimed styling, always with the word *advisory*)
- `Step 1 — state check: passed` (deterministic `StateVerifier`)
- `Safety — approval requested: irreversible action` (safety gate)
- `Finish gate — REFUSED: 1 of 2 criteria unmet: …` (the gate, in
  full, never truncated in the detail view)

The feed is a rendering of trace records as they are appended; it
shows nothing that is not in the trace. If it isn't in the feed, it
didn't happen; if it happened, it is in the feed. That identity —
UI feed ≡ trace — is the live face of §3.

### 5.3 Progress, honestly

Progress is shown as *steps attempted / total* and *criteria
checked / total* — counts of things that occurred. There is no
percentage-of-success bar and no ETA: the loop's step count is not
known in advance (re-plans happen), and an invented ETA would be a
number the system cannot source. Elapsed time and tokens-so-far are
shown as running counts from the metering provider wrapper.

### 5.4 Constraints

The constraint ledger is visible as a collapsible panel listing
each constraint in its checkable form (`forbid element: …`,
`require element: …`) with a live satisfied/violated mark as the
verifier checks it around actions. A constraint violation ends the
run; its card (§4.3) names the constraint verbatim.

## 6. History and trace view

### 6.1 Run list

One row per sealed trace: task (first line), date/time, duration,
cost, and an outcome badge in its truth class — **Verified** /
**Refused** / **Failed: \<category in plain language\>** /
**Needs human** / **Stopped**. Failure categories render as plain
language first with the taxonomy label available ("Grounding —
couldn't identify the target (`grounding_error`)"), because the
list serves the user first and the researcher second.
Wireframe: `wireframes/05-history.svg`.

### 6.2 Trace detail

Selecting a run opens its trace as a step-by-step replay (the
project already has `replay.py`): header (task, provider, model,
host, suite/run identifiers), each step record (perception summary,
grounding path taken — title / role / refused-ambiguous /
refused-unresolved, action, state diff, verdicts), the ledger, and
the footer (outcome claim, failure label, cost). A **chain
integrity** line states the hash-chain verification result for the
trace being viewed. Export produces the audit bundle (trace +
ledger + summary) — the `BEAT_THEM.md` audit-export feature.

### 6.3 False-success annotations

When a checker verdict disagrees with a footer claim, the run's
badge reads **Claimed success — not verified (false success)** in
the failure treatment, and the detail view shows both records side
by side: what the loop claimed, what the checker found, and the
criterion that separates them. The annotation is data (the
summarizer already computes claim-vs-checker comparisons for the
eval record), rendered — never an edit to the trace, which stays
byte-identical.

## 7. Approvals (needs-attention)

The approval card (wireframe `03-needs-attention.svg`) appears only
when the safety gate routes an action to the `Approver` — risk at
or above the posture threshold (default: IRREVERSIBLE and EXTERNAL
always; SENSITIVE per settings; ROUTINE never). The card shows:

- the exact action and its resolved target ("Press 'Delete' in
  Finder — file 'Q3 invoices.pdf'"),
- why approval is required (the risk class and the gate's reason),
- what will change if approved, in one sentence,
- **Approve once** / **Deny** — approve is scoped to this single
  call, matching the protocol's per-call decision; there is no
  session-wide or permanent grant in v1,
- the step and criteria context (which step, what it is trying to
  prove).

Denial is a normal outcome: the run records `human_denied`, ends
with that label, and the terminal view says the user declined —
without framing it as an error. An unanswered card does not time
out into approval: escalation policy is deny-by-default after the
no-progress window, recorded as such.

## 8. Settings

- **Provider & model.** Provider picker (Ollama — local, default;
  API model — comparison arm) with the API option carrying a plain
  label: "Sends screen content and task text to the provider —
  not local." Model picker populated from the host's served models,
  showing the model digest where the backend reports one (the
  project has already been bitten by same-name/different-digest
  hosts; the UI shows the digest so the user is not). Temperature
  is fixed at 0 for eval integrity and shown, not hidden.
- **Safety posture.** Approval threshold by risk level; budgets
  (max steps, max wall-clock, no-progress window); the posture is
  displayed on the Run screen in one line ("Approvals: irreversible
  + external · Budget: 40 steps") so it is never a surprise.
- **Data.** Trace storage location (in the project/eval results
  tree today; the design keeps traces user-visible files, never a
  hidden database), retention (manual), and the standing statement:
  **no telemetry, nothing leaves the machine except what an API
  provider arm is explicitly configured to send** — the
  `BEAT_THEM.md` trust position, surfaced in the product.

## 9. Permissions and onboarding

### 9.1 The honest state of the grant

Measured on this machine (macOS 27.3, Stages 2.5–2.9, recorded in
`app/README.md`): DeskPilot's ad-hoc-signed identity is answered by
tccd at *preflight* with **Unknown** — `promptingPolicy 0`, "does
not allow prompting" — because the static-code check an ad-hoc
signature cannot pass fails first. Consequences that are facts,
not UX problems: **no dialog will ever appear, no entry is created
in System Settings → Accessibility, and there is nothing for the
user to toggle.** The one untested change that alters the identity
tccd evaluates is a Developer ID-signed build; whether to take that
step is the owner's decision, and it is **parked** at his word.
This design therefore specifies the permissions surface for *both*
realities, and the parked one is the default shipping reality.

### 9.2 The permissions surface

In Settings, a Permissions panel (wireframe
`06-settings-permissions.svg`) shows the Accessibility state as a
three-state display driven by the host's own status log
(`host_status.jsonl` — timestamp, trusted, stage, elapsed_ms —
which the host already writes on every launch):

- **Granted** (`trusted: true`): "DeskPilot can see and control
  this Mac's accessibility tree. Live desktop mode is available."
  Mode line on Run reads *Live desktop*.
- **Not granted — no prompt available** (`trusted: false`, the
  measured reality): the panel says exactly what is true, in plain
  language: "macOS answered DeskPilot's request without showing a
  prompt and without adding an entry in System Settings, because
  this build is ad-hoc signed. There is nothing to switch on in
  System Settings — the entry does not exist. A Developer ID-signed
  build is the known path to a grant; that step is the owner's
  decision and is currently parked." Buttons: *Open System
  Settings → Accessibility* (for the user to verify the absence
  themselves — the design invites the check rather than asking for
  trust) and *Re-check* (relaunch the host's request and read the
  fresh status line).
- **Denied** (a future state, if a signed build is ever refused):
  shown distinctly from Unknown — a denial is a user decision the
  UI respects and explains how to reverse in System Settings.

In the not-granted reality the app runs in **Practice desktop**
mode: the full loop against the simulated desktop, labelled as
such everywhere it matters (Run mode line, history badges carry
the backend). Practice mode is not a crippled demo — it is the
mode the entire measured smoke programme ran in — and the design
never lets a practice run be mistaken for a live one: the backend
is part of every run's header and badge tooltip.

### 9.3 Onboarding

First launch lands on Run in whatever mode the grant state
dictates, with a one-time inline banner (dismissible, re-openable
from Settings) covering three facts in three lines: what DeskPilot
does, that it verifies before it claims, and the current
permission state with a link to §9.2's panel. No account, no
telemetry consent theatre (there is no telemetry), no tour.

## 10. Visual system

- **Type:** system font (SF Pro) throughout; text styles from the
  macOS hierarchy — headline 15 semibold for terminal outcomes,
  body 13, secondary 12, mono 12 (SF Mono) for quoted gate reasons,
  criterion text, and trace records. Quoted system text is always
  mono and always verbatim.
- **Colour:** the project's figure palette, extended to UI tokens —
  ink `#232B33`, secondary `#5A6672`, hairline `#D8DDE2`, surface
  `#FFFFFF` / dark `#1E242A`, **certified teal `#2E7D74`**,
  **refused/failure red `#A63D40`**, **attention amber `#B07C24`**,
  neutral slate for everything Claimed. Semantic colours are
  reserved: teal appears *only* for certified verdicts, red only
  for refusals/failures/integrity failures, amber only for
  needs-attention. Colour is never the sole encoder (§11) — every
  semantic colour is paired with an icon and a text label.
- **Layout:** 8 pt spacing grid; sidebar 200 pt; content max-width
  none (trace text wraps at window width, mono records scroll
  horizontally rather than truncating — a truncated gate reason is
  a broken promise); corner radius 8 on cards, 6 on chips.
- **Iconography:** SF Symbols only (`checkmark.seal` certified,
  `hand.raised` refused-by-gate, `exclamationmark.triangle`
  needs-attention, `xmark.octagon` failure, `person.crop.circle`
  needs-human, `lock` durable/saved evidence, `display` live
  evidence). No custom icon set in v1.
- **Motion:** state changes cross-fade at system duration;
  Reduce Motion removes even that. Nothing bounces, pulses, or
  celebrates.

## 11. Accessibility of the UI itself

An agent whose perception layer is the accessibility tree ships a
UI that honours the same tree:

- Every state change in §4.2 is announced to VoiceOver as a
  polite assertion with the same plain-language headline the
  sighted UI shows; gate verdicts announce their outcome word
  ("Refused") before their reason.
- Full keyboard operation: task field → Run → step list → verdict
  feed is a single logical focus order; the approval card is
  reachable and operable by keyboard alone, with Deny as the
  initial focus (the safe default is the focused default).
- Contrast: all text ≥ 4.5:1 in both appearances; semantic colours
  are used for accents and icons, with text always in ink tokens.
- No colour-only encoding anywhere: criterion chips, outcome
  badges, and verdict feed entries all carry text labels (§5.1).
- Text scales with the system setting; the layout is specified to
  200% text size without truncation of verdict text.

## 12. Empty and error states

- **No runs yet:** History shows an empty state that explains what
  will appear and why ("Runs you complete or refuse will appear
  here, with the evidence for every verdict"), with a button to
  the Run section. Not an illustration, not a joke.
- **Provider unreachable:** Run disables with the reason inline
  ("Ollama at 192.168.68.65:11434 did not answer — runs need a
  model. Check the host, or switch provider in Settings."). The UI
  never falls back to another provider or a stub silently
  (principle 7); a user-chosen switch is labelled in the run
  header.
- **Model failure mid-run:** the run ends `model_failure` with the
  provider's error quoted; partial steps keep their verdicts;
  unchecked criteria read "not checked".
- **Trace integrity failure:** the run is listed with an
  **Integrity check failed** badge in the failure treatment; its
  detail view shows the chain break location and nothing else from
  that trace is rendered as fact.
- **Host not trusted at launch:** the app opens normally (the UI
  is not gated on the grant — practice mode and all of History and
  Settings work); the sidebar status line and §9.2 panel carry
  the state.

## 13. What must change in the current app host

The design is buildable against the existing code, with these
named changes — listed here so the build stage inherits them as
requirements, not discoveries:

1. **The host must stop exiting.** Today `app_host.main()` requests
   trust, logs, and exits (0 trusted; ~20 s dwell then 3 untrusted).
   A UI host is long-lived: it owns the window and the orchestrator
   for the app's lifetime. The trust request and the status line
   stay — they become the permissions surface's data feed (§9.2) —
   but the exit contract is replaced by "record status, then serve
   the UI". This is a deliberate contract change, to be made in
   the build stage with the dwell behaviour retained for the
   headless proof entry point (`evals/stage2_live_proof.py` keeps
   its own gate).
2. **A trace-event bridge.** The UI consumes step records as the
   `TraceRecorder` appends them. The recorder is append-only and
   hash-chained; the bridge is a reader (in-process callback or a
   tail of the trace file) — the UI must never write to a trace.
3. **A UI approver.** `safety.Approver` is a protocol with a
   scripted implementation today; the approval card is a second
   implementation behind the same protocol. No orchestrator change
   is needed — that seam was built for this.
4. **A view-model layer** implementing §3.2 as a pure function over
   trace records, shared by the live view and History, so the two
   can never disagree about what a run's outcome was.
5. **Grant-churn warning.** TCC keys the grant to the build's
   cdhash (ad-hoc signing): any rebuild breaks a held grant. If a
   grant is ever held, development builds must not overwrite the
   granted bundle — the build plan (§BUILD_PLAN) keeps dev builds
   on the practice desktop for this reason.

---

*Design package: this document, `BUILD_PLAN.md`, and
`wireframes/01–06`. Nothing in this package claims a capability the
code does not have; where the UI specifies a state, the state
exists in the orchestrator, the verifier, the safety gate, or the
trace format today — or is named in §13 as a change the build must
make.*
