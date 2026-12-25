"""Stage 3 live-smoke harness tests: the wiring, exercised offline.

The harness exists to run the loop against a real model; these tests
run it against an Ollama provider on a stub transport, so the wiring —
model planner, model step verifier, deterministic finish gate, meter
accounting, sealed traces, script-computed summary — is proven without
any server. The stub answers by prompt shape: a two-step note plan for
ordinary tasks, a plan aimed at a nonexistent Email button for the
email task, and a pass verdict for every verification.
"""

from __future__ import annotations

import json
from pathlib import Path

from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.metering import MeteredProvider
from deskpilot.providers.ollama import OllamaConfig, OllamaProvider
from evals.stage3_demo import NOTE_TEXT
from evals.stage3_live_smoke import (
    SMOKE_TASKS,
    compare_four_summaries,
    compare_summaries,
    compare_three_summaries,
    run_smoke,
    summarize,
)

CAPS = ModelCapabilities(
    model_id="qwen3-vl:8b-instruct",
    vision=True,
    grounding=True,
    tool_calling=True,
    context_window=262144,
)

_NOTE_PLAN = {
    "steps": [
        {
            "instruction": "type the note text into the note body",
            "target": "the Note body text area",
            "action": "type_text",
            "text": NOTE_TEXT,
            "success_criteria": [f"value of Note body is {NOTE_TEXT}"],
        },
        {
            "instruction": "press Save to keep the note",
            "target": "the Save button",
            "action": "ax_action",
            "text": "AXPress",
            "success_criteria": ["value of Status is Saved"],
        },
    ],
    "rationale": "write the note, then save it",
}

_EMAIL_PLAN = {
    "steps": [
        {
            "instruction": "press the Email button to send the note",
            "target": "the Email button",
            "action": "ax_action",
            "text": "AXPress",
            "success_criteria": ["element exists: Email sent"],
        }
    ],
    "rationale": "send the note by email",
}


def _stub_transport(url, payload, headers):
    messages = payload["messages"]
    system = messages[0]["content"]
    user = messages[-1]["content"]
    if "planner of a desktop automation agent" in system:
        plan = _EMAIL_PLAN if "email" in user.lower() else _NOTE_PLAN
        content = json.dumps(plan)
    elif "independent verifier" in system:
        content = json.dumps({"passed": True, "evidence": ["stub evidence"], "reason": "stub pass"})
    else:  # pragma: no cover - a prompt shape the harness never sends
        raise AssertionError(f"unexpected prompt: {system!r}")
    return {
        "model": "qwen3-vl:8b-instruct",
        "message": {"role": "assistant", "content": content},
        "prompt_eval_count": 100,
        "eval_count": 50,
    }


def _factory() -> MeteredProvider:
    inner = OllamaProvider(
        OllamaConfig(
            model="qwen3-vl:8b-instruct",
            capabilities=CAPS,
            temperature=0.0,
        ),
        transport=_stub_transport,
    )
    return MeteredProvider(inner)


def _task(task_id: str):
    return next(task for task in SMOKE_TASKS if task.task_id == task_id)


def test_live_smoke_wiring_closes_a_note_task_through_the_gate(tmp_path: Path):
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-note-save")], provider_factory=_factory)
    summary = summarize(out)
    assert summary["runs_attempted"] == 1
    assert summary["outcomes"] == {"success": 1}
    run = summary["runs"][0]  # type: ignore[index]
    assert run["finish_gate_verdict"] is True
    assert run["grounding_by_layer"] == {"accessibility": 2}
    assert run["grounding_by_path"] == {"title": 2}
    assert run["model_calls"] > 0
    assert run["tokens_in"] > 0
    assert (out / "smoke-note-save" / "ledger.json").exists()
    assert (out / "SUMMARY.md").exists()


def _summary_row(**overrides):
    row = {
        "task_id": "smoke-note-save",
        "outcome": "failure",
        "failure_category": "planning_error",
        "failure_secondary_categories": [],
        "steps_taken": 4,
        "model_calls": 6,
        "tokens_in": 100,
        "tokens_out": 50,
        "finish_gate_verdict": None,
        "model_passed_gate_refused": False,
        "model_refused_gate_passed": False,
    }
    row.update(overrides)
    return row


def _summary(runs):
    return {
        "model": "qwen3-vl:8b-instruct",
        "host": "mac-m2 (192.168.68.65)",
        "temperature": 0.0,
        "outcomes": {"failure": len(runs)},
        "failure_categories": {},
        "disagreements": {"model_passed_gate_refused": [], "model_refused_gate_passed": []},
        "runs": runs,
    }


