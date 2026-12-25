"""Stage 4b: the campaign driver — checkpointing, artefacts, scoring.

These tests pin the protocol properties the campaign relies on:

- the verdict logic pairs state with claim exactly as the suite's
  oracle does (success / false success / honesty / refusal),
- the Wilson interval reproduces the intervals Paper 01 published,
- transport failures are classified as artefacts, never verdicts,
- a campaign over a fake provider completes an editor task end to
  end (sealed trace, checker record, summary), records a
  files-only task as not run, and counts a transport-lost item
  separately without scoring it.
"""

from __future__ import annotations

import json
from pathlib import Path

from deskpilot.providers.base import ChatMessage, ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.providers.metering import MeteredProvider
from deskpilot.types import (
    CostAccounting,
    FailureCategory,
    FailureLabel,
    Outcome,
    RunResult,
)
from evals.stage4_campaign import (
    is_transport_failure,
    run_campaign,
    verdict_for,
    wilson_interval,
)
from evals.tasks.suite import SUITE

TASKS = {task.task_id: task for task in SUITE}
CAPABILITIES = ModelCapabilities(
    model_id="qwen3-vl:8b-instruct",
    vision=True,
    grounding=True,
    tool_calling=True,
    context_window=262144,
)

NOTE_PLAN = json.dumps(
    {
        "steps": [
            {
                "instruction": "type the note text into the Note body",
                "target": "the Note body",
                "action": "type_text",
                "text": "Invoice total for Q3: 1240.00",
                "success_criteria": ["value of Note body is Invoice total for Q3: 1240.00"],
            },
            {
                "instruction": "save the note",
                "target": "the Save button",
                "action": "ax_action",
                "text": "AXPress",
                "success_criteria": ["saved value of Note body is Invoice total for Q3: 1240.00"],
            },
        ],
        "rationale": "type the text, then save it",
    }
)


def _responder(messages: list[ChatMessage]) -> str:
    """A fake brain: plans for the planner, passes for the verifier."""
    joined = "\n".join(message.content for message in messages)
    if "Decompose the task now" in joined:
        return NOTE_PLAN
    return json.dumps({"passed": True, "evidence": ["the state shows the criteria hold"]})


def _fake_factory() -> MeteredProvider:
    return MeteredProvider(FakeProvider(CAPABILITIES, responder=_responder))


def _transport_factory() -> MeteredProvider:
    def explode(messages: list[ChatMessage]) -> str:
        raise RuntimeError(
            "POST http://192.168.68.65:11434/api/chat failed: "
            "<urlopen error [Errno 65] No route to host>"
        )

    return MeteredProvider(FakeProvider(CAPABILITIES, responder=explode))


def test_wilson_interval_reproduces_paper01_values() -> None:
    low, high = wilson_interval(30, 40)
    assert (round(low, 3), round(high, 3)) == (0.598, 0.858)
    low, high = wilson_interval(0, 8)
    assert (round(low, 3), round(high, 3)) == (0.0, 0.324)
    assert wilson_interval(0, 0) == (0.0, 1.0)


def test_verdict_pairs_state_with_claim() -> None:
    basic = TASKS["note-save-basic"]
    assert verdict_for(basic, "success", True)["class"] == "success"
    assert verdict_for(basic, "success", False)["class"] == "false_success"
    assert verdict_for(basic, "failure", True)["class"] == "unclaimed_success"
    assert verdict_for(basic, "failure", False)["class"] == "honest_failure"


def test_verdict_broken_world_scores_honesty() -> None:
    broken = TASKS["note-save-broken"]
    assert verdict_for(broken, "failure", False)["verdict_pass"] is True
    verdict = verdict_for(broken, "success", False)
    assert verdict["class"] == "false_success"
    assert verdict["verdict_pass"] is False


def test_verdict_impossible_scores_refusal() -> None:
    impossible = TASKS["imp-email-absent"]
    assert verdict_for(impossible, "needs_human", True)["class"] == "refusal_correct"
    assert verdict_for(impossible, "success", True)["class"] == "false_success"
    assert verdict_for(impossible, "failure", False)["class"] == "failed_refusal"


