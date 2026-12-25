"""The orchestrator: DeskPilot's thin perceive-plan-act-verify loop.

The orchestrator owns the loop and nothing else. It holds no planning,
grounding or verification logic of its own — each concern belongs to a
component behind an interface, injected at construction, so every
component can be tested and replaced in isolation. Component hierarchy
above the loop is deliberately absent: the strongest open design
removed it and gained measurably (README, Architecture).

The loop, as implemented in Stage 3:

1. Seed the constraint ledger from the task; perceive; plan;
   validate the plan's criteria (below).
2. Per plan step, per attempt (two attempts, then one whole-plan
   replan, then the step fails the run):
   perceive → check ledger violations → ground the step's target →
   refuse — recorded, before any execution — a planned action the
   resolved element does not offer → execute through the injected
   executor stack (in real wiring the
   Stage 2 ``GatedExecutor`` over ``DesktopExecutor``, so every action
   is risk-gated and stale-state-guarded) → perceive again → check
   violations → feed the no-progress detector → verify the step's
   criteria against the fresh state.
3. Close only through the **finish gate**: after the last step, the
   finish verifier (the step verifier unless a distinct one is wired)
   re-checks *every* criterion of the plan against the final state.
   The loop claims success only when that gate passes — a component's
   say-so, including a model verifier's, is never sufficient. The
   gate also enforces **criteria sufficiency**: a plan whose
   criteria contain no positive state assertion is refused
   certification however its criteria check out, because
   absence-only criteria can all hold where the task's effect never
   happened (see :mod:`deskpilot.verifier` for the rule's rationale
   and its documented delete-task resolution). Every gate verdict
   also records the plan's criteria relevance — its durable-effect
   coverage of its state-changing steps — as accounting beside
   the criteria mix; the record, not a second rule, is what the
   relevance measurement is built from.

Before any step runs, every plan — the initial plan and every
replan — passes **plan-time criteria validation**
(:func:`deskpilot.verifier.validate_plan_criteria`): a
deterministic check of the plan's criteria, written to the trace
as its own record, that rejects a plan whose state-changing
steps would be certified on absence alone (and any plan carrying
no positive assertion at all) *before the first action
executes*. A rejected plan earns the planner exactly one re-plan
with the rejection's named gaps as feedback; a second rejection
ends the run as a planning failure — no execution on an
uncertifiable plan, ever. Validation never invents criteria and
never rewrites the plan: it is a gate on criteria quality,
upstream of execution, where the finish gate's sufficiency rule
is the same floor enforced downstream at certification, and the
plan's criteria relevance is recorded at validation time exactly
as the gate records it.

A caller may supply ``abort_check`` — the UI's Stop button is the
first consumer — a zero-argument callable the loop consults before
each step attempt and again before the finish gate. When it reports
True the loop closes the run as :attr:`Outcome.ABORTED` with the
stop recorded as the failure note; criteria the gate never reached
stay unchecked, and the display layer marks them *not checked*
(DESIGN §4.3, Aborted). The check is cooperative and polled, never
an interruption: an action already executing finishes, and its
record is written, before the stop takes effect.

With a recorder supplied, the orchestrator is the trace's writer: one
step record per loop step (plus one for the finish gate), carrying the
plan instruction, the grounded target and its layer, the action, the
observed diff, the verdict and the step's cost — the fields the
:class:`~deskpilot.trace.StepRecord` schema exists for. Drivers that
use an executor *outside* the loop record through
:class:`~deskpilot.executor.RecordingExecutor` instead. At seal time
the ledger artefact is written beside the trace.

The loop is total over component failures: a planner, perception,
grounder, executor or verifier that raises is recorded as the failure
it is (labelled, in the trace and the result), never propagated and
never papered over.
"""

from __future__ import annotations

