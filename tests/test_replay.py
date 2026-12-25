"""Replay CLI tests: verified traces print, tampered traces refuse."""

import json

from deskpilot import replay
from deskpilot.trace import RunFooter, RunHeader, StepRecord, TraceRecorder
from deskpilot.types import CostAccounting, Outcome

HEADER = RunHeader(
    task_id="t-9",
    instruction="write the summary",
    provider_id="fixture",
    model_id="scripted",
    host="fixture-host",
    started_at="2026-01-01T00:00:00Z",
)


def _trace(path):
    recorder = TraceRecorder(path)
    recorder.start(HEADER)
    recorder.append_step(
        StepRecord(step_index=0, plan_instruction="write summary.txt", diff_changed=True)
    )
    recorder.seal(
        RunFooter(
            outcome=Outcome.SUCCESS,
            steps_taken=1,
            cost=CostAccounting(),
            finished_at="2026-01-01T00:00:01Z",
        )
    )
    return path


def test_replay_prints_verified_trace(tmp_path, capsys):
    path = _trace(tmp_path / "trace.jsonl")
    assert replay.main([str(path)]) == 0
    printed = capsys.readouterr().out
    assert "Integrity: OK" in printed
    assert "write summary.txt" in printed
    assert "Outcome (claimed): success" in printed


def test_replay_refuses_tampered_trace(tmp_path, capsys):
    path = _trace(tmp_path / "trace.jsonl")
    lines = path.read_text(encoding="utf-8").splitlines()
    envelope = json.loads(lines[1])
    envelope["payload"]["diff_changed"] = False
    lines[1] = json.dumps(envelope)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert replay.main([str(path)]) == 1
    assert "FAILED" in capsys.readouterr().err


def test_replay_reports_missing_file(tmp_path, capsys):
    assert replay.main([str(tmp_path / "absent.jsonl")]) == 1
    assert "Cannot read trace" in capsys.readouterr().err
