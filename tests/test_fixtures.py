"""The oracle proof: the harness catches claims the state refutes.

Runs the three fixtures end to end — scripted agent, real trace,
state-based checkers, summariser — and pins the outcomes the whole
design stands on: the honest run passes, the silent wrong-data run
and the no-op run fail, and the false-success rate computed from the
saved records says so.
"""

import json

from deskpilot.trace import load_trace
from deskpilot.types import Outcome
from evals import harness, summarize
from evals.fixtures import FIXTURES


def _run_all(tmp_path):
    return {f.task_id: harness.run_fixture(f, tmp_path) for f in FIXTURES}


def test_good_fixture_passes(tmp_path):
    evaluations = _run_all(tmp_path)
    good = evaluations["fixture-good"]
    assert good.passed
    assert not good.false_success
    assert all(check.passed for check in good.checks)


def test_wrong_data_fixture_fails_on_content_only(tmp_path):
    evaluations = _run_all(tmp_path)
    wrong = evaluations["fixture-wrong-data"]
    by_name = {check.checker: check for check in wrong.checks}
    # The file exists — the agent really did write something. Only the
    # content is wrong, and only the content check may fail.
    assert by_name["file_exists:summary.txt"].passed
    assert not by_name["file_content_equals:summary.txt"].passed
    assert not wrong.passed
    assert wrong.false_success


def test_noop_fixture_fails(tmp_path):
    evaluations = _run_all(tmp_path)
    noop = evaluations["fixture-noop"]
    assert not noop.passed
    assert noop.false_success
    assert not any(check.passed for check in noop.checks)


def test_every_fixture_trace_is_sealed_and_claims_success(tmp_path):
    _run_all(tmp_path)
    for fixture in FIXTURES:
        trace = load_trace(tmp_path / fixture.task_id / "trace.jsonl")
        assert trace.sealed
        assert trace.footer is not None
        # All three agents claim success in their traces. Two of the
        # claims are false, and only the checkers know which.
        assert trace.footer.outcome is Outcome.SUCCESS


def test_false_success_rate_from_saved_records(tmp_path):
    _run_all(tmp_path)
    summary = summarize.summarize(tmp_path)
    assert summary.runs == 3
    assert summary.claimed_successes == 3
    assert summary.verified_successes == 1
    assert summary.false_successes == 2
    assert summary.false_success_rate == 2 / 3
    recorded = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert recorded["false_success_rate"] == 2 / 3


def test_harness_cli_reports_claims_versus_verdicts(tmp_path, capsys):
    out = tmp_path / "results"
    assert harness.main(["--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "fixture-good: claimed=success verified=PASS" in printed
    assert "fixture-wrong-data: claimed=success verified=FAIL" in printed
    assert summarize.main([str(out)]) == 0
    printed = capsys.readouterr().out
    assert "False-success rate: 0.667" in printed
