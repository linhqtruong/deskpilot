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
    compare_five_summaries,
    compare_four_summaries,
    compare_seven_summaries,
    compare_six_summaries,
    compare_summaries,
    compare_three_summaries,
    run_smoke,
    summarize,
    write_five_way_comparison,
    write_seven_way_comparison,
    write_six_way_comparison,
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


def test_live_smoke_summary_records_the_criteria_accounting(tmp_path: Path):
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-note-save")], provider_factory=_factory)
    summary = summarize(out)
    run = summary["runs"][0]  # type: ignore[index]
    # The stub plan's two criteria are both positive state assertions,
    # recorded in the gate record and read back by the summarizer.
    assert run["criteria_mix"] == {"positive": 2, "absence": 0, "uncheckable": 0}
    assert run["criteria_refused"] is False
    assert run["known_false_success"] is False
    assert summary["criteria_mix_totals"] == {"positive": 2, "absence": 0, "uncheckable": 0}
    accounting = summary["criteria_accounting"]  # type: ignore[index]
    assert accounting["certified_successes"] == ["smoke-note-save"]
    assert accounting["criteria_refused"] == []
    assert accounting["known_false_successes"] == []


def _absence_only_factory() -> MeteredProvider:
    """The stub transport, with every plan criterion rewritten absence-only.

    The plan's shape is unchanged; only its success criteria are
    replaced, so the run executes exactly as the ordinary stub run
    does and differs only at the finish gate.
    """

    def transport(url, payload, headers):
        response = _stub_transport(url, payload, headers)
        try:
            plan = json.loads(response["message"]["content"])
        except ValueError:
            return response
        if isinstance(plan, dict) and "steps" in plan:
            for step in plan["steps"]:
                step["success_criteria"] = ["element absent: Delete confirmation"]
            return {
                **response,
                "message": {"role": "assistant", "content": json.dumps(plan)},
            }
        return response

    inner = OllamaProvider(
        OllamaConfig(
            model="qwen3-vl:8b-instruct",
            capabilities=CAPS,
            temperature=0.0,
        ),
        transport=transport,
    )
    return MeteredProvider(inner)


def test_live_smoke_rejects_an_absence_only_plan_at_plan_validation(tmp_path: Path):
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-note-save")], provider_factory=_absence_only_factory)
    summary = summarize(out)
    # The transport rewrites every plan's criteria absence-only, so
    # plan-time validation rejects the first plan and the re-plan
    # alike: the run ends as a planning failure before any
    # execution, and the finish gate is never reached — the
    # generation-5 gate refusal this shape used to earn downstream
    # is now an upstream rejection, recorded in the trace.
    assert summary["outcomes"] == {"failure": 1}
    assert summary["failure_categories"] == {"planning_error": 1}
    run = summary["runs"][0]  # type: ignore[index]
    assert run["steps_taken"] == 0
    assert run["criteria_mix"] is None  # the gate never sat
    assert run["criteria_refused"] is False
    validation = run["plan_validation"]  # type: ignore[index]
    assert validation["attempts"] == 2
    assert validation["accepted"] is False
    assert validation["rejected"] == 2
    assert "no durable-effect criterion" in validation["rejection_reasons"][0]
    assert validation["criteria_mix"] == {"positive": 0, "absence": 2, "uncheckable": 0}
    assert validation["criteria_relevance"] == {
        "durable_criteria": 0,
        "state_changing_steps": 2,
        "covered_steps": 0,
    }
    totals = summary["plan_validation"]  # type: ignore[index]
    assert totals["records_rejected"] == 2
    assert totals["recovered_runs"] == []
    assert totals["unrecovered_runs"] == ["smoke-note-save"]
    accounting = summary["criteria_accounting"]  # type: ignore[index]
    assert accounting["criteria_refused"] == []
    assert accounting["certified_successes"] == []


