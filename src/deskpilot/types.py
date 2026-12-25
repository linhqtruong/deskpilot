"""Shared immutable value types exchanged between DeskPilot's components.

Every component interface in :mod:`deskpilot` speaks in these values so
that no component depends on another's internals. The types are frozen
dataclasses: a value handed to the trace recorder or the verifier can
never be mutated behind its back.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


def _str_value(data: Mapping[str, object], key: str) -> str:
    """Read a required string field from a deserialised mapping."""
    value = data[key]
    if not isinstance(value, str):
        raise ValueError(f"field {key!r} must be a string, got {type(value).__name__}")
    return value


def _int_value(data: Mapping[str, object], key: str) -> int:
    """Read a required integer field from a deserialised mapping."""
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"field {key!r} must be an integer, got {type(value).__name__}")
    return value


def _float_value(data: Mapping[str, object], key: str) -> float:
    """Read a required numeric field from a deserialised mapping."""
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"field {key!r} must be a number, got {type(value).__name__}")
    return float(value)


class ActionKind(enum.Enum):
    """The kind of effect an :class:`Action` asks the executor to perform."""

    AX_ACTION = "ax_action"
    CLICK = "click"
    TYPE_TEXT = "type_text"
    KEY_PRESS = "key_press"
    SCROLL = "scroll"
    SHELL = "shell"
    APPLESCRIPT = "applescript"
    WAIT = "wait"


class GroundingLayer(enum.Enum):
    """Which perception layer resolved an action's target.

    Recorded per action in the trace: the layer mix is a headline
    efficiency metric (BEAT_THEM.md, build-spec delta 7).
    """

    ACCESSIBILITY = "accessibility"
    SCRIPTING = "scripting"
    VISION = "vision"


class RiskLevel(enum.Enum):
    """How much harm an action could do if it is wrong or unwanted.

    The safety gate routes anything at or above a policy threshold to a
    human approval bound to the exact call (BEAT_THEM.md, delta 5).
    """

    ROUTINE = "routine"
    SENSITIVE = "sensitive"
    IRREVERSIBLE = "irreversible"
    EXTERNAL = "external"


class Outcome(enum.Enum):
    """A run's terminal outcome, as claimed in the trace footer.

    This is the agent loop's claim. Whether the claim is *true* is a
    separate question, answered only by the harness's state-based
    checkers (evidence-gated completion, BEAT_THEM.md delta 1); the gap
    between the two is the false-success rate.
    """

    SUCCESS = "success"
    FAILURE = "failure"
    ABORTED = "aborted"
    NEEDS_HUMAN = "needs_human"


class FailureCategory(enum.Enum):
    """First-failure categories for run labelling (Paper 03).

    Aligned with the Traverse/MAST-derived taxonomy surveyed in
    BEAT_THEM.md: the label names the earliest step whose failure made
    the run unrecoverable, not the step where the failure surfaced.

    Project taxonomy decision (Stage 3 intervention, December 2026):
    ``verification_failure`` is a DeskPilot extension, documented here
    the way Paper 01 documented its non-MAST extension. It means an
    action executed successfully but the independent step verifier did
    not pass its criteria. It is distinct from ``verification_gap``,
    which remains reserved for the finish gate refusing completion
    after the step verdicts passed. A no-progress escalation is also
    not automatically the first failure: when an earlier unresolved
    failure exists, that failure stays primary and ``no_progress`` is
    recorded in :attr:`FailureLabel.secondary_categories`.
    """

    GROUNDING_ERROR = "grounding_error"
    PLANNING_ERROR = "planning_error"
    EXECUTION_ERROR = "execution_error"
    VERIFICATION_FAILURE = "verification_failure"
    VERIFICATION_GAP = "verification_gap"
    NO_PROGRESS = "no_progress"
    CONSTRAINT_VIOLATION = "constraint_violation"
    STALE_STATE = "stale_state"
    MODEL_FAILURE = "model_failure"
    HUMAN_DENIED = "human_denied"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class FailureLabel:
    """A first-failure attribution attached to a failed run.

    ``category`` is the primary, earliest unresolved failure.
    ``secondary_categories`` records later facts that matter to the
    attribution without replacing the primary label — currently a
    no-progress escalation that followed an earlier failure.
    """

    category: FailureCategory
    step_index: int | None = None
    note: str = ""
    secondary_categories: tuple[FailureCategory, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Serialise to JSON-native values for the trace format."""
        return {
            "category": self.category.value,
            "step_index": self.step_index,
            "note": self.note,
            "secondary_categories": [category.value for category in self.secondary_categories],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> FailureLabel:
        """Deserialise from :meth:`to_dict` output.

        Traces written before secondary categories existed omit the
        field; they deserialise with an empty tuple.
        """
        step = data["step_index"]
        if step is not None and (isinstance(step, bool) or not isinstance(step, int)):
            raise ValueError(f"field 'step_index' must be an integer or null, got {step!r}")
        raw_secondary = data.get("secondary_categories", [])
        if not isinstance(raw_secondary, list) or any(
            not isinstance(item, str) for item in raw_secondary
        ):
            raise ValueError(
                f"field 'secondary_categories' must be a list of strings, got {raw_secondary!r}"
            )
        return cls(
            category=FailureCategory(_str_value(data, "category")),
            step_index=step,
            note=_str_value(data, "note"),
            secondary_categories=tuple(
                FailureCategory(item) for item in raw_secondary if isinstance(item, str)
            ),
        )


@dataclass(frozen=True, slots=True)
class CostAccounting:
    """Token, call, time and money accounting for a step or a run.

    ``cost_usd`` is a reporting figure: the local arm runs at zero
    marginal cost by construction, and API-arm figures are receipted per
    run (BEAT_THEM.md head-to-head protocol). Cost per successful task —
    not cost per attempt — is the program's headline cost metric.
    """

    model_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    wall_clock_s: float = 0.0

    def to_dict(self) -> dict[str, object]:
        """Serialise to JSON-native values for the trace format."""
        return {
            "model_calls": self.model_calls,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": self.cost_usd,
            "wall_clock_s": self.wall_clock_s,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> CostAccounting:
        """Deserialise from :meth:`to_dict` output."""
        return cls(
            model_calls=_int_value(data, "model_calls"),
            tokens_in=_int_value(data, "tokens_in"),
            tokens_out=_int_value(data, "tokens_out"),
            cost_usd=_float_value(data, "cost_usd"),
            wall_clock_s=_float_value(data, "wall_clock_s"),
        )


@dataclass(frozen=True, slots=True)
class Task:
    """A unit of work handed to the orchestrator."""

    task_id: str
    instruction: str
    constraints: tuple[str, ...] = ()
    metadata: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PlanStep:
    """One step of a plan, with the criteria its completion is judged by.

    ``target``, ``action`` and ``text`` are the step's structured form,
    added with the agent loop in Stage 3: the grounder resolves
    ``target`` (a description such as ``"the Save button"``) and the
    loop performs ``action`` with ``text`` as its payload (the AX
    action name, the text to type, the keys to press). A step that
    leaves them unset is executed by inference from its instruction —
    type when it carries text, an AX press otherwise — but planners
    are expected to state them: a plan the loop has to guess at is a
    plan that cannot be audited.
    """

    index: int
    instruction: str
    success_criteria: tuple[str, ...] = ()
    target: str = ""
    action: ActionKind | None = None
    text: str | None = None


@dataclass(frozen=True, slots=True)
class Plan:
    """A full decomposition of a task, produced by the planner."""

    steps: tuple[PlanStep, ...]
    rationale: str = ""


@dataclass(frozen=True, slots=True)
class StateView:
    """A summary of the machine state captured at one step.

    ``ax_revision`` is the perception revision that actions planned
    against this view are bound to; if the live revision has moved on,
    the action is refused and the step re-plans (observation-bound
    actions, BEAT_THEM.md delta 2).
    """

    ax_revision: int
    frontmost_app: str | None = None
    window_title: str | None = None
    element_count: int = 0
    screenshot_ref: str | None = None
    summary: str = ""
    evidence: str = ""


@dataclass(frozen=True, slots=True)
class GroundedTarget:
    """A planner's target description resolved to something actionable.

    ``resolution_path`` records *how* the accessibility grounder
    resolved the description — ``"title"`` for a title match,
    ``"role"`` for a role resolution — so the trace can hold the
    resolution mix accountable. Layers that do not resolve by
    description matching (vision) leave it ``None``.

    ``element_actions`` carries the action names the resolved
    accessibility element offers (``"AXPress"``, ``"AXShowMenu"``,
    …), so the loop can refuse a planned action the element does
    not offer *before* executing it. It is ``None`` when the target
    did not resolve against an element (vision) — the offers are
    then unknown, not empty.
    """

    description: str
    layer: GroundingLayer
    ax_path: str | None = None
    x: int | None = None
    y: int | None = None
    confidence: float | None = None
    resolution_path: str | None = None
    element_actions: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class Action:
    """One concrete action for the executor to perform."""

    kind: ActionKind
    target: GroundedTarget | None = None
    text: str | None = None
    command: tuple[str, ...] = ()
    based_on_revision: int | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class StateDiff:
    """What an action changed, as observed after it executed."""

    changed: bool
    summary: str = ""
    details: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ActionResult:
    """The executor's report for one performed action."""

    ok: bool
    diff: StateDiff
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Verdict:
    """A verifier judgement, backed by the evidence it was based on."""

    passed: bool
    evidence: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    """The safety gate's ruling on one exact proposed action."""

    approved: bool
    decided_by: str
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Budget:
    """Runaway protection for one run.

    A step budget alone does not catch no-op repetition; the
    ``no_progress_window`` is the budget the no-progress detector
    (BEAT_THEM.md delta 4) is measured against.
    """

    max_steps: int = 100
    max_wall_clock_s: float = 1800.0
    no_progress_window: int = 5


@dataclass(frozen=True, slots=True)
class RunResult:
    """The orchestrator's report at the end of a run."""

    task_id: str
    outcome: Outcome
    steps_taken: int
    cost: CostAccounting
    failure: FailureLabel | None = None
    trace_path: str | None = None
