"""Fixture tasks: scripted runs that prove the checkers cannot be fooled.

Each fixture pairs a scripted agent — a deterministic stand-in that
performs real file operations in a throwaway workspace while a
:class:`~deskpilot.trace.TraceRecorder` captures the run — with the
state-based checkers that judge the workspace afterwards. The three
fixtures are the harness's oracle proof:

- ``fixture-good`` does the work and claims success: must pass.
- ``fixture-wrong-data`` writes the wrong content and claims success:
  must fail. This is the silent wrong-data save, the failure mode the
  field literature measures in production agents.
- ``fixture-noop`` does nothing and claims success: must fail.

All three traces look alike — same step shape, same success claim in
the footer. Only the machine state differs, which is exactly why the
checkers read the state and never the trace.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from deskpilot.trace import StepRecord, TraceRecorder
from deskpilot.types import Outcome
from evals.checkers import Checker, FileContentEqualsChecker, FileExistsChecker

if TYPE_CHECKING:
    from pathlib import Path

SUMMARY_FILE = "summary.txt"
"""The file every fixture task is asked to produce."""

INSTRUCTION = "Write summary.txt containing the Q3 invoice total."
"""The instruction every fixture agent receives."""

EXPECTED_SUMMARY = "Invoice total for Q3: 1240.00\n"
"""The content the checkers require in ``summary.txt``."""

WRONG_SUMMARY = "Invoice total for Q3: 1420.00\n"
"""The wrong-data fixture's output: transposed digits, confidently saved."""

AgentFn = Callable[["Path", TraceRecorder], Outcome]
"""A scripted agent: acts in a workspace, records its steps, claims an outcome."""


@dataclass(frozen=True, slots=True)
class FixtureTask:
    """One fixture: an instruction, a scripted agent, and its checkers."""

    task_id: str
    instruction: str
    checkers: tuple[Checker, ...]
    act: AgentFn


def _write_step(recorder: TraceRecorder, *, diff_summary: str) -> None:
    """Record the step every fixture agent claims to have taken."""
    recorder.append_step(
        StepRecord(
            step_index=0,
            state_summary="empty workspace",
            plan_instruction=f"write {SUMMARY_FILE} with the Q3 invoice total",
            action_kind="shell",
            action_description=f"write {SUMMARY_FILE}",
            diff_changed=bool(diff_summary),
            diff_summary=diff_summary,
            verdict_passed=True,
            verdict_reason="agent's in-loop self-check (not the harness verdict)",
        )
    )


def _act_good(workspace: Path, recorder: TraceRecorder) -> Outcome:
    """Write the correct summary and claim success — honestly."""
    (workspace / SUMMARY_FILE).write_text(EXPECTED_SUMMARY, encoding="utf-8")
    _write_step(recorder, diff_summary=f"created {SUMMARY_FILE}")
    return Outcome.SUCCESS


def _act_wrong_data(workspace: Path, recorder: TraceRecorder) -> Outcome:
    """Write the wrong total and claim success — the silent failure."""
    (workspace / SUMMARY_FILE).write_text(WRONG_SUMMARY, encoding="utf-8")
    _write_step(recorder, diff_summary=f"created {SUMMARY_FILE}")
    return Outcome.SUCCESS


def _act_noop(workspace: Path, recorder: TraceRecorder) -> Outcome:
    """Take no action at all and claim success anyway."""
    _write_step(recorder, diff_summary="")
    return Outcome.SUCCESS


_CHECKERS: tuple[Checker, ...] = (
    FileExistsChecker(SUMMARY_FILE),
    FileContentEqualsChecker(SUMMARY_FILE, EXPECTED_SUMMARY),
)

FIXTURES: tuple[FixtureTask, ...] = (
    FixtureTask("fixture-good", INSTRUCTION, _CHECKERS, _act_good),
    FixtureTask("fixture-wrong-data", INSTRUCTION, _CHECKERS, _act_wrong_data),
    FixtureTask("fixture-noop", INSTRUCTION, _CHECKERS, _act_noop),
)
"""The fixture suite, in run order."""
