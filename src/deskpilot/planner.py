"""The planner: task decomposition with explicit criteria.

The planner decides *what to do*; it never decides *where exactly to
click* — that is the grounder's job. The split is deliberate (README
design principle 4): conflating the two was a defining weakness of the
first generation of computer-use agents.

Two implementations land with the agent loop in Stage 3:

- :class:`ModelPlanner` asks a model, through the provider interface,
  for a plan in a strict JSON shape and refuses anything else. Its
  prompt requires success criteria in the deterministic verifier's
  checkable forms (see :mod:`deskpilot.verifier`), so a plan the model
  writes is a plan the machine can judge — and it steers those
  criteria at each step's *durable* effect (a save is judged against
  the saved document, not the editor's live content), the
  criteria-relevance contract whose absence produced a certified
  false success in the Stage 3 live-model smoke. It also carries a capability
  declaration — the action kinds the *active* executor can actually
  perform — and refuses a plan that names any other kind: the Stage 3
  live-model smoke showed a planner happily planning click and
  key_press steps for a backend with no raw input, so the declaration
  is a contract, not a hint.
- :class:`ScriptedPlanner` returns a fixed plan (or a plan computed
  from the task by a callable): the deterministic planner of tests,
  demos and eval fixtures.

The loop validates every plan's criteria before execution
(plan-time criteria validation, :mod:`deskpilot.verifier`) and, on
rejection, asks once more with the rejection's named gaps as the
``feedback`` argument — the planner interface's one feedback
channel, and the only way a rejection teaches the next plan.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.providers.base import ChatMessage, parse_json_object
from deskpilot.types import ActionKind, Plan, PlanStep, StateView, Task

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from deskpilot.providers.base import ModelProvider


@runtime_checkable
class Planner(Protocol):
    """Decomposes tasks into steps, each with success criteria."""

    def decompose(self, task: Task, state: StateView, *, feedback: str | None = None) -> Plan:
        """Break ``task`` into an ordered plan judged against ``state``.

        Every step in the returned plan carries the success criteria
        the verifier will later check, so "done" is defined before the
        first action is taken — never negotiated afterwards.

        ``feedback`` carries the reason a previous plan for this
        task was rejected before execution — the plan-time criteria
        validation's named gaps (see
        :func:`deskpilot.verifier.validate_plan_criteria`) — when
        the loop asks for a re-plan. It is the loop's one feedback
        channel into planning: the rejection reason, verbatim, so
        the new plan can fix the named defect rather than guess at
        it. ``None`` on a first attempt.
        """
        ...


class PlanError(Exception):
    """A planner could not produce a usable plan.

    Raised for a model reply that is not a plan in the required shape,
    and for a plan with no steps. The loop records it as a planning
    failure; it never papers over it with an improvised plan.
    """


class ScriptedPlanner:
    """A planner with a fixed script, for tests, demos and fixtures."""

    def __init__(self, plan: Plan | Callable[[Task, StateView], Plan]) -> None:
        """Script the planner with a plan or a plan-making callable."""
        self._plan = plan
        self.calls: list[tuple[Task, StateView]] = []
        self.feedbacks: list[str | None] = []

    def decompose(self, task: Task, state: StateView, *, feedback: str | None = None) -> Plan:
        """Return the scripted plan, recording the call and its feedback.

        A scripted plan does not adapt to feedback — the same plan
        comes back, which is exactly what a test of the loop's
        rejection path wants — but the feedback is recorded in
        :attr:`feedbacks` so a test can assert the loop delivered
        it. A plan-making callable is invoked as ``(task, state)``;
        it does not receive the feedback.
        """
        self.calls.append((task, state))
        self.feedbacks.append(feedback)
        if callable(self._plan):
            return self._plan(task, state)
        return self._plan


_DEFAULT_ACTION_KINDS: tuple[ActionKind, ...] = (
    ActionKind.AX_ACTION,
    ActionKind.CLICK,
    ActionKind.TYPE_TEXT,
    ActionKind.KEY_PRESS,
    ActionKind.SCROLL,
    ActionKind.WAIT,
)
"""The planner's action vocabulary when no executor declaration is given."""

_ACTION_GUIDANCE: dict[ActionKind, str] = {
    ActionKind.AX_ACTION: (
        "perform the target element's named accessibility action; "
        "text is the action name (for a button, usually AXPress)"
    ),
    ActionKind.CLICK: "click the resolved target",
    ActionKind.TYPE_TEXT: "enter text into the resolved target; text is the exact text",
    ActionKind.KEY_PRESS: "press a key combination; text is the combination, e.g. cmd+s",
    ActionKind.SCROLL: "scroll at the resolved target; text is the integer delta",
    ActionKind.WAIT: "pause; text is the duration in seconds",
}


