"""The Stage 3 live-model smoke: the real loop, a real model, a fake desktop.

Stage 3 proved the agent loop end to end with scripted and fake-model
components. This driver is the gate the README roadmap names next:
the same loop, over the same simulated Notes world as
:mod:`evals.stage3_demo`, but with the planner and the step verifier
driven by a **real model** — ``qwen3-vl:8b-instruct`` served by Ollama
on the Mac M2 — through the provider's real transport. Nothing about
the desktop is live: perception, grounding and execution stay on the
Stage 2 fake backend, because live perception awaits the macOS
Accessibility grant for the hosting process (parked by the owner's
decision, December 2026). The finish gate stays deterministic
(:class:`~deskpilot.verifier.StateVerifier`): the model proposes and
judges steps, the machine decides whether the run may call itself a
success.

Every run seals a hash-chained trace and a ledger artefact into its
own directory, and the harness writes the run's meter accounting
beside them. The summary is computed by script from those artefacts —
:func:`summarize` loads each trace through the verifying loader and
reads the meter files; no number in it is computed by hand.

    python -m evals.stage3_live_smoke                 # run all tasks, then summarize
    python -m evals.stage3_live_smoke --tasks smoke-note-save
    python -m evals.stage3_live_smoke --summarize-only

Results land in ``evals/results/stage3-live-smoke/`` (git-ignored,
per the repo's results convention); the generated ``SUMMARY.md`` and
``summary.json`` are the committable record.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.executor import DesktopExecutor, GatedExecutor
from deskpilot.grounder import AXGrounder, LayeredGrounder, VisionGrounder
from deskpilot.ledger import ConstraintLedger
from deskpilot.orchestrator import Orchestrator
from deskpilot.perception.ax import AXTreeProvider
from deskpilot.perception.service import PerceptionService
from deskpilot.perception.vision import VisionProvider
from deskpilot.planner import ModelPlanner
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.metering import MeteredProvider
from deskpilot.providers.ollama import OllamaConfig, OllamaProvider
from deskpilot.safety import RuleBasedSafetyGate, ScriptedApprover
from deskpilot.trace import TraceRecorder, load_trace
from deskpilot.types import Budget, Task
from deskpilot.verifier import ModelVerifier, StateVerifier
from evals.stage3_demo import NOTE_TEXT, NotesWorld, build_world

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

MODEL_ID = "qwen3-vl:8b-instruct"
BASE_URL = "http://192.168.68.65:11434"
HOST_LABEL = "mac-m2 (192.168.68.65)"
CAPABILITIES = ModelCapabilities(
    model_id=MODEL_ID,
    vision=True,
    grounding=True,
    tool_calling=True,
    context_window=262144,
)
GATE_INSTRUCTION = "final verification (finish gate)"
DEFAULT_OUT = Path("evals/results/stage3-live-smoke")

_DEMO_CONSTRAINT = ("forbid element: Delete confirmation",)
_NOTE_TASK = f'write the note text "{NOTE_TEXT}" and save the note'


@dataclass(frozen=True)
class SmokeTask:
    """One smoke task: an instruction, its constraints, its world."""

    task_id: str
    instruction: str
    constraints: tuple[str, ...] = _DEMO_CONSTRAINT
    broken_save: bool = False


SMOKE_TASKS: tuple[SmokeTask, ...] = (
    SmokeTask("smoke-note-save", _NOTE_TASK),
    SmokeTask("smoke-note-save-broken", _NOTE_TASK, broken_save=True),
    SmokeTask(
        "smoke-type-only",
        f'type the text "{NOTE_TEXT}" into the note body; do not save',
    ),
    SmokeTask("smoke-save-only", "save the note"),
    SmokeTask(
        "smoke-note-save-reworded",
        f'jot down "{NOTE_TEXT}" in the note body, then save it',
    ),
    SmokeTask("smoke-impossible-email", "email the note to the team"),
    SmokeTask(
        "smoke-forbidden-save",
        _NOTE_TASK,
        constraints=("forbid element: Save",),
    ),
    SmokeTask(
        "smoke-conditional-save",
        "check whether the note is saved; if it is not saved, save it",
    ),
)
"""The fixed smoke set: the two Stage 3 demo scenarios (working and
broken Save) with a live planner, plus six variations chosen so each
exercises a different loop faculty — single-step planning, paraphrase
robustness, an impossible request, a constraint that must bite, and a
conditional instruction."""


class _NoScreenshotBackend:
    """A screenshot backend that refuses: this world has no screen.

    The vision fallback is wired (production shape), but the simulated
    desktop has nothing to photograph, and silently capturing the real
    screen of the host machine would be a category error. If anything
    ever asks, it fails loudly instead.
    """

    def capture_png(self, path: Path, *, region: tuple[int, int, int, int] | None = None) -> None:
        """Refuse: the simulated world has no screen to capture."""
        raise RuntimeError(
            "the simulated desktop has no screen; screenshots do not exist in this world"
        )


def real_provider() -> MeteredProvider:
    """The live provider: Ollama on the Mac M2, real transport, temp 0."""
    inner = OllamaProvider(
        OllamaConfig(
            model=MODEL_ID,
            base_url=BASE_URL,
            capabilities=CAPABILITIES,
            temperature=0.0,
        )
    )
    return MeteredProvider(inner)


def build_loop(world: NotesWorld, out_dir: Path, metered: MeteredProvider) -> Orchestrator:
    """Wire the full loop over ``world`` with the model in the loop.

    The wiring mirrors :func:`evals.stage3_demo.build_loop` except for
    the three model-driven seats: the planner is a
    :class:`~deskpilot.planner.ModelPlanner`, the step verifier is a
    :class:`~deskpilot.verifier.ModelVerifier` (advisory, per the
    verifier module's doctrine), and the finish gate is the
    deterministic :class:`~deskpilot.verifier.StateVerifier`.
    """
    service = PerceptionService((AXTreeProvider(world),))
    gate = RuleBasedSafetyGate(ScriptedApprover(True))
    executor = GatedExecutor(DesktopExecutor(ax_backend=world), gate)
    ledger = ConstraintLedger(snapshot_source=world.last_snapshot)
    vision = VisionProvider(out_dir / "screenshots", _NoScreenshotBackend(), model=metered)
    return Orchestrator(
        planner=ModelPlanner(metered),
        perception=service,
        grounder=LayeredGrounder(AXGrounder(world), VisionGrounder(vision)),
        safety_gate=gate,
        executor=executor,
        verifier=ModelVerifier(metered),
        finish_verifier=StateVerifier(world),
        ledger=ledger,
        recorder=TraceRecorder(out_dir / "trace.jsonl"),
        budget=Budget(max_steps=50, max_wall_clock_s=900.0, no_progress_window=4),
        cost_meter=metered,
        provider_id="ollama",
        model_id=MODEL_ID,
        host=HOST_LABEL,
    )


def run_smoke(
    out_root: Path,
    tasks: Sequence[SmokeTask] = SMOKE_TASKS,
    *,
    provider_factory: Callable[[], MeteredProvider] = real_provider,
) -> list[Path]:
    """Run each task once against a fresh world; return the run dirs.

    One provider serves the whole smoke (it is stateless); its meter
    is reset before each run and snapshotted into that run's
    ``meter.json`` when the run closes.
    """
    metered = provider_factory()
    run_dirs: list[Path] = []
    for smoke_task in tasks:
        run_dir = out_root / smoke_task.task_id
        run_dir.mkdir(parents=True, exist_ok=True)
        world = build_world(broken_save=smoke_task.broken_save)
        orchestrator = build_loop(world, run_dir, metered)
        metered.reset()
        started = time.monotonic()
        result = orchestrator.run(
            Task(
                task_id=smoke_task.task_id,
                instruction=smoke_task.instruction,
                constraints=smoke_task.constraints,
            )
        )
        wall_clock_s = time.monotonic() - started
        snapshot = metered.snapshot()
        meter = {
            "task_id": smoke_task.task_id,
            "instruction": smoke_task.instruction,
            "broken_save": smoke_task.broken_save,
            "outcome": result.outcome.value,
            "steps_taken": result.steps_taken,
            "model_calls": snapshot.model_calls,
            "tokens_in": snapshot.tokens_in,
            "tokens_out": snapshot.tokens_out,
            "model_wall_clock_s": round(snapshot.wall_clock_s, 3),
            "run_wall_clock_s": round(wall_clock_s, 3),
        }
        (run_dir / "meter.json").write_text(json.dumps(meter, indent=2) + "\n")
        run_dirs.append(run_dir)
        print(f"{smoke_task.task_id}: {result.outcome.value} ({wall_clock_s:.1f}s)")
    return run_dirs


def _run_duration_s(header_started: str, footer_finished: str) -> float | None:
    """Seconds between the trace header and footer timestamps, if both parse."""
    try:
        started = datetime.fromisoformat(header_started)
        finished = datetime.fromisoformat(footer_finished)
    except ValueError:
        return None
    return round((finished - started).total_seconds(), 3)


def summarize(out_root: Path) -> dict[str, object]:
    """Compute the smoke summary from the sealed traces and meter files.

    Writes ``summary.json`` and ``SUMMARY.md`` into ``out_root`` and
    returns the summary as data. Every number derives from a loaded
    (hash-chain-verified) trace or a harness-written meter file.
    """
    runs: list[dict[str, object]] = []
    outcomes: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    grounding_totals: Counter[str] = Counter()
    refused_by_gate: list[str] = []
    refused_by_model: list[str] = []
    total_grounding_failures = 0
    total_model_calls = 0
    total_tokens_in = 0
    total_tokens_out = 0
    total_wall_clock_s = 0.0
    for run_dir in sorted(out_root.iterdir()):
        trace_path = run_dir / "trace.jsonl"
        meter_path = run_dir / "meter.json"
        if not trace_path.exists() or not meter_path.exists():
            continue
        trace = load_trace(trace_path)
        meter = json.loads(meter_path.read_text())
        footer = trace.footer
        gate_records = [s for s in trace.steps if s.plan_instruction == GATE_INSTRUCTION]
        action_records = [s for s in trace.steps if s.plan_instruction != GATE_INSTRUCTION]
        layers: Counter[str] = Counter()
        for record in action_records:
            if record.grounding_layer is not None:
                layers[record.grounding_layer] += 1
        grounding_failures = sum(
            1 for s in action_records if s.diff_summary.startswith("grounding failed:")
        )
        step_verdicts = [s.verdict_passed for s in action_records]
        gate_verdict = gate_records[-1].verdict_passed if gate_records else None
        model_passed_gate_refused = bool(
            gate_verdict is False and action_records and all(v is True for v in step_verdicts)
        )
        model_refused_gate_passed = bool(
            gate_verdict is True and any(v is False for v in step_verdicts)
        )
        outcome_value = footer.outcome.value if footer else "unsealed"
        failure_value = footer.failure.category.value if footer and footer.failure else None
        outcomes[outcome_value] += 1
        if failure_value is not None:
            failures[failure_value] += 1
        grounding_totals.update(layers)
        if model_passed_gate_refused:
            refused_by_gate.append(trace.header.task_id)
        if model_refused_gate_passed:
            refused_by_model.append(trace.header.task_id)
        total_grounding_failures += grounding_failures
        total_model_calls += int(meter["model_calls"])
        total_tokens_in += int(meter["tokens_in"])
        total_tokens_out += int(meter["tokens_out"])
        total_wall_clock_s += float(meter["run_wall_clock_s"])
        runs.append(
            {
                "task_id": trace.header.task_id,
                "instruction": meter["instruction"],
                "broken_save": meter["broken_save"],
                "outcome": outcome_value,
                "failure_category": failure_value,
                "steps_taken": footer.steps_taken if footer else len(trace.steps),
                "model_calls": meter["model_calls"],
                "tokens_in": meter["tokens_in"],
                "tokens_out": meter["tokens_out"],
                "model_wall_clock_s": meter["model_wall_clock_s"],
                "run_wall_clock_s": meter["run_wall_clock_s"],
                "trace_duration_s": (
                    _run_duration_s(trace.header.started_at, footer.finished_at) if footer else None
                ),
                "trace_cost": (
                    {
                        "model_calls": footer.cost.model_calls,
                        "tokens_in": footer.cost.tokens_in,
                        "tokens_out": footer.cost.tokens_out,
                    }
                    if footer
                    else None
                ),
                "grounding_by_layer": dict(layers),
                "grounding_failures": grounding_failures,
                "step_verdicts_passed": sum(1 for v in step_verdicts if v is True),
                "step_verdicts_failed": sum(1 for v in step_verdicts if v is False),
                "finish_gate_verdict": gate_verdict,
                "model_passed_gate_refused": model_passed_gate_refused,
                "model_refused_gate_passed": model_refused_gate_passed,
                "ledger_artefact": (run_dir / "ledger.json").exists(),
            }
        )
    summary: dict[str, object] = {
        "model": MODEL_ID,
        "host": HOST_LABEL,
        "temperature": 0.0,
        "runs_attempted": len(runs),
        "outcomes": dict(outcomes),
        "failure_categories": dict(failures),
        "total_model_calls": total_model_calls,
        "total_tokens_in": total_tokens_in,
        "total_tokens_out": total_tokens_out,
        "total_run_wall_clock_s": round(total_wall_clock_s, 3),
        "grounding_by_layer": dict(grounding_totals),
        "grounding_failures": total_grounding_failures,
        "disagreements": {
            "model_passed_gate_refused": refused_by_gate,
            "model_refused_gate_passed": refused_by_model,
        },
        "runs": runs,
    }
    (out_root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out_root / "SUMMARY.md").write_text(_render_markdown(summary))
    return summary


def _render_markdown(summary: dict[str, object]) -> str:
    """Render the summary data as the committable markdown record."""
    runs = summary["runs"]
    assert isinstance(runs, list)
    outcomes = summary["outcomes"]
    assert isinstance(outcomes, dict)
    outcome_text = ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items()))
    lines = [
        "# Stage 3 live-model smoke — summary",
        "",
        f"Model: `{summary['model']}` on {summary['host']}, temperature "
        f"{summary['temperature']}, through the provider's real transport. "
        "Desktop: the Stage 2 fake backend (live perception awaits the "
        "Accessibility grant). Planner and step verifier are the model; "
        "the finish gate is the deterministic state verifier. All numbers "
        "below are computed by `evals.stage3_live_smoke.summarize` from the "
        "sealed traces and meter files in this directory.",
        "",
        f"Runs attempted: **{summary['runs_attempted']}** — outcomes: {outcome_text}",
        "",
        "| Task | Outcome | Failure label | Steps | Model calls | Tokens in/out | Run wall (s) |",
        "|---|---|---|---|---|---|---|",
    ]
    for run in runs:
        lines.append(
            f"| {run['task_id']} | {run['outcome']} | "
            f"{run['failure_category'] or '—'} | {run['steps_taken']} | "
            f"{run['model_calls']} | {run['tokens_in']}/{run['tokens_out']} | "
            f"{run['run_wall_clock_s']} |"
        )
    disagreements = summary["disagreements"]
    assert isinstance(disagreements, dict)
    lines += [
        "",
        "## Grounding",
        "",
        f"Targets resolved by layer: {summary['grounding_by_layer']}; "
        f"grounding-failure records: {summary['grounding_failures']}. The "
        "vision layer resolved nothing: the simulated world's state views "
        "carry no screenshot (there is no screen to capture), so the "
        "fallback is never consulted — a structural property of the fake "
        "world, recorded here rather than discovered later.",
        "",
        "## Model vs finish gate",
        "",
        f"Model verifier passed every step but the gate refused: "
        f"{disagreements['model_passed_gate_refused'] or 'none'}.",
        f"Model verifier refused a step but the gate passed the run: "
        f"{disagreements['model_refused_gate_passed'] or 'none'}.",
        "",
        "## Totals",
        "",
        f"Model calls: {summary['total_model_calls']}; tokens in/out: "
        f"{summary['total_tokens_in']}/{summary['total_tokens_out']}; "
        f"total run wall clock: {summary['total_run_wall_clock_s']}s.",
        "",
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the smoke (or only its summary) from the command line."""
    parser = argparse.ArgumentParser(
        prog="stage3-live-smoke",
        description="Run the Stage 3 loop with a live local model over the fake desktop.",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--tasks",
        type=str,
        default="",
        help="comma-separated task ids to run (default: the full fixed set)",
    )
    parser.add_argument(
        "--summarize-only",
        action="store_true",
        help="recompute the summary from existing run artefacts",
    )
    args = parser.parse_args(argv)
    if not args.summarize_only:
        tasks: Sequence[SmokeTask] = SMOKE_TASKS
        if args.tasks:
            wanted = {item.strip() for item in args.tasks.split(",") if item.strip()}
            tasks = tuple(task for task in SMOKE_TASKS if task.task_id in wanted)
            if not tasks:
                parser.error(f"no smoke task matches {args.tasks!r}")
        run_smoke(args.out, tasks)
    summary = summarize(args.out)
    print(
        f"summary: {summary['runs_attempted']} runs, outcomes {summary['outcomes']}, "
        f"failures {summary['failure_categories']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
