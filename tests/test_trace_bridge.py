"""U1 acceptance (data side): the read-only bridge and History.

The bridge must never write to a trace; History must render the
real recorded runs through the shared view model — the
generation-6 broken-Save refusal exactly as U0 specifies, the
generation-4 false success annotated from its recorded checker
data — and a corrupted trace must surface as an integrity
failure, never as results (docs/ui/BUILD_PLAN.md, phase U1).
"""

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from deskpilot.trace import (
    RunFooter,
    RunHeader,
    StepRecord,
    TraceIntegrityError,
    TraceRecorder,
)
from deskpilot.trace_bridge import (
    HistoryIndex,
    TraceFollower,
    export_run,
    recorded_checker_verdict,
)
from deskpilot.types import CostAccounting, Outcome
from deskpilot.ui_state import TruthClass

RESULTS = Path(__file__).resolve().parents[1] / "evals" / "results"
GEN4 = RESULTS / "stage3-live-smoke-resolution"
GEN6 = RESULTS / "stage3-live-smoke-steering"


def _header() -> RunHeader:
    return RunHeader(
        task_id="bridge-task",
        instruction="follow me",
        provider_id="fake",
        model_id="fake-1",
        host="test-host",
        started_at="2026-12-25T00:00:00+00:00",
    )


def test_follower_yields_records_as_they_are_appended(tmp_path: Path) -> None:
    path = tmp_path / "live.jsonl"
    recorder = TraceRecorder(path)
    follower = TraceFollower(path)
    assert follower.poll() == ()
    recorder.start(_header())
    (header,) = follower.poll()
    assert isinstance(header, RunHeader)
    assert follower.poll() == ()
    recorder.append_step(StepRecord(step_index=0, plan_instruction="act", verdict_passed=True))
    (step,) = follower.poll()
    assert isinstance(step, StepRecord)
    recorder.seal(
        RunFooter(
            outcome=Outcome.SUCCESS,
            steps_taken=1,
            cost=CostAccounting(),
            finished_at="2026-12-25T00:01:00+00:00",
        )
    )
    (footer,) = follower.poll()
    assert isinstance(footer, RunFooter)
    assert follower.poll() == ()


def test_follower_never_writes_to_the_trace(tmp_path: Path) -> None:
    path = tmp_path / "sealed.jsonl"
    recorder = TraceRecorder(path)
    recorder.start(_header())
    recorder.seal(RunFooter(outcome=Outcome.FAILURE, steps_taken=0, cost=CostAccounting()))
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    follower = TraceFollower(path)
    assert len(follower.poll()) == 2
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_follower_rejects_a_tampered_append(tmp_path: Path) -> None:
    path = tmp_path / "tampered.jsonl"
    recorder = TraceRecorder(path)
    recorder.start(_header())
    recorder.append_step(StepRecord(step_index=0, plan_instruction="act", verdict_passed=True))
    recorder.close()
    follower = TraceFollower(path)
    assert len(follower.poll()) == 2
    lines = path.read_text(encoding="utf-8").splitlines()
    envelope = json.loads(lines[1])
    envelope["payload"]["plan_instruction"] = "forged"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(envelope) + "\n")
    with pytest.raises(TraceIntegrityError):
        follower.poll()


def test_history_renders_the_gen6_refusal_as_u0_specifies() -> None:
    index = HistoryIndex.scan([GEN6])
    assert len(index.entries) == 8
    broken = next(entry for entry in index.entries if entry.label == "smoke-note-save-broken")
    assert broken.state is not None
    assert broken.state.truth_class is TruthClass.REFUSED_FAILED
    assert broken.state.badge == "Refused"
    assert broken.state.gate is not None
    assert "no saved document is recorded" in broken.state.gate.reason
    assert broken.duration_s is not None and broken.duration_s > 0


def test_history_annotates_the_gen4_false_success_from_recorded_data() -> None:
    index = HistoryIndex.scan([GEN4])
    broken = next(entry for entry in index.entries if entry.label == "smoke-note-save-broken")
    assert broken.state is not None
    assert broken.state.false_success is True
    assert broken.state.badge == "Claimed success — not verified (false success)"
    working = next(entry for entry in index.entries if entry.label == "smoke-note-save")
    assert working.state is not None
    assert working.state.false_success is False
    assert working.state.truth_class is TruthClass.CERTIFIED


def test_history_quarantines_a_corrupted_trace(tmp_path: Path) -> None:
    run_dir = tmp_path / "smoke-note-save-broken"
    shutil.copytree(GEN6 / "smoke-note-save-broken", run_dir)
    trace_path = run_dir / "trace.jsonl"
    lines = trace_path.read_text(encoding="utf-8").splitlines()
    envelope = json.loads(lines[1])
    envelope["payload"]["plan_instruction"] = "edited after the fact"
    lines[1] = json.dumps(envelope)
    trace_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    index = HistoryIndex.scan([tmp_path])
    (entry,) = index.entries
    assert entry.integrity_failed
    assert entry.state is None
    assert entry.integrity_seq == 1
    assert entry.integrity_error is not None
    assert "hash" in entry.integrity_error


def test_recorded_checker_verdict_only_refutes() -> None:
    assert recorded_checker_verdict(GEN4 / "smoke-note-save-broken", Outcome.SUCCESS)
    verdict = recorded_checker_verdict(GEN4 / "smoke-note-save-broken", Outcome.SUCCESS)
    assert verdict is not None and verdict.passed is False
    # A working world supplies no verdict: no confirmation invented.
    assert recorded_checker_verdict(GEN4 / "smoke-note-save", Outcome.SUCCESS) is None
    # A failed claim is not a false success; no verdict either.
    assert recorded_checker_verdict(GEN6 / "smoke-note-save-broken", Outcome.FAILURE) is None
    # No meter, no verdict.
    assert recorded_checker_verdict(GEN4, Outcome.SUCCESS) is None


def test_export_run_copies_the_audit_bundle(tmp_path: Path) -> None:
    source = GEN6 / "smoke-note-save-broken"
    before = hashlib.sha256((source / "trace.jsonl").read_bytes()).hexdigest()
    bundle = export_run(source, tmp_path)
    assert bundle == tmp_path / "smoke-note-save-broken"
    names = sorted(path.name for path in bundle.iterdir())
    assert names == ["ledger.json", "meter.json", "summary.json", "trace.jsonl"]
    assert hashlib.sha256((source / "trace.jsonl").read_bytes()).hexdigest() == before


def test_history_scans_the_full_results_tree() -> None:
    index = HistoryIndex.scan([RESULTS])
    on_disk = len(list(RESULTS.rglob("trace.jsonl")))
    assert len(index.entries) == on_disk
    assert on_disk >= 50
    assert all((entry.state is None) == entry.integrity_failed for entry in index.entries)
