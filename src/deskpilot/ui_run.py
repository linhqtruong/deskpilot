"""The live run view: a run driven through the UI (DESIGN §5, §13.2).

This module is the window-independent half of UI phase U2. The
window (``deskpilot.ui_app``) owns text fields and buttons; this
controller owns the run:

- It wires the full agent loop over the **practice desktop** — the
  Stage 2 fake backend's notes world, the same simulated desktop
  the entire measured smoke programme ran in (DESIGN §9.2). The
  mode line reads *Practice desktop*; nothing here touches the
  live accessibility tree (U5, parked with the grant).
- The provider is injected, never chosen silently: the window
  passes the provider its Settings state names, and the acceptance
  suite passes the fake provider. There is no fallback — a provider
  that fails produces a failed run with the failure recorded,
  exactly as the loop has always treated model failure.
- The orchestrator runs on a worker thread; the UI polls. Every
  poll drains the trace-event bridge
  (:class:`~deskpilot.trace_bridge.TraceFollower`) — the UI reads
  the trace as the recorder appends it, verifies each record
  against the hash chain, and never writes to the trace — and
  re-derives the display state through the shared view model
  (:func:`deskpilot.ui_state.render_run`), so the live feed and
  History can never disagree. The acceptance suite diffs the live
  feed against the sealed trace's rendering, record for record.
- The plan is captured by a transparent planner wrapper as the
  orchestrator receives it, so the plan display — steps and
  criterion chips (DESIGN §5.1) — shows the plan the loop is
  actually executing, criteria included. (A sealed trace does not
  record criterion texts; the live view is where they exist, which
  is why U1's History passes none.)
- Stop is the orchestrator's cooperative ``abort_check``: the run
  closes :attr:`Outcome.ABORTED`, and criteria no check reached are
  marked *not checked* — never implied (DESIGN §4.3).
- Needs-attention (U3): when the bound approver is the UI approver
  (:mod:`deskpilot.ui_approver`), its pending card is part of the
  run state, and the controller keeps the approver's *criteria at
  stake* context current — a thin executor wrapper names the
  executing plan step and its criteria before each action, so a
  card the gate raises mid-action carries the step that raised it.
  The two terminal needs-attention surfaces are derived, not
  invented: a ``needs_human`` close is the escalation surface (the
  no-progress detector's record), and a grounding-error close is
  the clarification surface (the target the grounder refused to
  guess) — each quoting the run's own failure record.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from deskpilot.executor import DesktopExecutor, GatedExecutor
from deskpilot.grounder import AXGrounder, LayeredGrounder
from deskpilot.ledger import ConstraintLedger
from deskpilot.orchestrator import Orchestrator
from deskpilot.perception.ax import AXTreeProvider
from deskpilot.perception.service import PerceptionService
from deskpilot.planner import ModelPlanner, Planner
from deskpilot.providers.metering import MeteredProvider
from deskpilot.safety import RuleBasedSafetyGate, ScriptedApprover
from deskpilot.trace import RunFooter, RunHeader, StepRecord, TraceRecorder, load_trace
from deskpilot.trace_bridge import TraceFollower
from deskpilot.types import (
    Action,
    ActionKind,
    ActionResult,
    Budget,
    CostAccounting,
    FailureCategory,
    Outcome,
    Plan,
    RunResult,
    StateView,
    Task,
)
from deskpilot.ui_approver import ApprovalCard, UIApprover
from deskpilot.ui_state import (
    CriterionChip,
    RunDisplayState,
    criterion_chip,
    render_run,
    render_trace,
)
from deskpilot.verifier import ModelVerifier, StateVerifier
from evals.stage3_demo import NotesWorld, build_world

if TYPE_CHECKING:
    from collections.abc import Callable

    from deskpilot.executor import ActionExecutor
    from deskpilot.providers.base import ModelProvider
    from deskpilot.safety import Approver

PRACTICE_MODE_LINE = "Practice desktop — Accessibility not granted"
"""The Run mode line in the practice reality (DESIGN §9.2)."""

PRACTICE_HOST_LABEL = "practice desktop (fake backend)"
"""The host label UI runs record in their trace headers."""


class _CapturingPlanner(Protocol):
    """A planner that also captures its plans (the recording wrappers)."""

    @property
    def plans(self) -> list[Plan]:
        """Every plan the planner has returned, in order."""
        ...

    def decompose(self, task: Task, state: StateView, *, feedback: str | None = None) -> Plan:
        """Decompose ``task`` into a plan, capturing it on the way."""
        ...


class _RecordingPlanner:
    """A planner wrapper that captures every plan it returns.

    Transparent by construction: it delegates and returns the inner
    planner's plan unchanged, recording it on the way past, so the
    live view can display the plan — steps and criteria — the loop
    received. Replans are captured too; the display shows the latest.
    """

    def __init__(self, inner: Planner) -> None:
        """Wrap ``inner``; no plans captured yet."""
        self._inner = inner
        self.plans: list[Plan] = []

    def decompose(self, task: Task, state: StateView, *, feedback: str | None = None) -> Plan:
        """Delegate to the inner planner and capture its plan."""
        plan = self._inner.decompose(task, state, feedback=feedback)
        self.plans.append(plan)
        return plan


@dataclass(frozen=True, slots=True)
class PlanStepDisplay:
    """One planned step as the live view shows it (DESIGN §5.1).

    ``state`` is derived from the step's trace records so far:
    ``pending`` (no record yet), ``passed`` or ``failed`` (the
    latest in-loop verdict — advisory, per the display-truth rule;
    certification is the finish gate's alone).
    """

    index: int
    instruction: str
    target: str
    action_kind: str | None
    state: str
    criteria: tuple[CriterionChip, ...]


@dataclass(frozen=True, slots=True)
class CriterionCheck:
    """One criterion's check status in the live view.

    ``step_check`` is what the step's own verdict records say;
    ``gate_check`` is set once the finish gate has judged the plan
    as a whole. A criterion no check reached reads ``not checked``
    — the Aborted state's honesty rule (DESIGN §4.3) and every
    in-progress run's.
    """

    text: str
    step_instruction: str
    step_check: str
    gate_check: str | None


@dataclass(frozen=True, slots=True)
class AttentionCard:
    """A needs-attention surface (DESIGN §4.3, §7).

    Three causes, three cards: ``approval`` (the safety gate is
    asking, live — ``card`` carries the approver's own record),
    ``escalation`` (the run closed ``needs_human``: the no-progress
    detector's record), and ``clarification`` (the run closed on a
    grounding error: the target the grounder refused to guess).
    Bodies quote the run's records, never paraphrase them into
    different claims.
    """

    kind: str
    headline: str
    body: str
    criteria: tuple[str, ...] = ()
    card: ApprovalCard | None = None


@dataclass(frozen=True, slots=True)
class LiveRunState:
    """Everything the Run section renders about one UI run."""

    phase: str
    task_id: str
    instruction: str
    mode_line: str
    display: RunDisplayState | None
    plan_steps: tuple[PlanStepDisplay, ...]
    criteria_checks: tuple[CriterionCheck, ...]
    result: RunResult | None
    trace_path: Path | None
    attention: AttentionCard | None = None

    @property
    def cost(self) -> CostAccounting:
        """The run's cost so far (the footer's counts, §5.3)."""
        return self.display.cost if self.display is not None else CostAccounting()

    @property
    def cost_line(self) -> str:
        """The cost footer as one line: countable things only (§5.3)."""
        cost = self.cost
        steps = self.display.steps_taken if self.display is not None else 0
        return (
            f"Steps attempted: {steps} · Model calls: {cost.model_calls} · "
            f"Tokens: {cost.tokens_in} in / {cost.tokens_out} out · "
            f"Elapsed: {cost.wall_clock_s:.1f}s"
        )


class LiveRunController:
    """Drives one run for the live view; see the module docstring."""

    def __init__(
        self,
        *,
        task: Task,
        orchestrator: Orchestrator,
        trace_path: Path,
        planner_capture: _CapturingPlanner,
        stop_event: threading.Event,
        approver: Approver | None = None,
    ) -> None:
        """Assemble a controller over an already-wired orchestrator."""
        self._task = task
        self._orchestrator = orchestrator
        self._trace_path = trace_path
        self._capture = planner_capture
        self._stop_event = stop_event
        self._approver = approver
        self._follower = TraceFollower(trace_path)
        self._header: RunHeader | None = None
        self._steps: list[StepRecord] = []
        self._footer: RunFooter | None = None
        self._result: RunResult | None = None
        self._error: str | None = None
        self._thread: threading.Thread | None = None

    @property
    def task(self) -> Task:
        """The task this controller runs."""
        return self._task

    @property
    def error(self) -> str | None:
        """The worker thread's failure, if it escaped the loop."""
        return self._error

    def start(self) -> None:
        """Start the run on its worker thread."""
        if self._thread is not None:
            raise RuntimeError("a live run controller runs once")

        def drive() -> None:
            try:
                self._result = self._orchestrator.run(self._task)
            except Exception as exc:  # the loop is total; a raise here is a bug
                self._error = f"run thread failed: {exc!r}"

        self._thread = threading.Thread(target=drive, name="deskpilot-ui-run", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Ask the loop to stop (the orchestrator's ``abort_check``)."""
        self._stop_event.set()

    def join(self, timeout: float | None = None) -> None:
        """Wait for the worker thread to finish the run."""
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def done(self) -> bool:
        """Whether the worker thread has finished."""
        return self._thread is not None and not self._thread.is_alive()

    def poll(self) -> LiveRunState:
        """Drain the trace bridge and derive the current state."""
        for record in self._follower.poll():
            if isinstance(record, RunHeader):
                self._header = record
            elif isinstance(record, StepRecord):
                self._steps.append(record)
            else:
                self._footer = record
        return self.state

    @property
    def state(self) -> LiveRunState:
        """The current display state, from the records drained so far."""
        plan = self._capture.plans[-1] if self._capture.plans else None
        criteria = (
            tuple(criterion for step in plan.steps for criterion in step.success_criteria)
            if plan is not None
            else ()
        )
        display = (
            render_run(self._header, tuple(self._steps), self._footer, criteria=criteria)
            if self._header is not None
            else None
        )
        if self._thread is None:
            phase = "idle"
        elif not self.done:
            phase = "running"
        else:
            phase = "terminal"
        return LiveRunState(
            phase=phase,
            task_id=self._task.task_id,
            instruction=self._task.instruction,
            mode_line=PRACTICE_MODE_LINE,
            display=display,
            plan_steps=self._plan_steps(plan),
            criteria_checks=self._criteria_checks(plan),
            result=self._result,
            trace_path=self._trace_path if self._header is not None else None,
            attention=self._attention(display),
        )

    def _attention(self, display: RunDisplayState | None) -> AttentionCard | None:
        """The needs-attention surface for the current state, if any."""
        if isinstance(self._approver, UIApprover):
            card = self._approver.pending
            if card is not None:
                return AttentionCard(
                    kind="approval",
                    headline="Approval requested — " + (card.risk_label or "gated action"),
                    body=card.reason,
                    criteria=card.criteria,
                    card=card,
                )
        if self._result is None or display is None:
            return None
        if self._result.outcome is Outcome.NEEDS_HUMAN:
            return AttentionCard(
                kind="escalation",
                headline="Needs your judgement — the run stopped making progress",
                body=display.failure_note or "the run escalated to a human",
            )
        if (
            self._result.outcome is Outcome.FAILURE
            and display.failure_category is FailureCategory.GROUNDING_ERROR
        ):
            return AttentionCard(
                kind="clarification",
                headline="Needs information — a target could not be identified",
                body=display.failure_note or "a target could not be identified",
            )
        return None

    def _plan_steps(self, plan: Plan | None) -> tuple[PlanStepDisplay, ...]:
        if plan is None:
            return ()
        displays: list[PlanStepDisplay] = []
        for step in plan.steps:
            records = [
                record for record in self._steps if record.plan_instruction == step.instruction
            ]
            if not records:
                state = "pending"
            elif records[-1].verdict_passed:
                state = "passed"
            else:
                state = "failed"
            displays.append(
                PlanStepDisplay(
                    index=step.index,
                    instruction=step.instruction,
                    target=step.target,
                    action_kind=step.action.value if step.action is not None else None,
                    state=state,
                    criteria=tuple(criterion_chip(c) for c in step.success_criteria),
                )
            )
        return tuple(displays)

    def _criteria_checks(self, plan: Plan | None) -> tuple[CriterionCheck, ...]:
        if plan is None:
            return ()
        gate = next(
            (
                record
                for record in reversed(self._steps)
                if record.plan_instruction == "final verification (finish gate)"
            ),
            None,
        )
        gate_check = None
        if gate is not None:
            gate_check = "finish gate: passed" if gate.verdict_passed else "finish gate: REFUSED"
        checks: list[CriterionCheck] = []
        for step in plan.steps:
            records = [
                record for record in self._steps if record.plan_instruction == step.instruction
            ]
            if gate is not None:
                step_check = "checked — finish gate judged the plan as a whole"
            elif not records:
                step_check = "not checked"
            elif records[-1].verdict_passed:
                step_check = "checked — step verdict passed (advisory)"
            else:
                step_check = "checked — step verdict failed (advisory)"
            for criterion in step.success_criteria:
                checks.append(
                    CriterionCheck(
                        text=criterion,
                        step_instruction=step.instruction,
                        step_check=step_check,
                        gate_check=gate_check,
                    )
                )
        return tuple(checks)

    def feed_differences(self) -> tuple[str, ...]:
        """Diff the live feed against the sealed trace's rendering.

        The live view's feed, accumulated record by record through
        the bridge, must equal the feed the shared view model
        derives from the sealed trace — the BUILD_PLAN's *feed ≡
        trace* acceptance check, as a function the tests call.
        """
        if self._footer is None or self._header is None:
            return ("run is not sealed yet; no sealed feed to diff against",)
        live = self.state.display
        sealed = render_trace(load_trace(self._trace_path), criteria=self.state_criteria())
        if live is None:
            return ("live display state is missing",)
        differences: list[str] = []
        if len(live.feed) != len(sealed.feed):
            differences.append(
                f"feed length differs: live {len(live.feed)} vs sealed {len(sealed.feed)}"
            )
        for index, (live_entry, sealed_entry) in enumerate(
            zip(live.feed, sealed.feed, strict=False)
        ):
            if live_entry != sealed_entry:
                differences.append(
                    f"feed entry {index} differs: live {live_entry!r} vs sealed {sealed_entry!r}"
                )
        if live.badge != sealed.badge or live.headline != sealed.headline:
            differences.append(
                f"terminal rendering differs: live {live.badge!r}/{live.headline!r} "
                f"vs sealed {sealed.badge!r}/{sealed.headline!r}"
            )
        return tuple(differences)

    def state_criteria(self) -> tuple[str, ...]:
        """The latest plan's criteria, in plan order."""
        if not self._capture.plans:
            return ()
        plan = self._capture.plans[-1]
        return tuple(criterion for step in plan.steps for criterion in step.success_criteria)


class _ApproverContextExecutor:
    """Names the executing step to the UI approver, per action.

    The gated executor raises approval requests from inside
    ``execute``; the card's *criteria at stake* are the executing
    plan step's criteria. This wrapper — which sits outside the
    gated executor and changes nothing about gating — finds the
    step whose instruction the action carries, sets the approver's
    context from it, and clears the context when the action
    returns. An action no plan step matches gets no context: the
    card then shows no criteria rather than another step's.
    """

    def __init__(
        self, inner: GatedExecutor, approver: UIApprover, capture: _CapturingPlanner
    ) -> None:
        """Wrap ``inner``; context comes from ``capture``'s latest plan."""
        self._inner = inner
        self._approver = approver
        self._capture = capture

    def executable_action_kinds(self) -> tuple[ActionKind, ...]:
        """The wrapped executor's declared kinds."""
        return self._inner.executable_action_kinds()

    def execute(self, action: Action) -> ActionResult:
        """Set the approver context, execute, clear the context."""
        step = None
        if self._capture.plans:
            step = next(
                (
                    candidate
                    for candidate in self._capture.plans[-1].steps
                    if candidate.instruction == action.description
                ),
                None,
            )
        if step is not None:
            self._approver.set_context(step.instruction, step.success_criteria)
        else:
            self._approver.clear_context()
        try:
            return self._inner.execute(action)
        finally:
            self._approver.clear_context()


def build_practice_controller(
    *,
    task: Task,
    out_dir: Path,
    provider: ModelProvider,
    approver: Approver | None = None,
    budget: Budget | None = None,
    broken_save: bool = False,
    step_verifier: str = "model",
    provider_id: str = "ollama",
    plan_feedback: Callable[[Plan], None] | None = None,
) -> LiveRunController:
    """Wire a controller over the practice desktop (the notes world).

    The wiring mirrors the Stage 3 live smoke's loop — model
    planner, advisory model step verifier, deterministic finish
    gate — with the provider injected and the desktop the fake
    backend. ``step_verifier="state"`` wires the deterministic
    verifier in both seats (the scripted scenarios' shape).
    ``approver`` defaults to the smoke programme's scripted
    approve-all; the window binds the UI approver (U3) instead. No
    component is substituted silently: what is passed is what runs.
    """
    world: NotesWorld = build_world(broken_save=broken_save)
    metered = MeteredProvider(provider)
    recording = _RecordingPlanner(
        ModelPlanner(metered, executable_action_kinds=_executable_kinds(world))
    )
    planner: _CapturingPlanner = (
        _FeedbackPlanner(recording, plan_feedback) if plan_feedback is not None else recording
    )
    capture: _CapturingPlanner = planner
    gate = RuleBasedSafetyGate(approver or ScriptedApprover(True))
    desktop = DesktopExecutor(ax_backend=world)
    gated = GatedExecutor(desktop, gate)
    executor: ActionExecutor = (
        _ApproverContextExecutor(gated, approver, capture)
        if isinstance(approver, UIApprover)
        else gated
    )
    service = PerceptionService((AXTreeProvider(world),))
    stop_event = threading.Event()
    verifier: ModelVerifier | StateVerifier = (
        ModelVerifier(metered) if step_verifier == "model" else StateVerifier(world)
    )
    orchestrator = Orchestrator(
        planner=planner,
        perception=service,
        grounder=LayeredGrounder(AXGrounder(world)),
        safety_gate=gate,
        executor=executor,
        verifier=verifier,
        finish_verifier=StateVerifier(world),
        ledger=ConstraintLedger(snapshot_source=world.last_snapshot),
        recorder=TraceRecorder(out_dir / "trace.jsonl"),
        budget=budget or Budget(max_steps=50, max_wall_clock_s=900.0, no_progress_window=4),
        abort_check=stop_event.is_set,
        cost_meter=metered,
        provider_id=provider_id,
        model_id=provider.capabilities.model_id,
        host=PRACTICE_HOST_LABEL,
    )
    return LiveRunController(
        task=task,
        orchestrator=orchestrator,
        trace_path=out_dir / "trace.jsonl",
        planner_capture=capture,
        stop_event=stop_event,
        approver=approver,
    )


class _FeedbackPlanner:
    """A capture wrapper that also reports each plan to a callback.

    The window's plan display refreshes on poll, so this exists for
    callers (tests, future surfaces) that need the plan the moment
    it exists rather than at the next bridge drain.
    """

    def __init__(self, inner: _RecordingPlanner, callback: Callable[[Plan], None]) -> None:
        """Wrap the recording planner with a plan callback."""
        self._inner = inner
        self._callback = callback

    @property
    def plans(self) -> list[Plan]:
        """The wrapped capture's plans."""
        return self._inner.plans

    def decompose(self, task: Task, state: StateView, *, feedback: str | None = None) -> Plan:
        """Delegate, capture, and report the plan."""
        plan = self._inner.decompose(task, state, feedback=feedback)
        self._callback(plan)
        return plan


def _executable_kinds(world: NotesWorld) -> tuple[ActionKind, ...]:
    """The practice executor's declared action kinds."""
    desktop = DesktopExecutor(ax_backend=world)
    return desktop.executable_action_kinds()


__all__ = [
    "PRACTICE_HOST_LABEL",
    "PRACTICE_MODE_LINE",
    "AttentionCard",
    "CriterionCheck",
    "LiveRunController",
    "LiveRunState",
    "PlanStepDisplay",
    "build_practice_controller",
]
