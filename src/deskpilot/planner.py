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
  writes is a plan the machine can judge.
- :class:`ScriptedPlanner` returns a fixed plan (or a plan computed
  from the task by a callable): the deterministic planner of tests,
  demos and eval fixtures.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.providers.base import ChatMessage, parse_json_object
from deskpilot.types import ActionKind, Plan, PlanStep, StateView, Task

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from deskpilot.providers.base import ModelProvider


@runtime_checkable
class Planner(Protocol):
    """Decomposes tasks into steps, each with success criteria."""

    def decompose(self, task: Task, state: StateView) -> Plan:
        """Break ``task`` into an ordered plan judged against ``state``.

        Every step in the returned plan carries the success criteria
        the verifier will later check, so "done" is defined before the
        first action is taken — never negotiated afterwards.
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

    def decompose(self, task: Task, state: StateView) -> Plan:
        """Return the scripted plan, recording the call."""
        self.calls.append((task, state))
        if callable(self._plan):
            return self._plan(task, state)
        return self._plan


_SYSTEM_PROMPT = """\
You are the planner of a desktop automation agent. Decompose the user's
task into an ordered plan of concrete steps. Reply with exactly one JSON
object of this shape and nothing else:

{"steps": [{"instruction": "<what to do, one action>",
            "target": "<the UI element to act on, e.g. 'the Save button'>",
            "action": "<one of: ax_action, click, type_text, key_press, scroll, wait>",
            "text": "<payload: text to type, AX action name, or key combination; or null>",
            "success_criteria": ["<criterion>", ...]}],
 "rationale": "<one sentence>"}

Every step carries exactly one action. Every success criterion must be
in one of these machine-checkable forms, judged against the screen state
after the step:
  element exists: <element title>
  element absent: <element title>
  value of <element title> is <exact text>
  value of <element title> contains <text>
  window title contains <text>
  frontmost app is <app name>
Define "done" before acting: a step without checkable criteria is a
step that cannot be verified, and unverifiable steps are not planned."""

_USER_TEMPLATE = """\
Task: {instruction}

Constraints that must hold throughout the run:
{constraints}

Current state: {summary}
Frontmost app: {app}; window: {window}; accessibility revision: {revision}.

Decompose the task now."""


def _str_field(data: Mapping[str, object], key: str, *, step: int) -> str:
    """Read a required string field from one step object of a plan reply."""
    value = data.get(key)
    if not isinstance(value, str):
        raise PlanError(f"plan step {step} field {key!r} must be a string, got {value!r}")
    return value


def _parse_step(raw: object, index: int) -> PlanStep:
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

    def __init__(self, provider: ModelProvider, *, max_tokens: int | None = None) -> None:
        """Bind the planner to the provider its plans come from."""
        self._provider = provider
        self._max_tokens = max_tokens

    def decompose(self, task: Task, state: StateView) -> Plan:
        """Ask the model to decompose ``task``, judged against ``state``.

        Raises :class:`PlanError` for any reply that is not a plan in
        the required shape — wrong JSON, a missing field, an unknown
        action kind, an empty step list. The model's failure to plan
        is data for the loop, not an occasion to improvise.
        """
        constraints = "\n".join(f"- {constraint}" for constraint in task.constraints)
        user = _USER_TEMPLATE.format(
            instruction=task.instruction,
            constraints=constraints if constraints else "- (none stated)",
            summary=state.summary or "(no summary)",
            app=state.frontmost_app or "(unknown)",
            window=state.window_title or "(unknown)",
            revision=state.ax_revision,
        )
        completion = self._provider.complete(
            [
                ChatMessage(role="system", content=_SYSTEM_PROMPT),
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
        steps = tuple(_parse_step(raw, index) for index, raw in enumerate(steps_raw))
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
