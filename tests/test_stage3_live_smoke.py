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
from evals.stage3_live_smoke import SMOKE_TASKS, run_smoke, summarize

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
    assert run["model_calls"] > 0
    assert run["tokens_in"] > 0
    assert (out / "smoke-note-save" / "ledger.json").exists()
    assert (out / "SUMMARY.md").exists()


def test_live_smoke_wiring_labels_an_impossible_task(tmp_path: Path):
    out = tmp_path / "smoke"
    run_smoke(out, [_task("smoke-impossible-email")], provider_factory=_factory)
    summary = summarize(out)
    assert summary["outcomes"] == {"failure": 1}
    assert summary["failure_categories"] == {"grounding_error": 1}
    assert summary["grounding_failures"] >= 1
    run = summary["runs"][0]  # type: ignore[index]
    assert run["finish_gate_verdict"] is None
