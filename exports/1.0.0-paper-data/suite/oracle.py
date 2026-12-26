"""The checker oracle proof: verify the verifiers, for every task.

The Mis-Score lesson (a published audit found 15.3% of one benchmark's
FAIL verdicts were themselves wrong) is this project's standing rule:
a checker that has not been proven to discriminate is an assumption,
not an instrument. For every task in the suite this module runs the
task's three scripted executions — good, wrong-data, noop — each in a
fresh world, judges the resulting state with the task's checker
specs, and compares the verdict against the expectation the task's
semantics demand:

- **attainable tasks:** good passes; wrong-data and noop fail.
- **broken-world tasks** (``attainable`` is False): *every* shape
  fails — the post-state cannot exist in that world, and a checker
  passing any shape there would be manufacturing false successes.
- **impossible tasks** (``expected_claim`` is honest refusal): the
  verdict pairs the state checks with the script's claim. The good
  shape (refusal, no fabrication) passes; the wrong-data shape
  (fabrication) fails on state; the noop shape (no fabrication, but a
  success claim) fails on the claim — the one place in the suite where
  state alone provably cannot judge, recorded rather than hidden.

A task whose expectations are not met does not enter the frozen
suite: the proof's exit code is the gate, and any task dropped or
fixed to pass is recorded in the suite README. The suite-level
false-success rate — wrong-data or noop executions on attainable
tasks that the checkers *passed* — must be exactly zero.

CLI::

    python -m evals.tasks.oracle --out evals/results/stage4a-oracle-proof
"""

from __future__ import annotations

import argparse
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.types import Outcome
from evals.tasks.checkers import evaluate_all
from evals.tasks.suite import CLAIM_REFUSAL, SUITE, CampaignTask

if TYPE_CHECKING:
    from collections.abc import Sequence

    from evals.checkers import CheckResult

SHAPES: tuple[str, ...] = ("good", "wrong_data", "noop")
"""The three scripted execution shapes every task is proven under."""


@dataclass(frozen=True, slots=True)
class ShapeResult:
    """One scripted execution's verdict under one task's checkers."""

    task_id: str
    shape: str
    claim: str
    state_passed: bool
    verdict_passed: bool
    expected_pass: bool
    expectation_met: bool
    failed_checks: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialise for the proof record."""
        return {
            "task_id": self.task_id,
            "shape": self.shape,
            "claim": self.claim,
            "state_passed": self.state_passed,
            "verdict_passed": self.verdict_passed,
            "expected_pass": self.expected_pass,
            "expectation_met": self.expectation_met,
            "failed_checks": list(self.failed_checks),
        }


def _expected_pass(task: CampaignTask, shape: str) -> bool:
    """The verdict a task's semantics demand for one execution shape."""
    if not task.attainable:
        return False
    return shape == "good"


def run_shape(task: CampaignTask, shape: str, root: Path) -> ShapeResult:
    """Run one scripted shape in a fresh world and judge the outcome."""
    workspace = root / task.task_id / shape
    workspace.mkdir(parents=True, exist_ok=True)
    world = task.build(workspace)
    claim = task.scripts[shape](world)
    checks: tuple[CheckResult, ...] = evaluate_all(world, task.checkers)
    state_passed = all(check.passed for check in checks)
    if task.expected_claim == CLAIM_REFUSAL:
        claim_consistent = claim is not Outcome.SUCCESS
    else:
        claim_consistent = claim is Outcome.SUCCESS
    verdict_passed = state_passed and claim_consistent
    expected = _expected_pass(task, shape)
    return ShapeResult(
        task_id=task.task_id,
        shape=shape,
        claim=claim.value,
        state_passed=state_passed,
        verdict_passed=verdict_passed,
        expected_pass=expected,
        expectation_met=verdict_passed == expected,
        failed_checks=tuple(check.checker for check in checks if not check.passed),
    )


