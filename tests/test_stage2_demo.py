"""Stage 2 demo test: the scripted run replays and proves its guards."""

from pathlib import Path

from deskpilot.replay import format_trace
from deskpilot.trace import load_trace
from evals.stage2_demo import NOTE_TEXT, main, run_demo


def test_demo_trace_replays_and_proves_the_guards(tmp_path: Path):
    trace_path, backend = run_demo(tmp_path)
    trace = load_trace(trace_path)
    assert trace.sealed
    assert trace.header.task_id == "stage2-demo"
    summaries = [step.diff_summary for step in trace.steps]
    assert any("set the value" in summary for summary in summaries)
    assert any("performed AXPress" in summary for summary in summaries)
    assert any("stale state" in summary for summary in summaries)
    assert any("blocked by safety gate" in summary for summary in summaries)
    # Exactly one real press ever reached the machine: the Save.
    assert len(backend.performed) == 1
    assert backend.value_sets[0][1] == NOTE_TEXT
    rendered = format_trace(trace, source=str(trace_path))
    assert "Integrity: OK" in rendered


def test_demo_main_runs_and_prints_a_replay(tmp_path: Path):
    assert main(["--out", str(tmp_path)]) == 0
    assert (tmp_path / "trace.jsonl").is_file()