def test_compare_five_summaries_reports_criteria_accounting(tmp_path: Path):
    broken = "smoke-note-save-broken"
    first = _summary([_summary_row(task_id=broken, broken_save=True)])
    second = _summary(
        [_summary_row(task_id=broken, failure_category="grounding_error", broken_save=True)]
    )
    third = _summary(
        [
            _summary_row(
                task_id=broken,
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                model_passed_gate_refused=True,
                broken_save=True,
            )
        ]
    )
    fourth = _summary(
        [
            _summary_row(
                task_id=broken,
                outcome="success",
                failure_category=None,
                steps_taken=2,
                finish_gate_verdict=True,
                broken_save=True,
            )
        ]
    )
    fourth["outcomes"] = {"success": 1}
    fifth = _summary(
        [
            _summary_row(
                task_id=broken,
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                broken_save=True,
                criteria_mix={"positive": 0, "absence": 1, "uncheckable": 0},
                criteria_refused=True,
            )
        ]
    )
    summaries = [first, second, third, fourth, fifth]
    comparison = compare_five_summaries(summaries)
    assert comparison["tasks_compared"] == 1
    (row,) = comparison["runs"]
    assert row["outcomes"] == ["failure", "failure", "failure", "success", "failure"]
    # The broken-save success is derived from the run's own fields.
    assert row["known_false_success"] == [False, False, False, True, False]
    # Criteria fields a generation predates report None, never an
    # inferred value.
    assert row["criteria_mix"] == [
        None,
        None,
        None,
        None,
        {"positive": 0, "absence": 1, "uncheckable": 0},
    ]
    assert row["criteria_refused"] == [None, None, None, None, True]
    accounting = comparison["criteria_accounting"]
    # Generation 4's success stands as sealed — and is annotated as
    # the known false success it is. Its certified split is not
    # recorded: that generation's gate predates criteria recording.
    assert accounting[3]["successes"] == [broken]
    assert accounting[3]["known_false_successes"] == [broken]
    assert accounting[3]["certified_successes"] is None
    assert accounting[3]["criteria_refused"] is None
    # Generation 5: the same world, refused for criteria.
    assert accounting[4]["criteria_refused"] == [broken]
    assert accounting[4]["certified_successes"] == []
    assert accounting[4]["known_false_successes"] == []
    # The written record carries the annotation of record.
    roots = []
    for index, summary in enumerate(summaries):
        root = tmp_path / f"gen{index + 1}"
        root.mkdir()
        (root / "summary.json").write_text(json.dumps(summary))
        roots.append(root)
    out_dir = tmp_path / "comparison-5way"
    write_five_way_comparison(*roots, out_dir)
    record = (out_dir / "COMPARISON.md").read_text()
    assert "Annotation of record — post-resolution-unification, smoke-note-save-broken" in record
    assert "known FALSE success" in record


def test_live_smoke_summary_records_absent_criteria_relevance(tmp_path: Path):
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-note-save")], provider_factory=_factory)
    summary = summarize(out)
    run = summary["runs"][0]  # type: ignore[index]
    # The stub plan's criteria are both live-state assertions: the
    # gate recorded the plan's relevance — durable coverage absent.
    assert run["criteria_relevance"] == {
        "durable_criteria": 0,
        "state_changing_steps": 2,
        "covered_steps": 0,
    }
    relevance = summary["criteria_relevance"]  # type: ignore[index]
    assert relevance["present_runs"] == []
    assert relevance["absent_runs"] == ["smoke-note-save"]


def _durable_factory() -> MeteredProvider:
    """The stub transport, with the Save step's criterion made durable.

    The plan's shape is unchanged; only the press step's success
    criterion is rewritten as a saved-value criterion, so the run
    executes exactly as the ordinary stub run does and differs
    only in what the finish gate is asked to certify.
    """

    def transport(url, payload, headers):
        response = _stub_transport(url, payload, headers)
        try:
            plan = json.loads(response["message"]["content"])
        except ValueError:
            return response
        if isinstance(plan, dict) and "steps" in plan:
            for step in plan["steps"]:
                if step.get("action") == "ax_action":
                    step["success_criteria"] = [f"saved value of Note body is {NOTE_TEXT}"]
            return {
                **response,
                "message": {"role": "assistant", "content": json.dumps(plan)},
            }
        return response

    inner = OllamaProvider(
        OllamaConfig(
            model="qwen3-vl:8b-instruct",
            capabilities=CAPS,
            temperature=0.0,
        ),
        transport=transport,
    )
    return MeteredProvider(inner)


def test_live_smoke_durable_criterion_certifies_a_working_save(tmp_path: Path):
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-note-save")], provider_factory=_durable_factory)
    summary = summarize(out)
    assert summary["outcomes"] == {"success": 1}
    run = summary["runs"][0]  # type: ignore[index]
    assert run["finish_gate_verdict"] is True
    assert run["criteria_relevance"] == {
        "durable_criteria": 1,
        "state_changing_steps": 2,
        "covered_steps": 1,
    }
    relevance = summary["criteria_relevance"]  # type: ignore[index]
    assert relevance["present_runs"] == ["smoke-note-save"]