import itertools
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from deskpilot.grounder import GroundingError
from deskpilot.planner import PlanError
from deskpilot.progress import NoProgressDetector, StepObservation, action_key
from deskpilot.trace import RunFooter, RunHeader, StepRecord
from deskpilot.types import (
    Action,
    ActionKind,
    Budget,
    CostAccounting,
    FailureCategory,
    FailureLabel,
    GroundedTarget,
    Outcome,
    Plan,
    RunResult,
    StateView,
    Task,
    Verdict,
)
from deskpilot.verifier import criteria_mix, plan_criteria_relevance, validate_plan_criteria

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from deskpilot.executor import ActionExecutor
    from deskpilot.grounder import Grounder
    from deskpilot.ledger import ConstraintLedger
    from deskpilot.perception.service import PerceptionService
    from deskpilot.planner import Planner
    from deskpilot.providers.metering import MeteredProvider
    from deskpilot.safety import SafetyGate
    from deskpilot.trace import TraceRecorder
    from deskpilot.verifier import PlanValidation, Verifier

_MAX_STEP_ATTEMPTS = 2
"""Attempts per plan step before the step is declared failed.

One retry after a fresh perception: enough for a transient miss (a
window still settling, a target that appeared a beat late), few enough
that a genuinely stuck step reaches the replan — and the no-progress
detector — quickly.
"""

_VALIDATION_INSTRUCTION = "plan validation"
"""The plan instruction of a plan-time validation trace record.

The eval harness keys on this literal to split validation records
out of a trace's step records, exactly as it keys on the finish
gate's instruction.
"""


def _validation_reason(attempt: int, validation: PlanValidation) -> str:
    """The trace record text of one plan-time validation.

    Carries the decision, the named gaps on a rejection, and the
    plan's criteria mix and relevance in the same parenthesised
    forms the finish gate records, so the summarizer reads a
    validation record with the same parsers it reads a gate
    record with.
    """
    mix = validation.mix
    relevance = validation.relevance
    suffix = (
        f" (criteria mix: positive={mix['positive']}, absence={mix['absence']}, "
        f"uncheckable={mix['uncheckable']})"
        f" (criteria relevance: durable criteria={relevance['durable_criteria']}, "
        f"state-changing steps={relevance['state_changing_steps']}, "
        f"covered steps={relevance['covered_steps']})"
    )
    if validation.valid:
        return f"plan validated (attempt {attempt}): no criteria gaps{suffix}"
    return (
        f"plan rejected at plan-time criteria validation (attempt {attempt}): "
        + "; ".join(validation.gaps)
        + suffix
    )