def _system_prompt(action_kinds: Sequence[ActionKind]) -> str:
    """The planner system prompt, built around a capability declaration."""
    listed = ", ".join(kind.value for kind in action_kinds)
    guidance = "\n".join(
        f"  {kind.value}: {_ACTION_GUIDANCE[kind]}"
        for kind in action_kinds
        if kind in _ACTION_GUIDANCE
    )
    return f"""\
You are the planner of a desktop automation agent. Decompose the user's
task into an ordered plan of concrete steps. Reply with exactly one JSON
object of this shape and nothing else:

{{"steps": [{{"instruction": "<what to do, one action>",
            "target": "<the UI element to act on, e.g. 'the Save button'>",
            "action": "<one of: {listed}>",
            "text": "<payload: text to type, AX action name, or key combination; or null>",
            "success_criteria": ["<criterion>", ...]}}],
 "rationale": "<one sentence>"}}

The active executor can perform ONLY these action kinds:
{guidance}
This capability declaration is a hard planning constraint, not a
preference: never name an action kind outside it. When the natural
phrasing of a step names an unavailable kind, choose the declared
accessibility-native equivalent instead (for example, activate a
button with ax_action rather than click when click is not declared).

Every step carries exactly one action. Every success criterion must be
in one of these machine-checkable forms, judged against the screen state
after the step:
  element exists: <element title>
  element absent: <element title>
  value of <element title> is <exact text>
  value of <element title> contains <text>
  saved value of <element title> is <exact text>
  saved value of <element title> contains <text>
  window title contains <text>
  frontmost app is <app name>
The saved-value forms read the saved document — the element values as
last persisted by a save — not the live screen.

Criteria must test the step's durable effect. For every step that
changes state, at least one success criterion must assert, in a
positive form, the state that persists — the effect the step exists to
bring about — not merely the widget's live content, and never the mere
absence of something. A step that saves, sends, submits or otherwise
commits work is judged against the saved artifact: text sitting in an
editor is not a saved note. For such a step, use a saved-value
criterion (saved value of <element title> is ...) that tests what was
persisted. An absence criterion (element absent:) may accompany a
durable-effect criterion; it may never be the only criterion a
state-changing step carries.
Define "done" before acting: a step without checkable criteria is a
step that cannot be verified, and unverifiable steps are not planned."""


_USER_TEMPLATE = """\
Task: {instruction}

Constraints that must hold throughout the run:
{constraints}

Executor capability declaration: the active backend can execute only
these action kinds: {capabilities}. {unavailable}

Current state: {summary}
Frontmost app: {app}; window: {window}; accessibility revision: {revision}.

Decompose the task now."""


def _str_field(data: Mapping[str, object], key: str, *, step: int) -> str:
    """Read a required string field from one step object of a plan reply."""
    value = data.get(key)
    if not isinstance(value, str):
        raise PlanError(f"plan step {step} field {key!r} must be a string, got {value!r}")
    return value


def _parse_step(
    raw: object, index: int, *, executable_action_kinds: Sequence[ActionKind] = ()
) -> PlanStep:
    """Parse one step object of a model plan reply into a :class:`PlanStep`."""
    if not isinstance(raw, dict):
        raise PlanError(f"plan step {index} is not a JSON object: {raw!r}")
    criteria_raw = raw.get("success_criteria")
    if not isinstance(criteria_raw, list):
        raise PlanError(f"plan step {index} field 'success_criteria' must be a list of strings")
    criteria: list[str] = []
    for item in criteria_raw:
        if not isinstance(item, str):
            raise PlanError(f"plan step {index} field 'success_criteria' must be a list of strings")
        criteria.append(item)
    action_raw = raw.get("action")
    action: ActionKind | None = None
    if action_raw is not None:
        if not isinstance(action_raw, str):
            raise PlanError(f"plan step {index} field 'action' must be a string")
        try:
            action = ActionKind(action_raw)
        except ValueError as exc:
            raise PlanError(
                f"plan step {index} names an unknown action kind {action_raw!r}"
            ) from exc
        if executable_action_kinds and action not in executable_action_kinds:
            declared = ", ".join(kind.value for kind in executable_action_kinds)
            raise PlanError(
                f"plan step {index} names action kind {action.value!r}, which the "
                f"active executor cannot execute; it declares only: {declared}"
            )
    text_raw = raw.get("text")
    if text_raw is not None and not isinstance(text_raw, str):
        raise PlanError(f"plan step {index} field 'text' must be a string or null")
    target = ""
    if "target" in raw:
        target = _str_field(raw, "target", step=index)
    return PlanStep(
        index=index,
        instruction=_str_field(raw, "instruction", step=index),
        success_criteria=tuple(criteria),
        target=target,
        action=action,
        text=text_raw,
    )