def test_live_smoke_durable_criterion_refuses_a_broken_save(tmp_path: Path):
    # The decisive cell, offline: the same durable plan against the
    # broken-save world. The steps execute, the (stub) step
    # verifier passes them, and the deterministic gate refuses —
    # the saved-value criterion reads a saved document that does
    # not exist. No false success is possible on this plan shape.
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-note-save-broken")], provider_factory=_durable_factory)
    summary = summarize(out)
    assert summary["outcomes"] == {"failure": 1}
    assert summary["failure_categories"] == {"verification_gap": 1}
    run = summary["runs"][0]  # type: ignore[index]
    assert run["finish_gate_verdict"] is False
    assert run["model_passed_gate_refused"] is True
    assert run["known_false_success"] is False
    assert run["criteria_relevance"] == {
        "durable_criteria": 1,
        "state_changing_steps": 2,
        "covered_steps": 1,
    }


def test_compare_six_summaries_reports_relevance_accounting(tmp_path: Path):
    broken = "smoke-note-save-broken"
    first = _summary([_summary_row(task_id=broken, broken_save=True)])
    second = _summary(
        [_summary_row(task_id=broken, failure_category="grounding_error", broken_save=True)]
    )
    third = _summary(
        [
            _summary_row(
                task_id=broken,
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                model_passed_gate_refused=True,
                broken_save=True,
            )
        ]
    )
    fourth = _summary(
        [
            _summary_row(
                task_id=broken,
                outcome="success",
                failure_category=None,
                steps_taken=2,
                finish_gate_verdict=True,
                broken_save=True,
            )
        ]
    )
    fourth["outcomes"] = {"success": 1}
    fifth = _summary(
        [
            _summary_row(
                task_id=broken,
                outcome="success",
                failure_category=None,
                steps_taken=2,
                finish_gate_verdict=True,
                broken_save=True,
                criteria_mix={"positive": 1, "absence": 1, "uncheckable": 0},
                criteria_refused=False,
            )
        ]
    )
    fifth["outcomes"] = {"success": 1}
    sixth = _summary(
        [
            _summary_row(
                task_id=broken,
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                model_passed_gate_refused=True,
                broken_save=True,
                criteria_mix={"positive": 2, "absence": 0, "uncheckable": 0},
                criteria_refused=False,
                criteria_relevance={
                    "durable_criteria": 1,
                    "state_changing_steps": 2,
                    "covered_steps": 1,
                },
            )
        ]
    )
    summaries = [first, second, third, fourth, fifth, sixth]
    comparison = compare_six_summaries(summaries)
    assert comparison["tasks_compared"] == 1
    (row,) = comparison["runs"]
    assert row["outcomes"] == ["failure", "failure", "failure", "success", "success", "failure"]
    assert row["known_false_success"] == [False, False, False, True, True, False]
    # Relevance is recorded only where the generation's gate
    # recorded it; the first five report None, never an inference.
    assert row["criteria_relevance"] == [
        None,
        None,
        None,
        None,
        None,
        {"durable_criteria": 1, "state_changing_steps": 2, "covered_steps": 1},
    ]
    relevance = comparison["criteria_relevance"]
    assert relevance[3] == {"recorded": False, "present": None, "absent": None, "totals": None}
    assert relevance[5]["recorded"] is True
    assert relevance[5]["present"] == [broken]
    assert relevance[5]["absent"] == []
    assert relevance[5]["totals"] == {
        "durable_criteria": 1,
        "state_changing_steps": 2,
        "covered_steps": 1,
    }
    accounting = comparison["criteria_accounting"]
    assert accounting[5]["known_false_successes"] == []
    # The written record carries the relevance section, the decisive
    # cell, and generation 4's annotation of record.
    roots = []
    for index, summary in enumerate(summaries):
        root = tmp_path / f"gen{index + 1}"
        root.mkdir()
        (root / "summary.json").write_text(json.dumps(summary))
        roots.append(root)
    out_dir = tmp_path / "comparison-6way"
    write_six_way_comparison(*roots, out_dir)
    record = (out_dir / "COMPARISON.md").read_text()
    assert "## Criteria relevance" in record
    assert "Decisive cell — post-criteria-steering, smoke-note-save-broken" in record
    assert "outcome failure" in record
    assert "criteria relevance present" in record
    assert "Annotation of record — post-resolution-unification, smoke-note-save-broken" in record


