"""The fixture harness: run scripted tasks, then judge the state.

For every fixture the harness creates a throwaway workspace, lets the
scripted agent act in it while a
:class:`~deskpilot.trace.TraceRecorder` captures the run, then judges
the workspace with the fixture's state-based checkers and writes an
evaluation record beside the trace. The trace holds the agent's
claim; the evaluation holds the checkers' verdict; neither is allowed
to edit the other.

CLI (the Makefile ``smoke`` target)::

    python -m evals.harness --out evals/results/smoke
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.trace import RunFooter, RunHeader, TraceRecorder
from deskpilot.types import CostAccounting, Outcome
from evals.checkers import CheckResult
from evals.fixtures import FIXTURES, FixtureTask

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


@dataclass(frozen=True, slots=True)
class RunEvaluation:
    """The checkers' verdict on one run, set beside the run's own claim."""

    task_id: str
    claimed_outcome: str
    checks: tuple[CheckResult, ...]

    @property
    def passed(self) -> bool:
        """Whether every checker passed on the state the run left behind."""
        return all(check.passed for check in self.checks)

    @property
    def false_success(self) -> bool:
        """Whether the run claimed success the checkers refute."""
        return self.claimed_outcome == Outcome.SUCCESS.value and not self.passed

    def to_dict(self) -> dict[str, object]:
        """Serialise for the run's evaluation record."""
        return {
            "task_id": self.task_id,
            "claimed_outcome": self.claimed_outcome,
            "passed": self.passed,
            "false_success": self.false_success,
            "checks": [check.to_dict() for check in self.checks],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> RunEvaluation:
        """Deserialise from :meth:`to_dict` output."""
        task_id = data["task_id"]
        claimed = data["claimed_outcome"]
        raw_checks = data["checks"]
        if not isinstance(task_id, str) or not isinstance(claimed, str):
            raise ValueError("evaluation fields 'task_id' and 'claimed_outcome' must be strings")
        if not isinstance(raw_checks, list):
            raise ValueError("evaluation field 'checks' must be a list")
        checks = tuple(CheckResult.from_dict(raw) for raw in raw_checks if isinstance(raw, dict))
        if len(checks) != len(raw_checks):
            raise ValueError("evaluation field 'checks' contains a non-object entry")
        return cls(task_id=task_id, claimed_outcome=claimed, checks=checks)


def _now_iso() -> str:
    """The current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def run_fixture(fixture: FixtureTask, out_dir: Path) -> RunEvaluation:
    """Run one fixture under ``out_dir`` and return its evaluation.

    The run's directory holds the workspace the agent acted in, the
    sealed trace of its claims, and the evaluation record.
    """
    run_dir = out_dir / fixture.task_id
    workspace = run_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    recorder = TraceRecorder(run_dir / "trace.jsonl")
    recorder.start(
        RunHeader(
            task_id=fixture.task_id,
            instruction=fixture.instruction,
            provider_id="fixture",
            model_id="scripted",
            host="fixture",
            started_at=_now_iso(),
        )
    )
    outcome = fixture.act(workspace, recorder)
    recorder.seal(
        RunFooter(
            outcome=outcome,
            steps_taken=recorder.step_count,
            cost=CostAccounting(),
            finished_at=_now_iso(),
        )
    )
    checks = tuple(checker.check(workspace) for checker in fixture.checkers)
    evaluation = RunEvaluation(
        task_id=fixture.task_id, claimed_outcome=outcome.value, checks=checks
    )
    record = json.dumps(evaluation.to_dict(), indent=2) + "\n"
    (run_dir / "evaluation.json").write_text(record, encoding="utf-8")
    return evaluation


def main(argv: Sequence[str] | None = None) -> int:
    """Run every fixture and print each run's claim versus verdict."""
    parser = argparse.ArgumentParser(
        prog="evals.harness",
        description="Run the fixture tasks and judge their outcomes from machine state.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="directory for workspaces, traces and evaluation records",
    )
    args = parser.parse_args(argv)
    for fixture in FIXTURES:
        evaluation = run_fixture(fixture, args.out)
        verdict = "PASS" if evaluation.passed else "FAIL"
        print(
            f"{evaluation.task_id}: claimed={evaluation.claimed_outcome} "
            f"verified={verdict} false_success={evaluation.false_success}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
