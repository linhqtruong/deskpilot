"""The UI view-model layer: display state derived from trace records.

DESIGN.md §3 fixes the display-truth rule: every run outcome the UI
renders belongs to exactly one truth class — Certified, Claimed, or
Refused/Failed — and the class is *derived* from the run's records,
never asserted by the component that produced the run. This module
is that derivation, as a pure function over trace records:

    RunDisplayState = render(header, steps, footer, checker_verdict?)

The derivation follows §3.2 exactly:

- The header and step records can only ever produce *Claimed*
  renderings. A step verdict is an in-loop judgement — advisory
  next to the finish gate, whichever verifier produced it.
- The word "success" and the success treatment are bound to one
  input only: the finish-gate verdict record (the step record the
  orchestrator writes with :data:`GATE_INSTRUCTION`), with all
  criteria met — or, for traces that predate the gate, a state
  checker's confirming verdict supplied by the caller (§3.1).
- A footer outcome is the loop's *claim* (see
  :class:`deskpilot.types.Outcome`). When a supplied checker
  verdict refutes a claimed success, the state renders as an
  annotated false success (§6.3): the claim stays on the record,
  the annotation is data, and the trace is never edited.
- A gate refusal renders as Refused with the gate's reason
  *verbatim* — the display state carries the record's own string,
  so a UI surface quoting it cannot drift from the trace.

The layer is shared by the live view and History (DESIGN §13.4),
so the two can never disagree about what a run's outcome was. It
imports no UI framework and performs no I/O: the same function
renders a run as it is appended and after it is sealed.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from deskpilot.trace import RunFooter, RunHeader, StepRecord, Trace
from deskpilot.types import CostAccounting, FailureCategory, Outcome
from deskpilot.verifier import CriterionForm, classify_criterion, is_durable_criterion

if TYPE_CHECKING:
    from collections.abc import Sequence

GATE_INSTRUCTION = "final verification (finish gate)"
"""The plan instruction the orchestrator writes on the gate record.

