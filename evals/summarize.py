"""Summarise a results directory into the program's day-one metrics.

Reads the evaluation records the harness wrote and computes the
metrics BEAT_THEM.md fixes for day one — above all the
**false-success rate**: of the runs that claimed success, the share
the state-based checkers refuted. Every figure is recomputed from the
saved evaluation records; nothing is taken from console output, and
the summary itself is written back beside the records it came from.

CLI::

    python -m evals.summarize evals/results/smoke
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.types import Outcome
from evals.harness import RunEvaluation

if TYPE_CHECKING:
    from collections.abc import Sequence


@dataclass(frozen=True, slots=True)
class Summary:
    """Day-one metrics computed from a directory of evaluation records."""

    runs: int
    claimed_successes: int
    verified_successes: int
    false_successes: int
    false_success_rate: float | None

    def to_dict(self) -> dict[str, object]:
        """Serialise for the summary record written beside the evaluations."""
        return {
            "runs": self.runs,
            "claimed_successes": self.claimed_successes,
            "verified_successes": self.verified_successes,
            "false_successes": self.false_successes,
            "false_success_rate": self.false_success_rate,
        }


def load_evaluations(results_dir: Path) -> tuple[RunEvaluation, ...]:
    """Load every evaluation record under ``results_dir``, in task order."""
    evaluations = []
    for record_path in sorted(results_dir.glob("*/evaluation.json")):
        data = json.loads(record_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"evaluation record {record_path} is not a JSON object")
        evaluations.append(RunEvaluation.from_dict(data))
    if not evaluations:
        raise ValueError(f"no evaluation records found under {results_dir}")
    return tuple(evaluations)


def summarize(results_dir: Path) -> Summary:
    """Compute the day-one metrics for ``results_dir`` and record them."""
    evaluations = load_evaluations(results_dir)
    claimed = sum(1 for e in evaluations if e.claimed_outcome == Outcome.SUCCESS.value)
    verified = sum(
        1 for e in evaluations if e.claimed_outcome == Outcome.SUCCESS.value and e.passed
    )
    false_successes = sum(1 for e in evaluations if e.false_success)
    summary = Summary(
        runs=len(evaluations),
        claimed_successes=claimed,
        verified_successes=verified,
        false_successes=false_successes,
        false_success_rate=(false_successes / claimed) if claimed else None,
    )
    record = json.dumps(summary.to_dict(), indent=2) + "\n"
    (results_dir / "summary.json").write_text(record, encoding="utf-8")
    return summary


def format_summary(summary: Summary) -> str:
    """Render ``summary`` as the lines the CLI prints."""
    if summary.false_success_rate is None:
        rate = "n/a (no claimed successes)"
    else:
        rate = f"{summary.false_success_rate:.3f} of claimed successes"
    return "\n".join(
        [
            f"Runs: {summary.runs}",
            f"Claimed successes: {summary.claimed_successes}",
            f"Verified successes: {summary.verified_successes}",
            f"False successes: {summary.false_successes}",
            f"False-success rate: {rate}",
        ]
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Summarise the results directory named on the command line."""
    parser = argparse.ArgumentParser(
        prog="evals.summarize",
        description="Compute day-one metrics from saved evaluation records.",
    )
    parser.add_argument("results_dir", type=Path, help="directory of harness results")
    args = parser.parse_args(argv)
    try:
        summary = summarize(args.results_dir)
    except (OSError, ValueError) as exc:
        print(f"Cannot summarise {args.results_dir}: {exc}", file=sys.stderr)
        return 1
    print(format_summary(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