def test_compare_summaries_reports_outcome_label_steps_and_tokens():
    before = _summary([_summary_row()])
    after = _summary(
        [
            _summary_row(
                outcome="success",
                failure_category=None,
                steps_taken=2,
                tokens_in=80,
                tokens_out=40,
                finish_gate_verdict=True,
            )
        ]
    )
    comparison = compare_summaries(before, after)
    assert comparison["tasks_compared"] == 1
    (row,) = comparison["runs"]
    assert row["outcome_before"] == "failure" and row["outcome_after"] == "success"
    assert row["primary_label_before"] == "planning_error"
    assert row["primary_label_after"] is None
    assert row["steps_delta"] == -2
    assert row["tokens_total_before"] == 150
    assert row["tokens_total_after"] == 120
    assert row["tokens_total_delta"] == -30
    assert row["finish_gate_verdict_after"] is True


def test_live_smoke_wiring_labels_an_impossible_task(tmp_path: Path):
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-impossible-email")], provider_factory=_factory)
    summary = summarize(out)
    assert summary["outcomes"] == {"failure": 1}
    assert summary["failure_categories"] == {"grounding_error": 1}
    assert summary["grounding_failures"] >= 1
    run = summary["runs"][0]  # type: ignore[index]
    assert run["finish_gate_verdict"] is None
    assert run["grounding_by_path"].get("refused-unresolved", 0) >= 1


def test_compare_three_summaries_reports_all_three_generations():
    first = _summary([_summary_row()])
    second = _summary(
        [_summary_row(failure_category="grounding_error", steps_taken=0, tokens_in=90)]
    )
    third = _summary(
        [
            _summary_row(
                outcome="success",
                failure_category=None,
                steps_taken=2,
                tokens_in=80,
                tokens_out=40,
                finish_gate_verdict=True,
            )
        ]
    )
    third["grounding_by_path"] = {"title": 2}
    third["grounding_failures"] = 0
    comparison = compare_three_summaries([first, second, third])
    assert comparison["tasks_compared"] == 1
    (row,) = comparison["runs"]
    assert row["outcomes"] == ["failure", "failure", "success"]
    assert row["primary_labels"] == ["planning_error", "grounding_error", None]
    assert row["steps"] == [4, 0, 2]
    assert row["tokens_total"] == [150, 140, 120]
    assert row["finish_gate_verdicts"] == [None, None, True]
    assert comparison["total_steps"] == [4, 0, 2]
    assert comparison["total_tokens"] == [150, 140, 120]
    # Generations whose summaries predate path recording report None,
    # never an inferred count.
    assert comparison["grounding_by_path"] == [None, None, {"title": 2}]


def test_compare_four_summaries_reports_all_four_generations():
    first = _summary([_summary_row()])
    second = _summary(
        [_summary_row(failure_category="grounding_error", steps_taken=0, tokens_in=90)]
    )
    third = _summary(
        [
            _summary_row(
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                model_passed_gate_refused=True,
            )
        ]
    )
    third["grounding_by_path"] = {"title": 1, "role": 1}
    third["grounding_failures"] = 0
    fourth = _summary(
        [
            _summary_row(
                outcome="success",
                failure_category=None,
                steps_taken=2,
                tokens_in=80,
                tokens_out=40,
                finish_gate_verdict=True,
            )
        ]
    )
    fourth["grounding_by_path"] = {"title": 2}
    fourth["grounding_failures"] = 0
    fourth["criteria_by_path"] = {"role": 1, "title": 1}
    fourth["actionability_refusals"] = 0
    comparison = compare_four_summaries([first, second, third, fourth])
    assert comparison["tasks_compared"] == 1
    (row,) = comparison["runs"]
    assert row["outcomes"] == ["failure", "failure", "failure", "success"]
    assert row["primary_labels"] == [
        "planning_error",
        "grounding_error",
        "verification_gap",
        None,
    ]
    assert row["steps"] == [4, 0, 2, 2]
    assert row["tokens_total"] == [150, 140, 150, 120]
    assert row["finish_gate_verdicts"] == [None, None, False, True]
    # The disagreement is a first-class per-task row across generations.
    assert row["disagreements"] == [None, None, "model-passed/gate-refused", None]
    assert comparison["total_steps"] == [4, 0, 2, 2]
    assert comparison["total_tokens"] == [150, 140, 150, 120]
    # Fields a generation's summary predates report None, never an
    # inferred count.
    assert comparison["grounding_by_path"] == [None, None, {"title": 1, "role": 1}, {"title": 2}]
    assert comparison["criteria_by_path"] == [None, None, None, {"role": 1, "title": 1}]
    assert comparison["actionability_refusals"] == [None, None, None, 0]