class ModelPlanner:
    """A planner that asks a model for a plan, through the provider seam."""

    def __init__(
        self,
        provider: ModelProvider,
        *,
        max_tokens: int | None = None,
        executable_action_kinds: Sequence[ActionKind] | None = None,
    ) -> None:
        """Bind the planner to the provider its plans come from.

        ``executable_action_kinds`` is the active executor's capability
        declaration. It is stated in the prompt as a hard constraint
        and enforced at parse time; when omitted, the planner's full
        default vocabulary is declared.
        """
        self._provider = provider
        self._max_tokens = max_tokens
        if executable_action_kinds is None:
            self._executable_action_kinds = _DEFAULT_ACTION_KINDS
        else:
            declared = tuple(dict.fromkeys(executable_action_kinds))
            if not declared:
                raise ValueError("executable_action_kinds must declare at least one kind")
            self._executable_action_kinds = declared

    @property
    def executable_action_kinds(self) -> tuple[ActionKind, ...]:
        """The action kinds this planner may plan, per the declaration."""
        return self._executable_action_kinds

    def decompose(self, task: Task, state: StateView, *, feedback: str | None = None) -> Plan:
        """Ask the model to decompose ``task``, judged against ``state``.

        Raises :class:`PlanError` for any reply that is not a plan in
        the required shape — wrong JSON, a missing field, an unknown
        action kind, an empty step list. The model's failure to plan
        is data for the loop, not an occasion to improvise.

        When ``feedback`` is given — the plan-time validation's
        rejection of a previous plan for this task — it is stated
        in the request verbatim, as the defect the new plan must
        fix; the planner prompt's criteria contract is unchanged.
        """
        constraints = "\n".join(f"- {constraint}" for constraint in task.constraints)
        capabilities = ", ".join(kind.value for kind in self._executable_action_kinds)
        unavailable_kinds = [
            kind for kind in _DEFAULT_ACTION_KINDS if kind not in self._executable_action_kinds
        ]
        unavailable = (
            "Unavailable action kinds: "
            + ", ".join(kind.value for kind in unavailable_kinds)
            + ". Do not plan them; use a declared equivalent."
            if unavailable_kinds
            else "No kind in the planner vocabulary is unavailable."
        )
        user = _USER_TEMPLATE.format(
            instruction=task.instruction,
            constraints=constraints if constraints else "- (none stated)",
            capabilities=capabilities,
            unavailable=unavailable,
            summary=state.summary or "(no summary)",
            app=state.frontmost_app or "(unknown)",
            window=state.window_title or "(unknown)",
            revision=state.ax_revision,
        )
        if feedback is not None:
            user += (
                "\n\nPlan feedback: a previous plan for this task was rejected "
                "before execution by plan-time criteria validation, for these "
                f"reasons: {feedback}\n"
                "Produce a new plan that fixes every named gap. Do not repeat "
                "the rejected plan's criteria shapes."
            )
        completion = self._provider.complete(
            [
                ChatMessage(role="system", content=_system_prompt(self._executable_action_kinds)),
                ChatMessage(role="user", content=user),
            ],
            max_tokens=self._max_tokens,
        )
        try:
            data = parse_json_object(completion.text)
        except ValueError as exc:
            raise PlanError(f"planner model reply is not a JSON plan: {exc}") from exc
        steps_raw = data.get("steps")
        if not isinstance(steps_raw, list):
            raise PlanError("planner model reply field 'steps' must be a list")
        steps = tuple(
            _parse_step(raw, index, executable_action_kinds=self._executable_action_kinds)
            for index, raw in enumerate(steps_raw)
        )
        if not steps:
            raise PlanError("planner model returned a plan with no steps")
        rationale = data.get("rationale")
        return Plan(
            steps=steps,
            rationale=rationale if isinstance(rationale, str) else "",
        )


__all__ = [
    "ModelPlanner",
    "PlanError",
    "Planner",
    "ScriptedPlanner",
]