The eval summarizer keys on the same string
(``evals.stage3_live_smoke.GATE_INSTRUCTION``); the finish gate's
verdict record is identified by it, there being no separate record
kind for the gate in trace schema 1.0.
"""

VALIDATION_INSTRUCTION = "plan validation"
"""The plan instruction on plan-time criteria-validation records."""


class TruthClass(enum.Enum):
    """The three truth classes of DESIGN §3.1.

    Every rendered outcome belongs to exactly one class; the class
    decides the treatment a surface may use, and only
    :attr:`CERTIFIED` may use the success treatment or the word
    "Verified".
    """

    CERTIFIED = "certified"
    CLAIMED = "claimed"
    REFUSED_FAILED = "refused_failed"


class Treatment(enum.Enum):
    """The visual treatment a truth class earns (DESIGN §3.1, §10)."""

    SUCCESS = "success"
    NEUTRAL = "neutral"
    FAILURE = "failure"


_TREATMENT_BY_CLASS = {
    TruthClass.CERTIFIED: Treatment.SUCCESS,
    TruthClass.CLAIMED: Treatment.NEUTRAL,
    TruthClass.REFUSED_FAILED: Treatment.FAILURE,
}

_FORM_LABELS = {
    CriterionForm.POSITIVE: "asserts state",
    CriterionForm.ABSENCE: "asserts absence",
    CriterionForm.UNCHECKABLE: "cannot be checked",
}
"""Criterion-chip form labels (DESIGN §5.1), keyed by form."""

_FAILURE_PLAIN: dict[FailureCategory, tuple[str, str]] = {
    FailureCategory.GROUNDING_ERROR: (
        "grounding",
        "Grounding — couldn't identify the target (grounding_error)",
    ),
    FailureCategory.PLANNING_ERROR: (
        "planning",
        "Planning — no workable plan was produced (planning_error)",
    ),
    FailureCategory.EXECUTION_ERROR: (
        "execution",
        "Execution — an action could not be performed (execution_error)",
    ),
    FailureCategory.VERIFICATION_FAILURE: (
        "verification",
        "Verification — a step's result did not check out (verification_failure)",
    ),
    FailureCategory.VERIFICATION_GAP: (
        "verification",
        "Verification — the finish gate could not certify completion (verification_gap)",
    ),
    FailureCategory.NO_PROGRESS: (
        "no progress",
        "No progress — the run stopped making headway (no_progress)",
    ),
    FailureCategory.CONSTRAINT_VIOLATION: (
        "constraint",
        "Constraint — a run constraint was violated (constraint_violation)",
    ),
    FailureCategory.STALE_STATE: (
        "stale state",
        "Stale state — the screen changed under the plan (stale_state)",
    ),
    FailureCategory.MODEL_FAILURE: (
        "model",
        "Model — the model call failed (model_failure)",
    ),
    FailureCategory.HUMAN_DENIED: (
        "declined",
        "Declined — the action was declined by the user (human_denied)",
    ),
    FailureCategory.UNKNOWN: (
        "unknown",
        "Unknown — no failure category was recorded (unknown)",
    ),
}
"""Plain-language failure labels (DESIGN §6.1): (short, full) pairs."""


def failure_plain(category: FailureCategory) -> tuple[str, str]:
    """The (short, full) plain-language labels for a failure category."""
    return _FAILURE_PLAIN[category]


@dataclass(frozen=True, slots=True)
class CheckerVerdict:
    """A state checker's verdict on a run, supplied by the caller.

    The checkers live in the eval harness (``evals.checkers``); the
    view layer defines its own value so it never imports the
    harness. A verdict is *data* (DESIGN §6.3): supplying one can
    annotate a run, never rewrite its records.
    """

    checker: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True, slots=True)
class CriterionChip:
    """One success criterion, pre-rendered for display (DESIGN §5.1).

    The chip carries two text labels: the criterion's *form* (what
    it asserts) and its *evidence* (what state it is judged
    against — the saved document or the live screen).
    """

    text: str
    form: CriterionForm
    form_label: str
    evidence_label: str
    durable: bool


def criterion_chip(criterion: str) -> CriterionChip:
    """Render one criterion string as a chip (DESIGN §5.1).

    Form comes from :func:`deskpilot.verifier.classify_criterion`
    and durability from
    :func:`deskpilot.verifier.is_durable_criterion` — the same
    classification the finish gate applies, so a chip can never
    describe a criterion differently from the gate that judged it.
    """
    form = classify_criterion(criterion)
    durable = is_durable_criterion(criterion)
    return CriterionChip(
        text=criterion,
        form=form,
        form_label=_FORM_LABELS[form],
        evidence_label="saved state" if durable else "screen now",
        durable=durable,
    )


@dataclass(frozen=True, slots=True)
class StepDisplay:
    """One action step of a run, rendered for display.

    A step's verdict is an in-loop judgement: its truth class is
    always :attr:`TruthClass.CLAIMED`, however it came out — the
    gate, not the step, certifies.
    """

    step_index: int
    instruction: str
    action_kind: str | None
    action_description: str
    diff_summary: str
    grounding_path: str | None
    verdict_passed: bool | None
    verdict_reason: str
    truth_class: TruthClass = TruthClass.CLAIMED


@dataclass(frozen=True, slots=True)
class GateDisplay:
    """The finish-gate verdict record, rendered for display."""

    passed: bool | None
    reason: str


@dataclass(frozen=True, slots=True)
class FeedEntry:
    """One verdict-feed record (DESIGN §5.2), attributed to its source."""

    source: str
    text: str
    truth_class: TruthClass
    passed: bool | None = None


@dataclass(frozen=True, slots=True)
class RunDisplayState:
    """Everything a surface may render about one run — and no more.

    Produced only by :func:`render_run` / :func:`render_trace`, so
    a surface cannot assemble a success rendering from parts: the
    truth class, badge and headline arrive already derived.
    """

    task_id: str
    instruction: str
    provider_id: str
    model_id: str
    host: str
    started_at: str
    finished_at: str | None
    sealed: bool
    claimed_outcome: Outcome | None
    truth_class: TruthClass
    treatment: Treatment
    badge: str
    headline: str
    false_success: bool
    checker: CheckerVerdict | None
    gate: GateDisplay | None
    failure_category: FailureCategory | None
    failure_plain: str | None
    failure_note: str | None
    steps: tuple[StepDisplay, ...]
    feed: tuple[FeedEntry, ...]
    criteria: tuple[CriterionChip, ...]
    cost: CostAccounting
    steps_taken: int


def _sum_costs(steps: Sequence[StepRecord]) -> CostAccounting:
    """Sum step costs for an unsealed run (no footer cost exists yet)."""
    return CostAccounting(
        model_calls=sum(step.cost.model_calls for step in steps),
        tokens_in=sum(step.cost.tokens_in for step in steps),
        tokens_out=sum(step.cost.tokens_out for step in steps),
        cost_usd=sum(step.cost.cost_usd for step in steps),
        wall_clock_s=sum(step.cost.wall_clock_s for step in steps),
    )


def render_run(
    header: RunHeader,
    steps: Sequence[StepRecord],
    footer: RunFooter | None,
    *,
    checker: CheckerVerdict | None = None,
    criteria: Sequence[str] = (),
) -> RunDisplayState:
    """Derive a run's display state from its trace records.

    This is the pure function of DESIGN §3.2. ``checker`` is the
    harness's state-based verdict on the run, where one has been
    recorded; ``criteria`` are the plan's criterion strings, where
    the caller has them (the live view holds the plan; a sealed
    trace does not record criterion texts, so History passes none
    rather than reconstructing them).
    """
    gate_record = next(
        (step for step in reversed(steps) if step.plan_instruction == GATE_INSTRUCTION),
        None,
    )
    gate = (
        GateDisplay(passed=gate_record.verdict_passed, reason=gate_record.verdict_reason)
        if gate_record is not None
        else None
    )
    action_steps = tuple(
        StepDisplay(
            step_index=step.step_index,
            instruction=step.plan_instruction,
            action_kind=step.action_kind,
            action_description=step.action_description,
            diff_summary=step.diff_summary,
            grounding_path=step.grounding_path,
            verdict_passed=step.verdict_passed,
            verdict_reason=step.verdict_reason,
        )
        for step in steps
        if step.plan_instruction not in (GATE_INSTRUCTION, VALIDATION_INSTRUCTION)
    )
    feed: list[FeedEntry] = []
    action_number = 0
    for step in steps:
        if step.plan_instruction == VALIDATION_INSTRUCTION:
            feed.append(
                FeedEntry(
                    source="Plan validation",
                    text=step.verdict_reason,
                    truth_class=(
                        TruthClass.CLAIMED if step.verdict_passed else TruthClass.REFUSED_FAILED
                    ),
                    passed=step.verdict_passed,
                )
            )
        elif step.plan_instruction == GATE_INSTRUCTION:
            feed.append(
                FeedEntry(
                    source="Finish gate",
                    text=step.verdict_reason,
                    truth_class=(
                        TruthClass.CERTIFIED if step.verdict_passed else TruthClass.REFUSED_FAILED
                    ),
                    passed=step.verdict_passed,
                )
            )
        else:
            action_number += 1
            feed.append(
                FeedEntry(
                    source=f"Step {action_number} — in-loop verdict (advisory)",
                    text=step.verdict_reason or step.plan_instruction,
                    truth_class=TruthClass.CLAIMED,
                    passed=step.verdict_passed,
                )
            )

    failure = footer.failure if footer is not None else None
    category = failure.category if failure is not None else None
    plain = _FAILURE_PLAIN[category][1] if category is not None else None
    short = _FAILURE_PLAIN[category][0] if category is not None else None

    state = RunDisplayState(
        task_id=header.task_id,
        instruction=header.instruction,
        provider_id=header.provider_id,
        model_id=header.model_id,
        host=header.host,
        started_at=header.started_at,
        finished_at=footer.finished_at if footer is not None else None,
        sealed=footer is not None,
        claimed_outcome=footer.outcome if footer is not None else None,
        truth_class=TruthClass.CLAIMED,
        treatment=Treatment.NEUTRAL,
        badge="In progress",
        headline="In progress",
        false_success=False,
        checker=checker,
        gate=gate,
        failure_category=category,
        failure_plain=plain,
        failure_note=failure.note if failure is not None else None,
        steps=action_steps,
        feed=tuple(feed),
        criteria=tuple(criterion_chip(criterion) for criterion in criteria),
        cost=footer.cost if footer is not None else _sum_costs(steps),
        steps_taken=footer.steps_taken if footer is not None else len(action_steps),
    )
    if footer is None:
        # An unsealed trace is a run in progress (or interrupted):
        # header and steps can only ever produce Claimed renderings.
        return state

    if footer.outcome is Outcome.SUCCESS:
        if checker is not None and not checker.passed:
            # The loop claimed success; the state checker refutes
            # it. The claim stays on the record; the rendering is
            # the annotation (DESIGN §6.3), in the failure treatment.
            feed.append(
                FeedEntry(
                    source=f"State checker — {checker.checker}",
                    text=checker.detail,
                    truth_class=TruthClass.REFUSED_FAILED,
                    passed=False,
                )
            )
            return replace(
                state,
                truth_class=TruthClass.REFUSED_FAILED,
                treatment=Treatment.FAILURE,
                badge="Claimed success — not verified (false success)",
                headline="Claimed success — not verified",
                false_success=True,
                feed=tuple(feed),
            )
        if gate is not None and gate.passed is False:
            # The gate is the certification authority: a success
            # claim sealed over a refusing gate renders as the
            # refusal, never as a success.
            return replace(
                state,
                truth_class=TruthClass.REFUSED_FAILED,
                treatment=Treatment.FAILURE,
                badge="Refused",
                headline="Not certified",
            )
        if (gate is not None and gate.passed is True) or (checker is not None and checker.passed):
            return replace(
                state,
                truth_class=TruthClass.CERTIFIED,
                treatment=Treatment.SUCCESS,
                badge="Verified",
                headline="Verified complete",
            )
        # No gate record and no checker verdict: the footer claim
        # is all there is, and a claim is not a certification.
        feed.append(
            FeedEntry(
                source="Run outcome",
                text="the loop claimed success; no finish-gate verdict "
                "or checker verdict is recorded for this run",
                truth_class=TruthClass.CLAIMED,
                passed=None,
            )
        )
        return replace(
            state,
            badge="Claimed success — not verified",
            headline="Claimed success — not verified",
            feed=tuple(feed),
        )

    if footer.outcome is Outcome.FAILURE:
        refused = category is FailureCategory.VERIFICATION_GAP or (
            gate is not None and gate.passed is False
        )
        if refused:
            return replace(
                state,
                truth_class=TruthClass.REFUSED_FAILED,
                treatment=Treatment.FAILURE,
                badge="Refused",
                headline="Not certified",
            )
        return replace(
            state,
            truth_class=TruthClass.REFUSED_FAILED,
            treatment=Treatment.FAILURE,
            badge=f"Failed: {plain}" if plain is not None else "Failed",
            headline=(
                f"Stopped — first failure: {short}"
                if short is not None
                else "Stopped — no failure label was recorded"
            ),
        )

    if footer.outcome is Outcome.NEEDS_HUMAN:
        return replace(
            state,
            truth_class=TruthClass.REFUSED_FAILED,
            treatment=Treatment.FAILURE,
            badge="Needs human",
            headline="Needs human",
        )

    # Outcome.ABORTED — the user stopped the run (DESIGN §4.3).
    return replace(
        state,
        truth_class=TruthClass.REFUSED_FAILED,
        treatment=Treatment.FAILURE,
        badge="Stopped",
        headline="Stopped by you",
    )


def render_trace(
    trace: Trace,
    *,
    checker: CheckerVerdict | None = None,
    criteria: Sequence[str] = (),
) -> RunDisplayState:
    """Derive a loaded trace's display state (:func:`render_run`)."""
    return render_run(trace.header, trace.steps, trace.footer, checker=checker, criteria=criteria)


__all__ = [
    "GATE_INSTRUCTION",
    "VALIDATION_INSTRUCTION",
    "CheckerVerdict",
    "CriterionChip",
    "FeedEntry",
    "GateDisplay",
    "RunDisplayState",
    "StepDisplay",
    "Treatment",
    "TruthClass",
    "criterion_chip",
    "failure_plain",
    "render_run",
    "render_trace",
]