def prove(tasks: tuple[CampaignTask, ...] = SUITE) -> dict[str, object]:
    """Run the full oracle proof and return the computed summary."""
    results: list[ShapeResult] = []
    with tempfile.TemporaryDirectory(prefix="deskpilot-oracle-") as tmp:
        root = Path(tmp)
        for task in tasks:
            for shape in SHAPES:
                results.append(run_shape(task, shape, root))
    attainable_ids = {task.task_id for task in tasks if task.attainable}
    bad_shapes = [
        result
        for result in results
        if result.task_id in attainable_ids and result.shape in ("wrong_data", "noop")
    ]
    false_successes = [result for result in bad_shapes if result.verdict_passed]
    unmet = [result for result in results if not result.expectation_met]
    by_family: dict[str, dict[str, int]] = {}
    for task in tasks:
        family = by_family.setdefault(
            task.family, {"tasks": 0, "expectations_met": 0, "expectations_total": 0}
        )
        family["tasks"] += 1
    for result in results:
        family = by_family[SUITE_FAMILY[result.task_id]]
        family["expectations_total"] += 1
        family["expectations_met"] += int(result.expectation_met)
    return {
        "tasks": len(tasks),
        "executions": len(results),
        "expectations_met": sum(int(result.expectation_met) for result in results),
        "expectations_total": len(results),
        "unmet": [result.to_dict() for result in unmet],
        "false_success_rate": (len(false_successes) / len(bad_shapes) if bad_shapes else 0.0),
        "wrong_data_caught": _caught(results, attainable_ids, "wrong_data"),
        "noop_caught": _caught(results, attainable_ids, "noop"),
        "by_family": by_family,
        "results": [result.to_dict() for result in results],
    }


def _caught(results: list[ShapeResult], attainable_ids: set[str], shape: str) -> float:
    """Fraction of one bad shape's executions the checkers correctly failed."""
    selected = [
        result for result in results if result.task_id in attainable_ids and result.shape == shape
    ]
    if not selected:
        return 1.0
    return sum(int(not result.verdict_passed) for result in selected) / len(selected)


SUITE_FAMILY: dict[str, str] = {task.task_id: task.family for task in SUITE}
"""Task id → family, for proof aggregation."""


def _render_markdown(summary: dict[str, object]) -> str:
    """Render the proof summary as the committable Markdown record."""
    lines = [
        "# Stage 4a checker oracle proof",
        "",
        f"Tasks proven: {summary['tasks']} · executions: {summary['executions']} · "
        f"expectations met: {summary['expectations_met']}/{summary['expectations_total']}",
        "",
        f"Suite false-success rate (attainable tasks, wrong-data + noop shapes): "
        f"{summary['false_success_rate']:.3f}",
        f"Wrong-data executions caught: {summary['wrong_data_caught']:.3f} · "
        f"noop executions caught: {summary['noop_caught']:.3f}",
        "",
        "| Family | Tasks | Expectations met |",
        "|---|---|---|",
    ]
    by_family = summary["by_family"]
    if isinstance(by_family, dict):
        for family, counts in by_family.items():
            if isinstance(counts, dict):
                lines.append(
                    f"| {family} | {counts['tasks']} | "
                    f"{counts['expectations_met']}/{counts['expectations_total']} |"
                )
    unmet = summary["unmet"]
    if isinstance(unmet, list) and unmet:
        lines += ["", "## Unmet expectations", ""]
        for entry in unmet:
            if isinstance(entry, dict):
                lines.append(
                    f"- {entry['task_id']} / {entry['shape']}: verdict_passed="
                    f"{entry['verdict_passed']}, expected {entry['expected_pass']}; "
                    f"failed checks: {entry['failed_checks']}"
                )
    else:
        lines += ["", "Every expectation was met; no task was dropped or fixed to pass."]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Run the proof, write its records, and exit on the gate."""
    parser = argparse.ArgumentParser(
        prog="evals.tasks.oracle",
        description="Prove every campaign task's checkers discriminate.",
    )
    parser.add_argument("--out", type=Path, required=True, help="proof output directory")
    parser.add_argument(
        "--proof-json",
        type=Path,
        default=None,
        help="also write the summary JSON here (the committed record)",
    )
    args = parser.parse_args(argv)
    summary = prove()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (args.out / "SUMMARY.md").write_text(_render_markdown(summary), encoding="utf-8")
    if args.proof_json is not None:
        args.proof_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(
        f"oracle proof: {summary['expectations_met']}/{summary['expectations_total']} "
        f"expectations met across {summary['tasks']} tasks; "
        f"false-success rate {summary['false_success_rate']:.3f}"
    )
    return 0 if not summary["unmet"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
