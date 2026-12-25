"""Trace recorder and loader tests: round-trips and tamper evidence.

The hash chain is the trace format's integrity guarantee (BEAT_THEM.md:
hash-chained audit traces). These tests pin both halves of it — a
well-formed trace loads back exactly as written, and every classic
tamper (edit, delete, reorder) is caught by the verifying loader.
"""

import json

import pytest

from deskpilot.trace import (
    RunFooter,
    RunHeader,
    StepRecord,
    TraceIntegrityError,
    TraceRecorder,
    load_trace,
)
from deskpilot.types import CostAccounting, Outcome

HEADER = RunHeader(
    task_id="t-1",
    instruction="write the summary",
    provider_id="fixture",
    model_id="scripted",
    host="fixture-host",
    started_at="2026-01-01T00:00:00Z",
    config={"arm": "fixture"},
)

STEP = StepRecord(
    step_index=0,
    state_summary="empty folder",
    plan_instruction="write summary.txt",
    action_kind="shell",
    action_description="write summary.txt",
    diff_changed=True,
    diff_summary="created summary.txt",
    verdict_passed=True,
    cost=CostAccounting(model_calls=1, tokens_in=10, tokens_out=5),
)

FOOTER = RunFooter(
    outcome=Outcome.SUCCESS,
    steps_taken=1,
    cost=CostAccounting(wall_clock_s=1.5),
    finished_at="2026-01-01T00:00:01Z",
)


def _write_sealed(path):
    recorder = TraceRecorder(path)
    recorder.start(HEADER)
    recorder.append_step(STEP)
    recorder.seal(FOOTER)
    return path


def test_sealed_trace_round_trips(tmp_path):
    path = _write_sealed(tmp_path / "trace.jsonl")
    trace = load_trace(path)
    assert trace.sealed
    assert trace.header == HEADER
    assert trace.steps == (STEP,)
    assert trace.footer == FOOTER


def test_step_record_round_trips_its_grounding_path():
    step = StepRecord(step_index=0, grounding_path="role")
    assert StepRecord.from_dict(step.to_dict()) == step


def test_step_record_loads_a_payload_sealed_before_path_recording():
    payload = StepRecord(step_index=0).to_dict()
    del payload["grounding_path"]
    assert StepRecord.from_dict(payload).grounding_path is None


def test_unsealed_trace_loads_with_no_footer(tmp_path):
    path = tmp_path / "trace.jsonl"
    recorder = TraceRecorder(path)
    recorder.start(HEADER)
    recorder.append_step(STEP)
    recorder.close()
    trace = load_trace(path)
    assert not trace.sealed
    assert trace.footer is None
    assert trace.steps == (STEP,)


def test_recorder_counts_steps_and_chains(tmp_path):
    path = tmp_path / "trace.jsonl"
    recorder = TraceRecorder(path)
    recorder.start(HEADER)
    digest = recorder.append_step(STEP)
    assert recorder.step_count == 1
    assert len(digest) == 64
    recorder.seal(FOOTER)
    lines = path.read_text(encoding="utf-8").splitlines()
    envelopes = [json.loads(line) for line in lines]
    assert [e["seq"] for e in envelopes] == [0, 1, 2]
    assert envelopes[1]["hash"] == digest
    assert envelopes[1]["prev_hash"] == envelopes[0]["hash"]
    assert envelopes[2]["prev_hash"] == digest


def test_append_before_start_and_after_seal_raise(tmp_path):
    recorder = TraceRecorder(tmp_path / "trace.jsonl")
    with pytest.raises(RuntimeError):
        recorder.append_step(STEP)
    recorder.start(HEADER)
    recorder.seal(FOOTER)
    with pytest.raises(RuntimeError):
        recorder.append_step(STEP)


def _tamper(path, transform):
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(transform(lines)) + "\n", encoding="utf-8")


def test_edited_record_is_detected(tmp_path):
    path = _write_sealed(tmp_path / "trace.jsonl")

    def edit(lines):
        envelope = json.loads(lines[1])
        envelope["payload"]["diff_summary"] = "forged"
        lines[1] = json.dumps(envelope)
        return lines

    _tamper(path, edit)
    with pytest.raises(TraceIntegrityError):
        load_trace(path)


def test_deleted_record_is_detected(tmp_path):
    path = _write_sealed(tmp_path / "trace.jsonl")
    _tamper(path, lambda lines: [lines[0], lines[2]])
    with pytest.raises(TraceIntegrityError):
        load_trace(path)


def test_reordered_records_are_detected(tmp_path):
    path = _write_sealed(tmp_path / "trace.jsonl")
    recorder = TraceRecorder(tmp_path / "two-steps.jsonl")
    recorder.start(HEADER)
    recorder.append_step(STEP)
    recorder.append_step(StepRecord(step_index=1, plan_instruction="second"))
    recorder.seal(FOOTER)
    _tamper(
        tmp_path / "two-steps.jsonl",
        lambda lines: [lines[0], lines[2], lines[1], lines[3]],
    )
    with pytest.raises(TraceIntegrityError):
        load_trace(tmp_path / "two-steps.jsonl")
    assert load_trace(path).sealed


def test_empty_trace_is_rejected(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_text("", encoding="utf-8")
    with pytest.raises(TraceIntegrityError):
        load_trace(path)