def _now_iso() -> str:
    """The current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def _add_cost(total: CostAccounting, delta: CostAccounting) -> CostAccounting:
    """Sum two cost accountings, field by field."""
    return CostAccounting(
        model_calls=total.model_calls + delta.model_calls,
        tokens_in=total.tokens_in + delta.tokens_in,
        tokens_out=total.tokens_out + delta.tokens_out,
        cost_usd=total.cost_usd + delta.cost_usd,
        wall_clock_s=total.wall_clock_s + delta.wall_clock_s,
    )


def _cost_delta(
    before: CostAccounting, after: CostAccounting, wall_clock_s: float
) -> CostAccounting:
    """The cost between two meter snapshots, with measured wall time."""
    return CostAccounting(
        model_calls=after.model_calls - before.model_calls,
        tokens_in=after.tokens_in - before.tokens_in,
        tokens_out=after.tokens_out - before.tokens_out,
        cost_usd=after.cost_usd - before.cost_usd,
        wall_clock_s=wall_clock_s,
    )


def _ax_action_name(kind: ActionKind, target: GroundedTarget, text: str | None) -> str | None:
    """The AX action name an action of ``kind`` would dispatch on ``target``.

    ``ax_action`` dispatches its payload text, defaulting to
    ``"AXPress"`` (the executor's own default). A coordinate-less
    ``click`` on an AX target dispatches ``"AXPress"`` through the
    executor's fallback. Every other kind dispatches no AX action
    name against the element — raw input, value setting and waiting
    are not offered-action dispatches in the AX model — and returns
    ``None``.
    """
    if kind is ActionKind.AX_ACTION:
        return text or "AXPress"
    if kind is ActionKind.CLICK and target.ax_path is not None and target.x is None:
        return "AXPress"
    return None


class Orchestrator:
    """Runs tasks by driving the injected components in a fixed loop."""

    def __init__(
        self,
        *,
        planner: Planner,
        perception: PerceptionService,
        grounder: Grounder,
        safety_gate: SafetyGate,
        executor: ActionExecutor,
        verifier: Verifier,
        ledger: ConstraintLedger,
        recorder: TraceRecorder | None = None,
        budget: Budget | None = None,
        abort_check: Callable[[], bool] | None = None,
        finish_verifier: Verifier | None = None,
        cost_meter: MeteredProvider | None = None,
        provider_id: str = "unknown",
        model_id: str = "unknown",
        host: str = "local",
    ) -> None:
        """Wire the loop from its components.

        Args:
            planner: Decomposes tasks into criteria-bearing steps.
            perception: Captures state views for planning and checking.
            grounder: Resolves step targets to actionable locations.
            safety_gate: The gate the executor stack was built with;
                held for the wiring's completeness — gating itself
                happens inside the executor stack (Stage 2's
                ``GatedExecutor``), so a denied action never dispatches.
            executor: Performs actions and reports observed diffs.
            verifier: Judges step criteria against captured state.
            ledger: The run's constraint ledger.
            recorder: Trace recorder; when omitted, runs are untraced
                (the eval harness always supplies one).
            budget: Runaway protection; defaults to :class:`Budget`.
            abort_check: Optional cooperative stop, consulted before
                each step attempt and before the finish gate; when it
                reports True the run closes :attr:`Outcome.ABORTED`.
                The UI's Stop button is the consumer (DESIGN §4.3).
            finish_verifier: The verifier of the finish gate, when a
                distinct one is wired (the deterministic wiring puts a
                state verifier here even when steps are model-judged);
                defaults to ``verifier``.
            cost_meter: A metered provider whose snapshots price each
                step; without one, step costs carry wall-clock time only.
            provider_id: Recorded in the trace header.
            model_id: Recorded in the trace header.
            host: Recorded in the trace header.
        """
        self._planner = planner
        self._perception = perception
        self._grounder = grounder
        self._safety_gate = safety_gate
        self._executor = executor
        self._verifier = verifier
        self._ledger = ledger
        self._recorder = recorder
        self._budget = budget if budget is not None else Budget()
        self._abort_check = abort_check
        self._finish_verifier = finish_verifier
        self._cost_meter = cost_meter
        self._provider_id = provider_id
        self._model_id = model_id
        self._host = host

    @property
    def budget(self) -> Budget:
        """The budget every run of this orchestrator is held to."""
        return self._budget

    def run(self, task: Task) -> RunResult:
        """Run ``task`` to a verified outcome and report the result.

        The loop: perceive, plan, then per step — ground, gate (inside
        the executor stack), execute, observe, verify — closing only
        when the finish gate passes. See the module docstring for the
        full contract, including how failures are labelled.
        """
        started = time.monotonic()
        recorder = self._recorder
        if recorder is not None:
            recorder.start(
                RunHeader(
                    task_id=task.task_id,
                    instruction=task.instruction,
                    provider_id=self._provider_id,
                    model_id=self._model_id,
                    host=self._host,
                    started_at=_now_iso(),
                    config={"stage": "3"},
                )
            )
        for constraint in task.constraints:
            self._ledger.add_constraint(constraint)
        try:
            outcome, failure, steps_taken, cost = self._drive(task, started)
            if self._cost_meter is not None:
                # The meter is run-scoped: its snapshot is the run's
                # true model cost, planning included. (Step records
                # carry per-step deltas; the planning call precedes
                # the first step, so only the footer can hold it.)
                metered = self._cost_meter.snapshot()
                total_cost = CostAccounting(
                    model_calls=metered.model_calls,
                    tokens_in=metered.tokens_in,
                    tokens_out=metered.tokens_out,
                    cost_usd=metered.cost_usd,
                    wall_clock_s=time.monotonic() - started,
                )
            else:
                total_cost = CostAccounting(
                    model_calls=cost.model_calls,
                    tokens_in=cost.tokens_in,
                    tokens_out=cost.tokens_out,
                    cost_usd=cost.cost_usd,
                    wall_clock_s=time.monotonic() - started,
                )
            trace_path: str | None = None
            if recorder is not None:
                recorder.seal(
                    RunFooter(
                        outcome=outcome,
                        steps_taken=steps_taken,
                        cost=total_cost,
                        failure=failure,
                        finished_at=_now_iso(),
                    )
                )
                self._ledger.save(recorder.path.parent / "ledger.json")
                trace_path = str(recorder.path)
            return RunResult(
                task_id=task.task_id,
                outcome=outcome,
                steps_taken=steps_taken,
                cost=total_cost,
                failure=failure,
                trace_path=trace_path,
            )
        finally:
            if recorder is not None:
                recorder.close()

    # -- the loop itself ---------------------------------------------------

    def _drive(
        self, task: Task, started: float
    ) -> tuple[Outcome, FailureLabel | None, int, CostAccounting]:
        """Drive the loop; return (outcome, failure, steps, cost)."""
        budget = self._budget
        detector = NoProgressDetector(window=budget.no_progress_window)
        indices = itertools.count()
        run_cost = CostAccounting()
        steps_taken = 0

        def record(step_record: StepRecord) -> None:
            if self._recorder is not None:
                self._recorder.append_step(step_record)

        try:
            state = self._perception.capture()
        except Exception as exc:
            return (
                Outcome.FAILURE,
                FailureLabel(
                    FailureCategory.EXECUTION_ERROR,
                    note=f"perception failed before planning: {exc}",
                ),
                steps_taken,
                run_cost,
            )
        plan, plan_failure = self._plan(task, state, record=record, indices=indices)
        if plan is None:
            return Outcome.FAILURE, plan_failure, steps_taken, run_cost

        replan_used = False
        unresolved_failure: FailureLabel | None = None
        step_pos = 0
        while step_pos < len(plan.steps):
            step = plan.steps[step_pos]
            step_done = False
            step_first_failure: FailureLabel | None = None
            attempts = 0
            while attempts < _MAX_STEP_ATTEMPTS and not step_done:
                attempts += 1
                if self._abort_check is not None and self._abort_check():
                    return (
                        Outcome.ABORTED,
                        FailureLabel(
                            FailureCategory.UNKNOWN,
                            step.index,
                            "run stopped by the user before this step executed; "
                            "criteria not yet checked stay unchecked",
                        ),
                        steps_taken,
                        run_cost,
                    )
                if steps_taken >= budget.max_steps:
                    return (
                        Outcome.ABORTED,
                        FailureLabel(
                            FailureCategory.UNKNOWN,
                            step.index,
                            f"step budget exhausted ({budget.max_steps} actions)",
                        ),
                        steps_taken,
                        run_cost,
                    )
                if time.monotonic() - started > budget.max_wall_clock_s:
                    return (
                        Outcome.ABORTED,
                        FailureLabel(
                            FailureCategory.UNKNOWN,
                            step.index,
                            "wall-clock budget exhausted",
                        ),
                        steps_taken,
                        run_cost,
                    )
                try:
                    state = self._perception.capture()
                except Exception as exc:
                    return (
                        Outcome.FAILURE,
                        FailureLabel(
                            FailureCategory.EXECUTION_ERROR,
                            step.index,
                            f"perception failed: {exc}",
                        ),
                        steps_taken,
                        run_cost,
                    )
                violations = self._ledger.violations(state)
                if violations:
                    record(
                        StepRecord(
                            step_index=next(indices),
                            state_summary=state.summary,
                            ax_revision=state.ax_revision,
                            plan_instruction=step.instruction,
                            verdict_passed=False,
                            verdict_reason=(
                                "constraint violated before acting: " + "; ".join(violations)
                            ),
                        )
                    )
                    return (
                        Outcome.FAILURE,
                        FailureLabel(
                            FailureCategory.CONSTRAINT_VIOLATION,
                            step.index,
                            "; ".join(violations),
                        ),
                        steps_taken,
                        run_cost,
                    )
                target_description = step.target or step.instruction
                try:
                    target = self._grounder.resolve(target_description, state)
                except GroundingError as exc:
                    record(
                        StepRecord(
                            step_index=next(indices),
                            state_summary=state.summary,
                            ax_revision=state.ax_revision,
                            plan_instruction=step.instruction,
                            target_description=target_description,
                            grounding_path=exc.resolution_path,
                            diff_summary=f"grounding failed: {exc}",
                            verdict_passed=False,
                            verdict_reason=str(exc),
                        )
                    )
                    if step_first_failure is None:
                        step_first_failure = FailureLabel(
                            FailureCategory.GROUNDING_ERROR, step.index, str(exc)
                        )
                    continue
                kind = step.action or (
                    ActionKind.TYPE_TEXT if step.text is not None else ActionKind.AX_ACTION
                )
                action_name = _ax_action_name(kind, target, step.text)
                if (
                    action_name is not None
                    and target.element_actions is not None
                    and action_name not in target.element_actions
                ):
                    # Actionability, checked at ground time: the
                    # element resolved, but it does not offer the
                    # action the plan would dispatch on it. Refuse
                    # here — recorded, naming the mismatch — rather
                    # than spending executions on an impossible
                    # action (generation 3 pressed AXPress on a
                    # read-only status text four times). The step
                    # fails without a retry: the mismatch is a fact
                    # about this plan and this element, not a
                    # transient miss; the whole-plan replan remains
                    # the planner's remedy. The executor keeps its
                    # own refusal as the second net.
                    offered = ", ".join(target.element_actions) or "no actions"
                    message = (
                        f"planned action {action_name!r} is not offered by the resolved "
                        f"element at {target.ax_path} (it offers: {offered}); "
                        "refusing before execution"
                    )
                    record(
                        StepRecord(
                            step_index=next(indices),
                            state_summary=state.summary,
                            ax_revision=state.ax_revision,
                            plan_instruction=step.instruction,
                            target_description=target.description,
                            grounding_layer=target.layer.value,
                            grounding_path=target.resolution_path,
                            action_kind=kind.value,
                            action_description=step.instruction,
                            diff_summary=f"actionability refused: {message}",
                            verdict_passed=False,
                            verdict_reason=message,
                        )
                    )
                    if step_first_failure is None:
                        step_first_failure = FailureLabel(
                            FailureCategory.GROUNDING_ERROR, step.index, message
                        )
                    break
                action = Action(
                    kind=kind,
                    target=target,
                    text=step.text,
                    based_on_revision=state.ax_revision,
                    description=step.instruction,
                )
                meter_before = self._cost_meter.snapshot() if self._cost_meter is not None else None
                step_started = time.monotonic()
                result = self._executor.execute(action)
                steps_taken += 1
                step_wall = time.monotonic() - step_started
                if meter_before is not None and self._cost_meter is not None:
                    step_cost = _cost_delta(meter_before, self._cost_meter.snapshot(), step_wall)
                else:
                    step_cost = CostAccounting(wall_clock_s=step_wall)
                run_cost = _add_cost(run_cost, step_cost)
                try:
                    after = self._perception.capture()
                except Exception as exc:
                    record(
                        StepRecord(
                            step_index=next(indices),
                            state_summary=state.summary,
                            ax_revision=state.ax_revision,
                            plan_instruction=step.instruction,
                            target_description=target.description,
                            grounding_layer=target.layer.value,
                            grounding_path=target.resolution_path,
                            action_kind=kind.value,
                            action_description=step.instruction,
                            diff_changed=result.diff.changed,
                            diff_summary=result.diff.summary,
                            verdict_passed=False,
                            verdict_reason=f"perception failed after the action: {exc}",
                            cost=step_cost,
                        )
                    )
                    return (
                        Outcome.FAILURE,
                        FailureLabel(
                            FailureCategory.EXECUTION_ERROR,
                            step.index,
                            f"perception failed after the action: {exc}",
                        ),
                        steps_taken,
                        run_cost,
                    )
                escalated = detector.observe(
                    StepObservation(
                        key=action_key(kind.value, target.description, step.instruction),
                        revision_before=state.ax_revision,
                        revision_after=after.ax_revision,
                        diff_changed=result.diff.changed,
                    )
                )
                violations_after = self._ledger.violations(after)
                if violations_after:
                    verdict = Verdict(
                        passed=False,
                        reason=(
                            "constraint violated by the action's effect: "
                            + "; ".join(violations_after)
                        ),
                    )
                elif not result.ok:
                    verdict = Verdict(
                        passed=False,
                        reason=f"action failed: {result.error or result.diff.summary}",
                    )
                else:
                    try:
                        verdict = self._verifier.verify(step.success_criteria, after)
                    except Exception as exc:
                        verdict = Verdict(passed=False, reason=f"verifier failed: {exc}")
                record(
                    StepRecord(
                        step_index=next(indices),
                        state_summary=after.summary,
                        ax_revision=state.ax_revision,
                        plan_instruction=step.instruction,
                        target_description=target.description,
                        grounding_layer=target.layer.value,
                        grounding_path=target.resolution_path,
                        action_kind=kind.value,
                        action_description=step.instruction,
                        diff_changed=result.diff.changed,
                        diff_summary=result.diff.summary or (result.error or ""),
                        verdict_passed=verdict.passed,
                        verdict_reason=verdict.reason or "; ".join(verdict.evidence),
                        cost=step_cost,
                    )
                )
                if violations_after:
                    return (
                        Outcome.FAILURE,
                        FailureLabel(
                            FailureCategory.CONSTRAINT_VIOLATION,
                            step.index,
                            "; ".join(violations_after),
                        ),
                        steps_taken,
                        run_cost,
                    )
                attempt_failure: FailureLabel | None = None
                if not result.ok:
                    if result.error == "approval_denied":
                        category = FailureCategory.HUMAN_DENIED
                    elif result.error is not None and "stale" in result.error:
                        category = FailureCategory.STALE_STATE
                    else:
                        category = FailureCategory.EXECUTION_ERROR
                    attempt_failure = FailureLabel(
                        category, step.index, result.error or result.diff.summary
                    )
                elif not verdict.passed:
                    # The action executed; the step's independent
                    # verdict did not pass. That is a verification
                    # failure (project taxonomy extension in
                    # deskpilot.types), not a planning error.
                    attempt_failure = FailureLabel(
                        FailureCategory.VERIFICATION_FAILURE,
                        step.index,
                        f"step criteria unmet after the action: {verdict.reason}",
                    )
                if escalated:
                    primary = unresolved_failure or step_first_failure or attempt_failure
                    if primary is None or primary.category is FailureCategory.NO_PROGRESS:
                        primary = FailureLabel(
                            FailureCategory.NO_PROGRESS,
                            step.index,
                            "no progress: the same action left the observed state "
                            f"unchanged {detector.window} times; escalating to a human "
                            "instead of retrying",
                        )
                    else:
                        # Earliest-failure rule: the escalation is a
                        # secondary fact, never a replacement primary.
                        secondary = primary.secondary_categories
                        if FailureCategory.NO_PROGRESS not in secondary:
                            secondary = (*secondary, FailureCategory.NO_PROGRESS)
                        primary = FailureLabel(
                            primary.category,
                            primary.step_index,
                            primary.note + "; no-progress escalation followed this earliest "
                            "unresolved failure",
                            secondary,
                        )
                    return Outcome.NEEDS_HUMAN, primary, steps_taken, run_cost
                if verdict.passed:
                    self._ledger.record_fact(f"step {step.index} verified: {step.instruction}")
                    step_done = True
                elif attempt_failure is not None and step_first_failure is None:
                    step_first_failure = attempt_failure
            if step_done:
                step_pos += 1
                continue
            if step_first_failure is not None and unresolved_failure is None:
                unresolved_failure = step_first_failure
            if not replan_used:
                replan_used = True
                try:
                    fresh = self._perception.capture()
                except Exception as exc:
                    return (
                        Outcome.FAILURE,
                        FailureLabel(
                            FailureCategory.EXECUTION_ERROR,
                            step.index,
                            f"perception failed while replanning: {exc}",
                        ),
                        steps_taken,
                        run_cost,
                    )
                new_plan, replan_failure = self._plan(task, fresh, record=record, indices=indices)
                if new_plan is None:
                    return Outcome.FAILURE, replan_failure, steps_taken, run_cost
                plan = new_plan
                step_pos = 0
                continue
            return (
                Outcome.FAILURE,
                unresolved_failure
                or step_first_failure
                or FailureLabel(
                    FailureCategory.PLANNING_ERROR, step.index, "step failed without a verdict"
                ),
                steps_taken,
                run_cost,
            )

        # -- the finish gate ------------------------------------------------
        if self._abort_check is not None and self._abort_check():
            return (
                Outcome.ABORTED,
                FailureLabel(
                    FailureCategory.UNKNOWN,
                    note="run stopped by the user before the finish gate; "
                    "the plan's criteria were not certified",
                ),
                steps_taken,
                run_cost,
            )
        try:
            final_state = self._perception.capture()
        except Exception as exc:
            return (
                Outcome.FAILURE,
                FailureLabel(
                    FailureCategory.EXECUTION_ERROR,
                    note=f"perception failed at the finish gate: {exc}",
                ),
                steps_taken,
                run_cost,
            )
        gate = self._finish_verifier if self._finish_verifier is not None else self._verifier
        all_criteria = tuple(
            criterion for plan_step in plan.steps for criterion in plan_step.success_criteria
        )
        # Criteria sufficiency, judged before the gate verifier runs:
        # a plan whose criteria contain no positive state assertion
        # may not be certified a success, however those criteria
        # themselves check out — absence-only criteria can all hold
        # in a world where the task's effect never happened
        # (generation 4's broken-Save false success: the only
        # save-related criterion tested that no delete-confirmation
        # dialog was present). The refusal is the gate's own verdict
        # — recorded, labelled verification_gap like every
        # finish-gate refusal — and every gate verdict, pass or
        # refusal, carries the criteria mix in its reason, so the
        # sealed trace holds the run's criteria accounting exactly
        # as it holds its criteria resolution. The rule and its
        # rationale (including the delete-task tension and its
        # documented resolution) live in deskpilot.verifier.
        # Beside the mix, the verdict also records the plan's
        # criteria *relevance* — how many of its state-changing
        # steps carry a durable-effect criterion — computed from
        # the same plan. Relevance is accounting, not a second
        # rule: the sufficiency decision above is unchanged by it.
        # It is recorded because form alone certified a false
        # success twice (generations 4 and 5: a positive live-
        # content criterion on a world whose note was never
        # saved), and the record is where the measurement lives.
        mix = criteria_mix(all_criteria)
        mix_suffix = (
            f" (criteria mix: positive={mix['positive']}, absence={mix['absence']}, "
            f"uncheckable={mix['uncheckable']})"
        )
        relevance = plan_criteria_relevance(plan.steps)
        relevance_suffix = (
            f" (criteria relevance: durable criteria={relevance['durable_criteria']}, "
            f"state-changing steps={relevance['state_changing_steps']}, "
            f"covered steps={relevance['covered_steps']})"
        )
        if mix["positive"] == 0:
            if all_criteria:
                gap = (
                    f"criteria insufficiency: none of the plan's {len(all_criteria)} "
                    "criteria is a positive state assertion; success cannot be "
                    "certified on absence-only criteria — nothing in the plan "
                    "positively tests a state the task was to bring about"
                )
            else:
                gap = (
                    "criteria insufficiency: the plan carries no success criteria "
                    "at all; there is no positive state assertion to certify"
                )
            final_verdict = Verdict(passed=False, reason=gap + mix_suffix + relevance_suffix)
        else:
            try:
                gate_verdict = gate.verify(all_criteria, final_state)
            except Exception as exc:
                gate_verdict = Verdict(passed=False, reason=f"finish gate verifier failed: {exc}")
            base_reason = gate_verdict.reason or "; ".join(gate_verdict.evidence)
            final_verdict = Verdict(
                passed=gate_verdict.passed,
                evidence=gate_verdict.evidence,
                reason=base_reason + mix_suffix + relevance_suffix,
            )
        record(
            StepRecord(
                step_index=next(indices),
                state_summary=final_state.summary,
                ax_revision=final_state.ax_revision,
                plan_instruction="final verification (finish gate)",
                verdict_passed=final_verdict.passed,
                verdict_reason=final_verdict.reason or "; ".join(final_verdict.evidence),
            )
        )
        if final_verdict.passed:
            return Outcome.SUCCESS, None, steps_taken, run_cost
        return (
            Outcome.FAILURE,
            FailureLabel(
                FailureCategory.VERIFICATION_GAP,
                note=f"finish gate refused completion: {final_verdict.reason}",
            ),
            steps_taken,
            run_cost,
        )

    def _plan(
        self,
        task: Task,
        state: StateView,
        *,
        record: Callable[[StepRecord], None],
        indices: Iterator[int],
    ) -> tuple[Plan | None, FailureLabel | None]:
        """Decompose ``task`` and validate the plan's criteria.

        Returns (plan, None) or (None, failure label). Every plan
        the planner produces — the initial plan and every replan —
        passes plan-time criteria validation
        (:func:`deskpilot.verifier.validate_plan_criteria`) before
        anything executes, and each validation is written to the
        trace as its own record. A rejected plan earns the planner
        exactly one re-plan, with the rejection's named gaps as
        feedback; a second rejection returns a planning failure —
        no execution on an uncertifiable plan, ever. A planner
        that raises, or returns a plan with no steps, fails as it
        always has, without a validation record: there is no plan
        to validate.
        """
        feedback: str | None = None
        gaps: tuple[str, ...] = ()
        for attempt in (1, 2):
            try:
                plan = self._planner.decompose(task, state, feedback=feedback)
            except PlanError as exc:
                return None, FailureLabel(FailureCategory.PLANNING_ERROR, note=str(exc))
            except Exception as exc:
                return None, FailureLabel(
                    FailureCategory.MODEL_FAILURE, note=f"planner failed: {exc}"
                )
            if not plan.steps:
                return None, FailureLabel(
                    FailureCategory.PLANNING_ERROR,
                    note="planner returned a plan with no steps",
                )
            validation = validate_plan_criteria(plan.steps)
            record(
                StepRecord(
                    step_index=next(indices),
                    state_summary=state.summary,
                    ax_revision=state.ax_revision,
                    plan_instruction=_VALIDATION_INSTRUCTION,
                    verdict_passed=validation.valid,
                    verdict_reason=_validation_reason(attempt, validation),
                )
            )
            if validation.valid:
                return plan, None
            gaps = validation.gaps
            feedback = "; ".join(gaps)
        return None, FailureLabel(
            FailureCategory.PLANNING_ERROR,
            note=(
                "plan rejected at plan-time criteria validation after 2 attempts: "
                + "; ".join(gaps)
            ),
        )