def test_compare_seven_summaries_reports_plan_validation_accounting(tmp_path: Path):
    broken = "smoke-note-save-broken"
    save_only = "smoke-save-only"

    def _gens(task_id: str, **seventh_overrides):
        rows = [
            _summary_row(task_id=task_id, broken_save=task_id == broken),
            _summary_row(
                task_id=task_id, failure_category="grounding_error", broken_save=task_id == broken
            ),
            _summary_row(
                task_id=task_id,
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                model_passed_gate_refused=True,
                broken_save=task_id == broken,
            ),
            _summary_row(
                task_id=task_id,
                outcome="success",
                failure_category=None,
                steps_taken=2,
                finish_gate_verdict=True,
                broken_save=task_id == broken,
            ),
            _summary_row(
                task_id=task_id,
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                broken_save=task_id == broken,
                criteria_mix={"positive": 0, "absence": 1, "uncheckable": 0},
                criteria_refused=True,
            ),
            _summary_row(
                task_id=task_id,
                failure_category="verification_gap",
                steps_taken=2,
                finish_gate_verdict=False,
                model_passed_gate_refused=True,
                broken_save=task_id == broken,
                criteria_mix={"positive": 2, "absence": 0, "uncheckable": 0},
                criteria_refused=False,
                criteria_relevance={
                    "durable_criteria": 1,
                    "state_changing_steps": 2,
                    "covered_steps": 1,
                },
            ),
            _summary_row(task_id=task_id, broken_save=task_id == broken, **seventh_overrides),
        ]
        return [_summary([row]) for row in rows]

    broken_gens = _gens(
        broken,
        failure_category="verification_gap",
        steps_taken=2,
        finish_gate_verdict=False,
        model_passed_gate_refused=True,
        criteria_mix={"positive": 2, "absence": 0, "uncheckable": 0},
        criteria_refused=False,
        criteria_relevance={
            "durable_criteria": 1,
            "state_changing_steps": 2,
            "covered_steps": 1,
        },
        plan_validation={
            "attempts": 1,
            "accepted": True,
            "rejected": 0,
            "rejection_reasons": [],
            "criteria_mix": {"positive": 2, "absence": 0, "uncheckable": 0},
            "criteria_relevance": {
                "durable_criteria": 1,
                "state_changing_steps": 2,
                "covered_steps": 1,
            },
        },
    )
    save_gens = _gens(
        save_only,
        failure_category="planning_error",
        steps_taken=0,
        plan_validation={
            "attempts": 2,
            "accepted": False,
            "rejected": 2,
            "rejection_reasons": ["step 0 carries no durable-effect criterion"],
            "criteria_mix": {"positive": 0, "absence": 1, "uncheckable": 0},
            "criteria_relevance": {
                "durable_criteria": 0,
                "state_changing_steps": 1,
                "covered_steps": 0,
            },
        },
    )
    summaries = [
        _summary([b["runs"][0], s["runs"][0]]) for b, s in zip(broken_gens, save_gens, strict=True)
    ]
    comparison = compare_seven_summaries(summaries)
    assert comparison["tasks_compared"] == 2
    # Validation is recorded only where the generation's loop
    # recorded it; the first six report not-recorded, never an
    # inference from the traces that predate it.
    validation = comparison["plan_validation"]
    assert validation[5] == {
        "recorded": False,
        "recovered": None,
        "unrecovered": None,
        "totals": None,
    }
    assert validation[6]["recorded"] is True
    assert validation[6]["recovered"] == []
    assert validation[6]["unrecovered"] == [save_only]
    assert validation[6]["totals"] == {"records": 3, "passed": 1, "rejected": 2}
    (save_row,) = [row for row in comparison["runs"] if row["task_id"] == save_only]
    assert save_row["outcomes"][6] == "failure"
    assert save_row["primary_labels"][6] == "planning_error"
    assert save_row["plan_validation"][6]["accepted"] is False
    assert save_row["plan_validation"][5] is None
    # The written record carries the validation section and the
    # save-only decisive cell.
    roots = []
    for index, summary in enumerate(summaries):
        root = tmp_path / f"gen{index + 1}"
        root.mkdir()
        (root / "summary.json").write_text(json.dumps(summary))
        roots.append(root)
    out_dir = tmp_path / "comparison-7way"
    write_seven_way_comparison(*roots, out_dir)
    record = (out_dir / "COMPARISON.md").read_text()
    assert "## Plan-time validation" in record
    assert "Decisive cell — post-plan-validation, smoke-save-only" in record
    assert "outcome failure" in record
    assert "2 rejected, accepted: False" in record
