# DeskPilot UI — Build Plan

Executes [`DESIGN.md`](DESIGN.md). The UI stage builds in the
order below; each phase lands green (tests, ruff, mypy strict —
the project's standing gates) before the next begins, and no phase
claims a capability its acceptance checks have not demonstrated.

**Sequencing constraint (not ours to break):** the Stage 4b
campaign has priority on the shared M2 under the suite protocol's
one-heavy-arm rule. Every phase below is M1-local and model-free
except U2/U3's smoke runs, which use the fake desktop and the
scripted/fake providers for acceptance; live-model UI acceptance
waits for the M2 to free, exactly as 4b does.

## Phases

### U0 — View-model layer (no window)

Build `deskpilot.ui_state` (name indicative): the pure function of
DESIGN §3.2 — trace records in, `RunDisplayState` out, with the
three truth classes (Certified / Claimed / Refused-Failed) as
types, criterion chips pre-rendered to their form + evidence
labels, and the false-success comparison where a checker verdict
is supplied.

*Acceptance:* fixture tests over real recorded traces — the
generation-4 false-success shape renders as an annotated false
success; the generation-6 broken-Save trace renders **Refused**
with the gate's reason verbatim and can never render Certified;
an in-progress trace (header + steps, no footer) renders only
Claimed states. These tests are the display-truth rule made
executable; they gate every later phase.

### U1 — Shell window + History (read-only)

The bundled host becomes long-lived (DESIGN §13.1) and opens the
single window: sidebar (Run / History / Settings), the sidebar
status lines fed by `host_status.jsonl` and a provider reachability
probe, History complete (run list, trace detail, replay,
integrity states, export). Run section shows the idle state with
Run disabled-with-reason until U2.

*Acceptance:* the app launches from the bundle, lists the real
recorded runs from `evals/results/`, opens the broken-Save trace
and shows the refusal exactly as U0's tests specify; a
deliberately corrupted trace copy shows Integrity check failed.

### U2 — Live run view on the practice desktop

Task entry, plan display (steps + criteria chips before
execution), the trace-event bridge (DESIGN §13.2), live step
states, the verdict feed, cost counts, Stop. Runs execute against
the fake desktop backend only; the mode line reads *Practice
desktop*.

*Acceptance:* the 8-task smoke suite driven through the UI with
the fake provider reproduces the recorded outcomes; the UI's
verdict feed matches the sealed trace record-for-record (an
automated diff, not an eyeball); Stop produces Aborted with
unchecked criteria marked not checked.

### U3 — Needs-attention: the UI approver

The approval / escalation / clarification cards (DESIGN §7)
implemented as an `Approver` behind the existing protocol
(§13.3), plus the no-progress and grounding-ambiguity surfaces.
Deny is the initial keyboard focus; unanswered cards resolve
deny-by-default at the no-progress window.

*Acceptance:* scripted scenarios for each card type; a denied
irreversible action ends the run `human_denied` and the terminal
view says the user declined; no code path exists from the card to
a session-wide grant (asserted by test: the approver is consulted
again for the next gated action).

### U4 — Settings + permissions surface

Provider/model settings (digest shown), safety posture and
budgets with the Run-screen posture line, data statement, and the
Permissions panel of DESIGN §9.2 driven by fresh host status
lines, including *Re-check* and *Open System Settings*.

*Acceptance:* on this machine, the panel renders the measured
reality — Not granted, no prompt available, the ad-hoc explanation,
no Settings entry promised; toggling provider to an unreachable
host disables Run with the inline reason (DESIGN §12) and never
substitutes silently.

### U5 — Live desktop mode (gated, stubbed until the grant resolves)

Everything live-AX: real perception, the Stage 2 live proof
through the UI, live badges. **This phase is specified but not
built** until the Accessibility question resolves (Developer ID
build — the owner's parked decision). Until then the phase exists
as: the mode line, the permissions panel, and a disabled *Live
desktop* toggle with its reason. Building U5's shell early would
be claiming a state the machine cannot enter; the design does not
do that.

## What stays stubbed, and why

| Stub | Until | Reason |
|---|---|---|
| Live desktop control (U5) | Grant resolves | Preflight Unknown for the ad-hoc identity; no prompt exists to answer (DESIGN §9.1) |
| Developer ID packaging | Owner's decision | Parked at the owner's word; the design names it, never presumes it |
| Menu-bar status item | After U4, if wanted | Not load-bearing; the sidebar status lines carry the same facts |
| "Always allow" approvals | Not in v1 | Trains rubber-stamping (README principle 9); per-call decisions only |
| Aggregates dashboard | After 4b data exists | An aggregate over smoke-scale data would be a number without a denominator worth printing (DESIGN §3.3) |

## Acceptance checks for the stage as a whole

1. **Display-truth suite green** (U0 tests, extended per phase):
   no fixture trace renders a success the gate didn't certify.
2. **Feed ≡ trace:** for every UI-driven run, the verdict feed's
   records diff-clean against the sealed trace.
3. **Refusal parity:** refused, failed, needs-human, and certified
   terminal views pass the same layout review; the refusal view
   quotes the gate reason verbatim (string equality with the
   trace record, tested).
4. **Accessibility pass:** VoiceOver announces every §4.2 state
   change; full task flow (compose → run → approve → terminal)
   completed keyboard-only; 200% text size without verdict
   truncation; both appearances.
5. **Honesty states:** provider-down, integrity-failure, and
   not-granted states each demonstrated and screenshotted into
   the phase record.
6. **Gates:** full test suite, ruff, mypy strict green at every
   phase commit; no existing eval result moves.

## Risks named in advance

- **Host contract change (U1)** touches the one process the grant
  investigation measured. The trust request, its logging, and the
  headless proof's gate are preserved verbatim; only the exit is
  replaced, and only in UI mode.
- **Grant churn:** if a grant is ever held, rebuilding the bundle
  breaks it (cdhash-keyed). Dev builds stay on the practice
  desktop; a granted bundle is treated as frozen (app/README.md).
- **Scope gravity:** the design deliberately excludes a dashboard,
  a menu-bar app, and multi-window traces. The stage is done when
  the checks above pass — not when it looks like a suite.
