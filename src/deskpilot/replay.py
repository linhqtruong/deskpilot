"""Replay tool: step through a trace in readable form.

Usage: ``python -m deskpilot.replay TRACE.jsonl``

The trace's hash chain is verified before anything is shown — replay
never presents an unverified trace as evidence. What replay shows is
the run as the agent recorded it, including its claimed outcome; the
binding judgement of that claim belongs to the harness's state-based
checkers, not to the trace.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.trace import Trace, TraceIntegrityError, load_trace

if TYPE_CHECKING:
    from collections.abc import Sequence


def format_trace(trace: Trace, *, source: str) -> str:
    """Render ``trace`` as a readable, step-by-step transcript."""
    total = 1 + len(trace.steps) + (1 if trace.footer is not None else 0)
    state = "sealed" if trace.sealed else "UNSEALED (no footer)"
    lines = [
        f"Trace: {source}",
        f"Integrity: OK - {total} records, hash chain verified, {state}",
    ]
    header = trace.header
    lines.append(
        f"Run: task {header.task_id} - provider {header.provider_id} - "
        f"model {header.model_id} - host {header.host}"
    )
    lines.append(f"Instruction: {header.instruction}")
    lines.append(f"Started: {header.started_at}")
    if trace.steps:
        lines.append("")
        lines.append("Steps:")
        for step in trace.steps:
            lines.append(f"  [{step.step_index}] {step.plan_instruction or '(no plan)'}")
            if step.action_kind:
                lines.append(f"      action: {step.action_kind} - {step.action_description}")
            if step.diff_summary:
                lines.append(f"      diff: {step.diff_summary}")
            if step.verdict_passed is not None:
                verdict = "PASS" if step.verdict_passed else "FAIL"
                lines.append(f"      in-loop verdict: {verdict} - {step.verdict_reason}")
    lines.append("")
    footer = trace.footer
    if footer is None:
        lines.append("Outcome: (none - the trace is unsealed)")
    else:
        lines.append(
            f"Outcome (claimed): {footer.outcome.value} - steps: {footer.steps_taken} - "
            f"model calls: {footer.cost.model_calls} - "
            f"wall clock: {footer.cost.wall_clock_s}s"
        )
        if footer.failure is not None:
            lines.append(
                f"Failure label: {footer.failure.category.value} "
                f"(step {footer.failure.step_index}) - {footer.failure.note}"
            )
        lines.append(f"Finished: {footer.finished_at}")
    lines.append("")
    lines.append("Note: the outcome above is the agent's claim. Whether it is true is")
    lines.append("decided by the harness's state-based checkers, not by this trace.")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Replay the trace file named on the command line."""
    parser = argparse.ArgumentParser(
        prog="deskpilot-replay",
        description="Verify a DeskPilot trace and print it step by step.",
    )
    parser.add_argument("trace", type=Path, help="path to a trace JSONL file")
    args = parser.parse_args(argv)
    try:
        trace = load_trace(args.trace)
    except TraceIntegrityError as exc:
        print(f"Integrity: FAILED - {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Cannot read trace: {exc}", file=sys.stderr)
        return 1
    print(format_trace(trace, source=str(args.trace)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
