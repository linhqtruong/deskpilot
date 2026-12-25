"""U3 acceptance: the UI approver and the needs-attention surfaces.

Scripted scenarios for each card type (BUILD_PLAN U3): approval
(approve and deny), escalation (no-progress), clarification
(grounding ambiguity) — plus the protocol-level guarantees: per-call
decisions only (no session-wide grant exists), deny-by-default for
an unanswered card, and a denied action recorded in the trace like
any other record.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from deskpilot.providers.base import ChatMessage, ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.trace import load_trace
from deskpilot.types import (
    Action,
    ActionKind,
    Budget,
    FailureCategory,
    GroundedTarget,
    GroundingLayer,
    Outcome,
    Task,
)
from deskpilot.ui_approver import UIApprover
from deskpilot.ui_run import LiveRunController, build_practice_controller
from evals.stage3_demo import NOTE_TEXT

CAPS = ModelCapabilities(
    model_id="fake-1",
    vision=True,
    grounding=True,
    tool_calling=True,
    context_window=8192,
)

_DELETE_PLAN = {
    "steps": [
        {
            "instruction": f"Type the text '{NOTE_TEXT}' into the note body",
            "target": "the Note body text area",
            "action": "type_text",
            "text": NOTE_TEXT,
            "success_criteria": [f"value of Note body is {NOTE_TEXT}"],
        },
        {
            "instruction": "Delete the draft by pressing Save",
            "target": "the Save button",
            "action": "ax_action",
            "text": "AXPress",
            "success_criteria": [f"saved value of Note body is {NOTE_TEXT}"],
        },
    ],
    "rationale": "type the note, then carry out the delete-named save",
}
_NOTE_PLAN = {
    "steps": [
        {
            "instruction": f"Type the text '{NOTE_TEXT}' into the note body",
            "target": "the Note body text area",
            "action": "type_text",
            "text": NOTE_TEXT,
            "success_criteria": [f"value of Note body is {NOTE_TEXT}"],
        },
        {
            "instruction": "Save the note by activating the Save button",
            "target": "the Save button",
            "action": "ax_action",
            "text": "AXPress",
            "success_criteria": [f"saved value of Note body is {NOTE_TEXT}"],
        },
    ],
    "rationale": "write the note, then save it",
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
_VERDICT = {"passed": True, "evidence": ["fake"], "reason": "fake verifier: criteria hold"}


def _responder(plan: dict) -> object:
    def respond(messages: list[ChatMessage]) -> str:
        system = messages[0].content
        if system.startswith("You are the planner"):
            return json.dumps(plan)
        if system.startswith("You are an independent verifier"):
            return json.dumps(_VERDICT)
        raise AssertionError(f"unexpected provider call: {system[:40]!r}")

    return respond


def _run_with_answers(controller: LiveRunController, approver: UIApprover, answer: bool) -> None:
    """Run to completion, answering every card with ``answer``."""
    controller.start()
    deadline = time.monotonic() + 60
    while not controller.done:
        if approver.pending is not None:
            approver.answer(answer)
        if time.monotonic() > deadline:
            raise AssertionError("run did not finish while answering cards")
        time.sleep(0.01)
    controller.join(timeout=10)
    controller.poll()


def _delete_action() -> Action:
    return Action(
        kind=ActionKind.AX_ACTION,
        target=GroundedTarget(description="the Save button", layer=GroundingLayer.ACCESSIBILITY),
        text="AXPress",
        description="Delete the draft by pressing Save",
    )


# -- the approver itself ----------------------------------------------------


def test_card_carries_the_exact_action_target_reason_and_criteria() -> None:
    approver = UIApprover(timeout_s=None)
    approver.set_context("Delete the draft by pressing Save", ("saved value of Note body is x",))
    outcome: dict[str, object] = {}

    def decide() -> None:
        outcome["decision"] = approver.decide(
            _delete_action(), reason="irreversible action requires approval before dispatch"
        )

    thread = threading.Thread(target=decide)
    thread.start()
    deadline = time.monotonic() + 10
    while approver.pending is None:
        assert time.monotonic() < deadline
        time.sleep(0.005)
    card = approver.pending
    assert card is not None
    assert card.action_description == "Delete the draft by pressing Save"
    assert card.target_description == "the Save button"
    assert card.reason == "irreversible action requires approval before dispatch"
    assert card.risk_label == "irreversible"
    assert card.step_instruction == "Delete the draft by pressing Save"
    assert card.criteria == ("saved value of Note body is x",)
    assert "this single call only" in card.consequence
    # The run state surfaces the same card while it is pending.
    assert approver.answer(True)
    thread.join(timeout=10)
    decision = outcome["decision"]
    assert decision.approved is True  # type: ignore[attr-defined]
    assert decision.decided_by == "user (UI approval card)"  # type: ignore[attr-defined]
    assert approver.pending is None


def test_unanswered_card_denies_by_default() -> None:
    approver = UIApprover(timeout_s=0.2)
    decision = approver.decide(
        _delete_action(), reason="irreversible action requires approval before dispatch"
    )
    assert decision.approved is False
    assert "denied by default" in decision.reason
    assert approver.cards and approver.decisions == [decision]


def test_no_session_wide_grant_exists_and_every_call_asks_again() -> None:
    approver = UIApprover(timeout_s=0.2)
    for name in ("always_allow", "approve_all", "grant_session", "remember_decision"):
        assert not hasattr(approver, name)
    first = approver.decide(
        _delete_action(), reason="irreversible action requires approval before dispatch"
    )
    second = approver.decide(
        _delete_action(), reason="irreversible action requires approval before dispatch"
    )
    # Two identical calls, two cards, two decisions: nothing carried.
    assert len(approver.cards) == 2
    assert approver.cards[0].sequence == 1
    assert approver.cards[1].sequence == 2
    assert first.approved is False and second.approved is False


# -- scenarios through the loop ----------------------------------------------


def test_approved_irreversible_action_executes(tmp_path: Path) -> None:
    approver = UIApprover(timeout_s=None)
    out_dir = tmp_path / "approve"
    out_dir.mkdir()
    controller = build_practice_controller(
        task=Task(task_id="ui-approve", instruction="type the note, then delete the draft"),
        out_dir=out_dir,
        provider=FakeProvider(CAPS, responder=_responder(_DELETE_PLAN)),  # type: ignore[arg-type]
        approver=approver,
        provider_id="fake",
    )
    _run_with_answers(controller, approver, True)
    state = controller.poll()
    assert state.result is not None
    assert state.result.outcome is Outcome.SUCCESS
    assert len(approver.cards) == 1
    assert approver.cards[0].criteria == (f"saved value of Note body is {NOTE_TEXT}",)
    trace = load_trace(out_dir / "trace.jsonl")
    performed = [s for s in trace.steps if "performed AXPress" in s.diff_summary]
    assert performed, "the approved action must be in the trace as performed"


def test_denied_irreversible_action_ends_human_denied_and_is_traced(
    tmp_path: Path,
) -> None:
    approver = UIApprover(timeout_s=None)
    out_dir = tmp_path / "deny"
    out_dir.mkdir()
    controller = build_practice_controller(
        task=Task(task_id="ui-deny", instruction="type the note, then delete the draft"),
        out_dir=out_dir,
        provider=FakeProvider(CAPS, responder=_responder(_DELETE_PLAN)),  # type: ignore[arg-type]
        approver=approver,
        # A wide no-progress window keeps this scenario on the pure
        # denial path: with the default window, repeated denials of
        # the same action also trip the no-progress detector and the
        # run closes needs_human — still labelled human_denied, by
        # the earliest-failure rule (see the escalation test).
        budget=Budget(max_steps=50, max_wall_clock_s=900.0, no_progress_window=10),
        provider_id="fake",
    )
    _run_with_answers(controller, approver, False)
    state = controller.poll()
    assert state.result is not None
    assert state.result.outcome is Outcome.FAILURE
    assert state.result.failure is not None
    assert state.result.failure.category is FailureCategory.HUMAN_DENIED
    # The terminal view says the user declined, in plain language.
    assert state.display is not None
    assert state.display.failure_plain is not None
    assert "Declined — the action was declined by the user" in state.display.failure_plain
    # Per-call: the retry and the replan each asked again — no grant.
    assert len(approver.cards) >= 2
    assert all(not decision.approved for decision in approver.decisions)
    # The denial is recorded in the trace like any other record.
    trace = load_trace(out_dir / "trace.jsonl")
    blocked = [s for s in trace.steps if "blocked by safety gate" in s.diff_summary]
    assert blocked, "the denied action must be in the trace as blocked"
    assert all("performed AXPress" not in s.diff_summary for s in trace.steps)


def test_no_progress_escalation_surface(tmp_path: Path) -> None:
    out_dir = tmp_path / "stuck"
    out_dir.mkdir()
    controller = build_practice_controller(
        task=Task(task_id="ui-stuck", instruction="write the note and save it"),
        out_dir=out_dir,
        provider=FakeProvider(CAPS, responder=_responder(_NOTE_PLAN)),  # type: ignore[arg-type]
        broken_save=True,
        step_verifier="state",
        provider_id="fake",
    )
    controller.start()
    controller.join(timeout=60)
    state = controller.poll()
    assert state.result is not None
    assert state.result.outcome is Outcome.NEEDS_HUMAN
    assert state.attention is not None
    assert state.attention.kind == "escalation"
    assert "no-progress escalation" in state.attention.body


def test_grounding_ambiguity_clarification_surface(tmp_path: Path) -> None:
    out_dir = tmp_path / "email"
    out_dir.mkdir()
    controller = build_practice_controller(
        task=Task(task_id="ui-email", instruction="email the note to the team"),
        out_dir=out_dir,
        provider=FakeProvider(CAPS, responder=_responder(_EMAIL_PLAN)),  # type: ignore[arg-type]
        provider_id="fake",
    )
    controller.start()
    controller.join(timeout=60)
    state = controller.poll()
    assert state.result is not None
    assert state.result.failure is not None
    assert state.result.failure.category is FailureCategory.GROUNDING_ERROR
    assert state.attention is not None
    assert state.attention.kind == "clarification"
    assert "Email button" in state.attention.body