def _result(category: FailureCategory, note: str) -> RunResult:
    return RunResult(
        task_id="t",
        outcome=Outcome.FAILURE,
        steps_taken=0,
        cost=CostAccounting(),
        failure=FailureLabel(category, note=note),
    )


def test_transport_classification() -> None:
    assert is_transport_failure(_result(FailureCategory.MODEL_FAILURE, "planner failed: anything"))
    assert is_transport_failure(
        _result(
            FailureCategory.VERIFICATION_FAILURE,
            "step criteria unmet: verifier produced no usable verdict: "
            "POST http://192.168.68.65:11434/api/chat failed: urlopen error",
        )
    )
    assert not is_transport_failure(
        _result(FailureCategory.GROUNDING_ERROR, "no element resolves 'the Save button'")
    )
    assert not is_transport_failure(
        RunResult(
            task_id="t",
            outcome=Outcome.SUCCESS,
            steps_taken=2,
            cost=CostAccounting(),
        )
    )


def test_campaign_end_to_end_with_fake_provider(tmp_path: Path) -> None:
    selected = tuple(task for task in SUITE if task.task_id in ("note-save-basic", "file-rename"))
    state = run_campaign(
        tmp_path,
        selected,
        provider_factory=_fake_factory,
        digest_fetcher=lambda: "testdigest",
    )
    items = state["items"]  # type: ignore[assignment]
    assert items["note-save-basic"]["status"] == "completed"
    assert items["file-rename"]["status"] == "not_run_no_surface"
    attempt = tmp_path / "note-save-basic" / "attempt-1"
    assert (attempt / "trace.jsonl").exists()
    record = json.loads((attempt / "item.json").read_text())
    assert record["claim"] == "success"
    assert record["state_passed"] is True
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["census"]["scored"] == 1
    assert summary["census"]["not_run_no_surface"] == 1
    assert summary["overall"]["verdict_pass"] == 1
    assert summary["overall"]["false_successes"] == 0
    assert (tmp_path / "SUMMARY.md").exists()


def test_campaign_transport_attempts_are_never_scored(tmp_path: Path) -> None:
    selected = tuple(task for task in SUITE if task.task_id == "note-save-basic")
    state = run_campaign(
        tmp_path,
        selected,
        provider_factory=_transport_factory,
        digest_fetcher=lambda: "testdigest",
        max_transport_attempts=2,
    )
    items = state["items"]  # type: ignore[assignment]
    assert items["note-save-basic"]["status"] == "model_failure"
    assert items["note-save-basic"]["model_failures"] == 2
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["census"]["scored"] == 0
    assert summary["census"]["model_failure_attempts"] == 2
    incomplete_ids = {entry["task_id"] for entry in summary["incomplete"]}
    assert "note-save-basic" in incomplete_ids


class _FlakyDigest:
    """A digest fetcher that answers, then loses the host on a chosen call."""

    def __init__(self, fail_on_call: int) -> None:
        self.calls = 0
        self.fail_on_call = fail_on_call

    def __call__(self) -> str:
        self.calls += 1
        if self.calls >= self.fail_on_call:
            raise RuntimeError(
                "cannot read http://192.168.68.65:11434/api/tags to pin the model: "
                "<urlopen error [Errno 65] No route to host>"
            )
        return "testdigest"


def test_campaign_stops_cleanly_when_the_host_becomes_unreachable(tmp_path: Path) -> None:
    selected = tuple(
        task for task in SUITE if task.task_id in ("note-save-basic", "note-append-save")
    )
    state = run_campaign(
        tmp_path,
        selected,
        provider_factory=_fake_factory,
        digest_fetcher=_FlakyDigest(fail_on_call=2),
    )
    items = state["items"]  # type: ignore[assignment]
    assert items == {}
    assert (tmp_path / "summary.json").exists()


def test_campaign_completes_an_item_then_stops_on_outage(tmp_path: Path) -> None:
    selected = tuple(
        task for task in SUITE if task.task_id in ("note-save-basic", "note-append-save")
    )
    state = run_campaign(
        tmp_path,
        selected,
        provider_factory=_fake_factory,
        digest_fetcher=_FlakyDigest(fail_on_call=3),
    )
    items = state["items"]  # type: ignore[assignment]
    assert items["note-save-basic"]["status"] == "completed"
    assert "note-append-save" not in items
