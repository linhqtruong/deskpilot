"""Stage 3 planner tests: the scripted planner and the model planner.

The model planner is exercised against the fake provider — canned
JSON replies, including the malformed ones, because refusing a bad
plan cleanly is half of the planner's job.
"""

import json

import pytest

from deskpilot.planner import ModelPlanner, PlanError, ScriptedPlanner
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.types import ActionKind, Plan, PlanStep, StateView, Task

CAPS = ModelCapabilities(
    model_id="fake-model",
    vision=True,
    grounding=True,
    tool_calling=False,
    context_window=32768,
)

TASK = Task(
    task_id="t-1",
    instruction="write the note and save it",
    constraints=("never delete the original",),
)
STATE = StateView(ax_revision=7, frontmost_app="Notes", window_title="Demo", summary="a window")


def _plan_json(**overrides):
    step = {
        "instruction": "press Save",
        "target": "the Save button",
        "action": "ax_action",
        "text": "AXPress",
        "success_criteria": ["value of Status is Saved"],
    }
    step.update(overrides)
    return json.dumps({"steps": [step], "rationale": "one step suffices"})


def test_scripted_planner_returns_its_plan_and_records_calls():
    plan = Plan(steps=(PlanStep(index=0, instruction="only step"),))
    planner = ScriptedPlanner(plan)
    assert planner.decompose(TASK, STATE) is plan
    assert planner.calls == [(TASK, STATE)]


def test_scripted_planner_callable_sees_the_task():
    planner = ScriptedPlanner(
        lambda task, state: Plan(steps=(PlanStep(index=0, instruction=task.instruction),))
    )
    plan = planner.decompose(TASK, STATE)
    assert plan.steps[0].instruction == TASK.instruction


def test_model_planner_parses_a_json_plan():
    provider = FakeProvider(CAPS, replies=[_plan_json()])
    plan = ModelPlanner(provider).decompose(TASK, STATE)
    assert plan.rationale == "one step suffices"
    (step,) = plan.steps
    assert step.index == 0
    assert step.instruction == "press Save"
    assert step.target == "the Save button"
    assert step.action is ActionKind.AX_ACTION
    assert step.text == "AXPress"
    assert step.success_criteria == ("value of Status is Saved",)


def test_model_planner_prompt_carries_task_constraints_and_state():
    provider = FakeProvider(CAPS, replies=[_plan_json()])
    ModelPlanner(provider).decompose(TASK, STATE)
    (_call,) = provider.calls
    system, user = _call
    assert "machine-checkable" in system.content
    assert TASK.instruction in user.content
    assert "never delete the original" in user.content
    assert "revision: 7" in user.content


def test_model_planner_tolerates_prose_around_the_json():
    provider = FakeProvider(CAPS, replies=[f"Here is the plan:\n{_plan_json()}\nDone."])
    plan = ModelPlanner(provider).decompose(TASK, STATE)
    assert len(plan.steps) == 1


@pytest.mark.parametrize(
    "reply",
    [
        "no json at all",
        json.dumps({"steps": "not a list"}),
        json.dumps({"steps": []}),
        json.dumps({"steps": [{"instruction": 3, "success_criteria": []}]}),
        json.dumps({"steps": [{"instruction": "x", "success_criteria": "oops"}]}),
        _plan_json(action="teleport"),
        _plan_json(text=42),
    ],
)
def test_model_planner_refuses_malformed_plans(reply):
    provider = FakeProvider(CAPS, replies=[reply])
    with pytest.raises(PlanError):
        ModelPlanner(provider).decompose(TASK, STATE)


def test_model_planner_prompt_declares_the_active_executor_capabilities():
    provider = FakeProvider(CAPS, replies=[_plan_json()])
    planner = ModelPlanner(
        provider,
        executable_action_kinds=(ActionKind.AX_ACTION, ActionKind.TYPE_TEXT, ActionKind.WAIT),
    )
    planner.decompose(TASK, STATE)
    (_call,) = provider.calls
    system, user = _call
    assert "<one of: ax_action, type_text, wait>" in system.content
    assert "hard planning constraint" in system.content
    assert "Executor capability declaration" in user.content
    assert "ax_action, type_text, wait" in user.content
    assert "Unavailable action kinds: click, key_press, scroll" in user.content


def test_model_planner_refuses_a_plan_outside_the_capability_declaration():
    provider = FakeProvider(CAPS, replies=[_plan_json(action="click")])
    planner = ModelPlanner(
        provider,
        executable_action_kinds=(ActionKind.AX_ACTION, ActionKind.TYPE_TEXT, ActionKind.WAIT),
    )
    with pytest.raises(PlanError, match="cannot execute"):
        planner.decompose(TASK, STATE)


def test_model_planner_assigns_indices_in_order():
    reply = json.dumps(
        {
            "steps": [
                {"instruction": "first", "success_criteria": []},
                {"instruction": "second", "success_criteria": []},
            ]
        }
    )
    provider = FakeProvider(CAPS, replies=[reply])
    plan = ModelPlanner(provider).decompose(TASK, STATE)
    assert [step.index for step in plan.steps] == [0, 1]
    assert plan.steps[0].action is None
    assert plan.steps[0].target == ""


def test_model_planner_prompt_steers_criteria_at_the_durable_effect():
    provider = FakeProvider(CAPS, replies=[_plan_json()])
    ModelPlanner(provider).decompose(TASK, STATE)
    (_call,) = provider.calls
    system, _user = _call
    # The saved-value forms are offered, in the checkable-forms list.
    assert "saved value of <element title> is <exact text>" in system.content
    assert "saved value of <element title> contains <text>" in system.content
    # And the steering itself: criteria test the durable effect, a
    # save is judged against the saved artifact, and an absence
    # criterion may accompany a durable-effect criterion but never
    # substitute for one on a state-changing step.
    assert "Criteria must test the step's durable effect." in system.content
    assert "editor is not a saved note" in system.content
    assert "may accompany a" in system.content
    assert "it may never be the only criterion a" in system.content


def test_scripted_planner_records_feedback_without_changing_its_plan():
    plan = Plan(steps=(PlanStep(index=0, instruction="only step"),))
    planner = ScriptedPlanner(plan)
    assert planner.decompose(TASK, STATE) is plan
    assert planner.decompose(TASK, STATE, feedback="step 0 lacks a criterion") is plan
    assert planner.calls == [(TASK, STATE), (TASK, STATE)]
    assert planner.feedbacks == [None, "step 0 lacks a criterion"]


def test_model_planner_carries_validation_feedback_into_the_replan_request():
    provider = FakeProvider(CAPS, replies=[_plan_json(), _plan_json()])
    planner = ModelPlanner(provider)
    planner.decompose(TASK, STATE)
    planner.decompose(TASK, STATE, feedback="step 0 carries no durable-effect criterion")
    first, second = provider.calls
    assert "Plan feedback:" not in first[1].content
    assert "Plan feedback:" in second[1].content
    assert "step 0 carries no durable-effect criterion" in second[1].content
    assert "fixes every named gap" in second[1].content
