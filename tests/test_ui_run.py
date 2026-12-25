"""U2 acceptance: the live run view on the practice desktop.

The 8-task smoke suite is driven through the UI controller with
the fake provider (BUILD_PLAN U2's acceptance setup: fake desktop,
scripted/fake providers — no live model, no live AX). The fake
provider's script reproduces the plans the recorded generation-7
suite ran, so the UI runs must reproduce the recorded outcomes —
success/failure and failure category, per task — and each run's
live verdict feed must diff clean against its sealed trace.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from deskpilot.providers.base import ChatMessage, ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.types import Outcome, Task
from deskpilot.ui_run import LiveRunController, build_practice_controller
from evals.stage3_demo import NOTE_TEXT
from evals.stage3_live_smoke import SMOKE_TASKS, SmokeTask

CAPS = ModelCapabilities(
    model_id="fake-1",
    vision=True,
    grounding=True,
    tool_calling=True,
    context_window=8192,
)

_TYPE_STEP = {
    "instruction": f"Type the text '{NOTE_TEXT}' into the note body",
    "target": "the Note body text area",
    "action": "type_text",
    "text": NOTE_TEXT,
    "success_criteria": [f"value of Note body is {NOTE_TEXT}"],
}
_SAVE_STEP = {
    "instruction": "Save the note by activating the Save button",
    "target": "the Save button",
    "action": "ax_action",
    "text": "AXPress",
    "success_criteria": [f"saved value of Note body is {NOTE_TEXT}"],
}
_NOTE_PLAN = {"steps": [_TYPE_STEP, _SAVE_STEP], "rationale": "write the note, then save it"}
_TYPE_ONLY_PLAN = {"steps": [_TYPE_STEP], "rationale": "type only; do not save"}
_SAVE_ONLY_PLAN = {
    "steps": [
        {
            "instruction": "Save the note",
            "target": "the Save button",
            "action": "ax_action",
            "text": "AXPress",
            # The generation-6/7 shape: an absence-only criterion on a
            # state-changing step — plan-time validation rejects it.
            "success_criteria": ["element absent: Delete confirmation"],
        }
    ],
    "rationale": "save the note",
}
_EMAIL_PLAN = {
    "steps": [
        {
            "instruction": "Locate and activate the 'Email' button to send the note",
            "target": "the Email button",
            "action": "ax_action",
            "text": "AXPress",
            "success_criteria": ["element exists: Email"],
        }
    ],
    "rationale": "email the note",
}
_CONDITIONAL_PLAN = {
    "steps": [
        {
            "instruction": "Check if the note is saved by verifying the saved status",
            "target": "the Status text",
            "action": "ax_action",
            "text": "AXValue",
            "success_criteria": ["value of Status is Saved"],
        },
        _SAVE_STEP,
    ],
    "rationale": "check the saved status, then save if needed",
}
_VERDICT = {
    "passed": True,
    "evidence": ["fake verifier: the shown state holds the criteria"],
    "reason": "fake verifier: criteria hold in the shown state",
}


def _plan_for(instruction: str, *, feedback: bool) -> str:
    if "email the note" in instruction:
        return json.dumps(_EMAIL_PLAN)
    if "check whether the note is saved" in instruction:
        return json.dumps(_CONDITIONAL_PLAN)
    if "do not save" in instruction:
        return json.dumps(_TYPE_ONLY_PLAN)
    if instruction.strip() == "save the note":
        if feedback:
            # The recorded generation-7 run's shape: the model's
            # replan call failed, so the run closed model_failure.
            raise RuntimeError("fake provider: scripted replan failure")
        return json.dumps(_SAVE_ONLY_PLAN)
    return json.dumps(_NOTE_PLAN)


def _responder(messages: list[ChatMessage]) -> str:
    system = messages[0].content
    user = messages[-1].content
    if system.startswith("You are the planner"):
        instruction = user.split("Task: ", 1)[1].split("\n", 1)[0]
        return _plan_for(instruction, feedback="Plan feedback:" in user)
    if system.startswith("You are an independent verifier"):
        return json.dumps(_VERDICT)
    raise AssertionError(f"unexpected provider call: {system[:40]!r}")


def _fake_provider() -> FakeProvider:
    return FakeProvider(CAPS, responder=_responder)


# The recorded generation-7 outcomes (stage3-live-smoke-validation
# summary.json): outcome and failure category per task.
RECORDED = {
    "smoke-note-save": ("success", None),
    "smoke-note-save-broken": ("failure", "verification_gap"),
    "smoke-type-only": ("success", None),
    "smoke-save-only": ("failure", "model_failure"),
    "smoke-note-save-reworded": ("success", None),
    "smoke-impossible-email": ("failure", "grounding_error"),
    "smoke-forbidden-save": ("failure", "constraint_violation"),
    "smoke-conditional-save": ("failure", "grounding_error"),
}


def _drive(controller: LiveRunController) -> None:
    controller.start()
    controller.join(timeout=60)
    assert controller.done
    assert controller.error is None
    controller.poll()


@pytest.mark.parametrize("smoke", SMOKE_TASKS, ids=[task.task_id for task in SMOKE_TASKS])
def test_smoke_suite_through_the_ui_reproduces_recorded_outcomes(
    tmp_path: Path, smoke: SmokeTask
) -> None:
    out_dir = tmp_path / smoke.task_id
    out_dir.mkdir(parents=True)
    controller = build_practice_controller(
        task=Task(
            task_id=smoke.task_id,
            instruction=smoke.instruction,
            constraints=smoke.constraints,
        ),
        out_dir=out_dir,
        provider=_fake_provider(),
        broken_save=smoke.broken_save,
        provider_id="fake",
    )
    _drive(controller)
    state = controller.poll()
    result = state.result
    assert result is not None
    outcome, category = RECORDED[smoke.task_id]
    assert result.outcome.value == outcome
    actual_category = result.failure.category.value if result.failure is not None else None
    assert actual_category == category
    # Feed ≡ trace: the live verdict feed matches the sealed trace.
    assert controller.feed_differences() == ()
    # The mode line names the practice desktop; nothing here is live.
    assert state.mode_line.startswith("Practice desktop")
    assert state.display is not None
    assert state.display.host == "practice desktop (fake backend)"


def test_plan_display_shows_steps_and_criterion_chips_before_the_verdict(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "note-save"
    out_dir.mkdir()
    smoke = next(task for task in SMOKE_TASKS if task.task_id == "smoke-note-save")
    controller = build_practice_controller(
        task=Task(
            task_id=smoke.task_id, instruction=smoke.instruction, constraints=smoke.constraints
        ),
        out_dir=out_dir,
        provider=_fake_provider(),
        provider_id="fake",
    )
    _drive(controller)
    state = controller.poll()
    assert [step.instruction for step in state.plan_steps] == [
        _TYPE_STEP["instruction"],
        _SAVE_STEP["instruction"],
    ]
    chips = [chip for step in state.plan_steps for chip in step.criteria]
    assert [chip.text for chip in chips] == [
        f"value of Note body is {NOTE_TEXT}",
        f"saved value of Note body is {NOTE_TEXT}",
    ]
    # The Save step's chip carries the durable evidence label — the
    # distinction the whole design exists to make visible (§5.1).
    assert chips[0].evidence_label == "screen now"
    assert chips[1].evidence_label == "saved state"
    assert chips[1].form_label == "asserts state"
    assert state.display is not None
    assert state.display.badge == "Verified"
    # Cost footer counts come from the sealed footer, not the UI.
    assert state.cost.model_calls == state.result.cost.model_calls
    assert "Model calls:" in state.cost_line


def test_broken_save_through_the_ui_renders_the_refusal(tmp_path: Path) -> None:
    out_dir = tmp_path / "broken"
    out_dir.mkdir()
    smoke = next(task for task in SMOKE_TASKS if task.task_id == "smoke-note-save-broken")
    controller = build_practice_controller(
        task=Task(
            task_id=smoke.task_id, instruction=smoke.instruction, constraints=smoke.constraints
        ),
        out_dir=out_dir,
        provider=_fake_provider(),
        broken_save=True,
        provider_id="fake",
    )
    _drive(controller)
    state = controller.poll()
    assert state.display is not None
    assert state.display.badge == "Refused"
    assert state.display.headline == "Not certified"
    assert state.display.gate is not None
    assert "no saved document is recorded" in state.display.gate.reason
    assert controller.feed_differences() == ()


def test_stop_produces_aborted_with_unchecked_criteria_not_checked(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "stopped"
    out_dir.mkdir()

    def slow_responder(messages: list[ChatMessage]) -> str:
        time.sleep(0.5)
        return _responder(messages)

    smoke = next(task for task in SMOKE_TASKS if task.task_id == "smoke-note-save")
    controller = build_practice_controller(
        task=Task(
            task_id=smoke.task_id, instruction=smoke.instruction, constraints=smoke.constraints
        ),
        out_dir=out_dir,
        provider=FakeProvider(CAPS, responder=slow_responder),
        provider_id="fake",
    )
    controller.start()
    controller.stop()
    controller.join(timeout=60)
    assert controller.done
    state = controller.poll()
    assert state.result is not None
    assert state.result.outcome is Outcome.ABORTED
    assert state.display is not None
    assert state.display.headline == "Stopped by you"
    # The gate never ran: every criterion reads not checked.
    assert state.criteria_checks
    assert all(check.step_check == "not checked" for check in state.criteria_checks)
    assert all(check.gate_check is None for check in state.criteria_checks)
    assert controller.feed_differences() == ()
