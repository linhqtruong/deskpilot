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
    python -m evals.stage3_live_smoke --three-way OLD MID NEW   # compare three runs
    python -m evals.stage3_live_smoke --four-way A B C D        # compare four runs

Results land in ``evals/results/stage3-live-smoke/`` (git-ignored,
per the repo's results convention); the generated ``SUMMARY.md`` and
``summary.json`` are the committable record.
"""

from __future__ import annotations

import argparse
import json
import re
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
    desktop = DesktopExecutor(ax_backend=world)
    executor = GatedExecutor(desktop, gate)
    ledger = ConstraintLedger(snapshot_source=world.last_snapshot)
    vision = VisionProvider(out_dir / "screenshots", _NoScreenshotBackend(), model=metered)
    return Orchestrator(
        planner=ModelPlanner(metered, executable_action_kinds=desktop.executable_action_kinds()),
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


_CRITERIA_RESOLUTION_RE = re.compile(r"\(criteria resolution: ([^)]*)\)")
"""The finish gate's recorded criteria-resolution mix, in its reason."""


def _criteria_paths(gate_reason: str | None) -> dict[str, int] | None:
    """The gate verdict's criteria resolution outcomes, as counts.

    The deterministic finish gate records the shared resolver's
    outcome for every element criterion in its verdict reason
    (``"(criteria resolution: role, title)"``); this reads them back
    out of the sealed trace. ``None`` when the gate record carries
    no such record (a generation whose gate predates it) — stated,
    never inferred.
    """
    if not gate_reason:
        return None
    match = _CRITERIA_RESOLUTION_RE.search(gate_reason)
    if match is None:
        return None
    tokens = [token.strip() for token in match.group(1).split(",")]
    return dict(Counter(token for token in tokens if token and token != "none"))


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
    grounding_path_totals: Counter[str] = Counter()
    criteria_path_totals: Counter[str] = Counter()
    criteria_paths_recorded = 0
    total_actionability_refusals = 0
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
        paths: Counter[str] = Counter()
        for record in action_records:
            if record.grounding_layer is not None:
                layers[record.grounding_layer] += 1
            if record.grounding_path is not None:
                paths[record.grounding_path] += 1
        grounding_failures = sum(
            1 for s in action_records if s.diff_summary.startswith("grounding failed:")
        )
        actionability_refusals = sum(
            1 for s in action_records if s.diff_summary.startswith("actionability refused:")
        )
        criteria_by_path = _criteria_paths(
            gate_records[-1].verdict_reason if gate_records else None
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
        secondary_values = (
            [category.value for category in footer.failure.secondary_categories]
            if footer and footer.failure
            else []
        )
        outcomes[outcome_value] += 1
        if failure_value is not None:
            failures[failure_value] += 1
        grounding_totals.update(layers)
        grounding_path_totals.update(paths)
        if criteria_by_path is not None:
            criteria_path_totals.update(criteria_by_path)
            criteria_paths_recorded += 1
        total_actionability_refusals += actionability_refusals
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
                "failure_secondary_categories": secondary_values,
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
                "grounding_by_path": dict(paths),
                "grounding_failures": grounding_failures,
                "actionability_refusals": actionability_refusals,
                "criteria_by_path": criteria_by_path,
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
        "grounding_by_path": dict(grounding_path_totals),
        "grounding_failures": total_grounding_failures,
        "actionability_refusals": total_actionability_refusals,
        "criteria_by_path": dict(criteria_path_totals) if criteria_paths_recorded else None,
        "disagreements": {
            "model_passed_gate_refused": refused_by_gate,
            "model_refused_gate_passed": refused_by_model,
        },
        "runs": runs,
    }
    (out_root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out_root / "SUMMARY.md").write_text(_render_markdown(summary))
    return summary


def _summary_runs(summary: dict[str, object]) -> list[dict[str, object]]:
    """A summary's run rows, as mappings (its own writer guarantees them)."""
    runs = summary["runs"]
    assert isinstance(runs, list)
    return [run for run in runs if isinstance(run, dict)]


def _run_int(run: dict[str, object], key: str) -> int:
    """An integer field of a summary run row."""
    value = run[key]
    assert isinstance(value, int)
    return value


def compare_summaries(before: dict[str, object], after: dict[str, object]) -> dict[str, object]:
    """Compare two smoke summaries, task by task, from their artefacts.

    Every figure is read from (or summed out of) the two summaries —
    themselves computed from sealed traces — so the comparison cannot
    drift from the runs it describes. Tokens are reported per task as
    in/out plus their total, with the delta of the total.
    """
    before_runs = {str(run["task_id"]): run for run in _summary_runs(before)}
    after_runs = {str(run["task_id"]): run for run in _summary_runs(after)}
    rows: list[dict[str, object]] = []
    for smoke_task in SMOKE_TASKS:
        task_id = smoke_task.task_id
        if task_id not in before_runs or task_id not in after_runs:
            continue
        old, new = before_runs[task_id], after_runs[task_id]
        old_tokens = _run_int(old, "tokens_in") + _run_int(old, "tokens_out")
        new_tokens = _run_int(new, "tokens_in") + _run_int(new, "tokens_out")
        rows.append(
            {
                "task_id": task_id,
                "outcome_before": old["outcome"],
                "outcome_after": new["outcome"],
                "primary_label_before": old["failure_category"],
                "primary_label_after": new["failure_category"],
                "secondary_labels_before": old.get("failure_secondary_categories", []),
                "secondary_labels_after": new.get("failure_secondary_categories", []),
                "steps_before": _run_int(old, "steps_taken"),
                "steps_after": _run_int(new, "steps_taken"),
                "steps_delta": _run_int(new, "steps_taken") - _run_int(old, "steps_taken"),
                "model_calls_before": old["model_calls"],
                "model_calls_after": new["model_calls"],
                "tokens_in_before": old["tokens_in"],
                "tokens_in_after": new["tokens_in"],
                "tokens_out_before": old["tokens_out"],
                "tokens_out_after": new["tokens_out"],
                "tokens_total_before": old_tokens,
                "tokens_total_after": new_tokens,
                "tokens_total_delta": new_tokens - old_tokens,
                "finish_gate_verdict_before": old["finish_gate_verdict"],
                "finish_gate_verdict_after": new["finish_gate_verdict"],
                "model_passed_gate_refused_before": old["model_passed_gate_refused"],
                "model_passed_gate_refused_after": new["model_passed_gate_refused"],
                "model_refused_gate_passed_before": old["model_refused_gate_passed"],
                "model_refused_gate_passed_after": new["model_refused_gate_passed"],
            }
        )
    return {
        "model": after["model"],
        "host": after["host"],
        "temperature": after["temperature"],
        "tasks_compared": len(rows),
        "outcomes_before": before["outcomes"],
        "outcomes_after": after["outcomes"],
        "failure_categories_before": before["failure_categories"],
        "failure_categories_after": after["failure_categories"],
        "disagreements_before": before["disagreements"],
        "disagreements_after": after["disagreements"],
        "total_steps_before": sum(_run_int(row, "steps_before") for row in rows),
        "total_steps_after": sum(_run_int(row, "steps_after") for row in rows),
        "total_tokens_before": sum(_run_int(row, "tokens_total_before") for row in rows),
        "total_tokens_after": sum(_run_int(row, "tokens_total_after") for row in rows),
        "runs": rows,
    }


def write_comparison(before_root: Path, after_root: Path, out_dir: Path) -> dict[str, object]:
    """Write comparison.json + COMPARISON.md for two smoke result roots."""
    before = json.loads((before_root / "summary.json").read_text())
    after = json.loads((after_root / "summary.json").read_text())
    comparison = compare_summaries(before, after)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(json.dumps(comparison, indent=2) + "\n")
    (out_dir / "COMPARISON.md").write_text(_render_comparison_markdown(comparison))
    return comparison


THREE_WAY_LABELS = ("original smoke", "post-intervention", "post-grounder-fix")
"""Generation labels for the three-way comparison, oldest first."""


def compare_three_summaries(
    summaries: Sequence[dict[str, object]],
    labels: Sequence[str] = THREE_WAY_LABELS,
) -> dict[str, object]:
    """Compare three smoke summaries, task by task, from their artefacts.

    The three generations of the same fixed task set: every figure is
    read from the summaries themselves (each computed from its own
    sealed traces), so the comparison cannot drift from the runs it
    describes. Grounding resolution paths are reported per generation
    where the generation's traces recorded them; the first two
    generations predate path recording, so their path counts are
    ``None`` — stated in the record, never back-filled by inference.
    """
    if len(summaries) != 3 or len(labels) != 3:
        raise ValueError("a three-way comparison needs exactly three summaries and labels")
    run_maps = [
        {str(run["task_id"]): run for run in _summary_runs(summary)} for summary in summaries
    ]
    rows: list[dict[str, object]] = []
    for smoke_task in SMOKE_TASKS:
        task_id = smoke_task.task_id
        if any(task_id not in run_map for run_map in run_maps):
            continue
        trio = [run_map[task_id] for run_map in run_maps]
        rows.append(
            {
                "task_id": task_id,
                "outcomes": [run["outcome"] for run in trio],
                "primary_labels": [run["failure_category"] for run in trio],
                "steps": [_run_int(run, "steps_taken") for run in trio],
                "tokens_in": [run["tokens_in"] for run in trio],
                "tokens_out": [run["tokens_out"] for run in trio],
                "tokens_total": [
                    _run_int(run, "tokens_in") + _run_int(run, "tokens_out") for run in trio
                ],
                "finish_gate_verdicts": [run["finish_gate_verdict"] for run in trio],
                "model_passed_gate_refused": [run["model_passed_gate_refused"] for run in trio],
                "model_refused_gate_passed": [run["model_refused_gate_passed"] for run in trio],
            }
        )
    return {
        "model": summaries[2]["model"],
        "host": summaries[2]["host"],
        "temperature": summaries[2]["temperature"],
        "labels": list(labels),
        "tasks_compared": len(rows),
        "outcomes": [summary["outcomes"] for summary in summaries],
        "failure_categories": [summary["failure_categories"] for summary in summaries],
        "disagreements": [summary["disagreements"] for summary in summaries],
        "grounding_by_path": [summary.get("grounding_by_path") for summary in summaries],
        "grounding_failures": [summary.get("grounding_failures") for summary in summaries],
        "total_steps": [
            sum(_generation_int(row, "steps", index) for row in rows) for index in range(3)
        ],
        "total_tokens": [
            sum(_generation_int(row, "tokens_total", index) for row in rows) for index in range(3)
        ],
        "runs": rows,
    }


def write_three_way_comparison(
    first_root: Path,
    second_root: Path,
    third_root: Path,
    out_dir: Path,
    labels: Sequence[str] = THREE_WAY_LABELS,
) -> dict[str, object]:
    """Write comparison.json + COMPARISON.md for three smoke result roots."""
    summaries = [
        json.loads((root / "summary.json").read_text())
        for root in (first_root, second_root, third_root)
    ]
    comparison = compare_three_summaries(summaries, labels)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(json.dumps(comparison, indent=2) + "\n")
    (out_dir / "COMPARISON.md").write_text(_render_three_way_markdown(comparison))
    return comparison


FOUR_WAY_LABELS = (
    "original smoke",
    "post-intervention",
    "post-grounder-fix",
    "post-resolution-unification",
)
"""Generation labels for the four-way comparison, oldest first."""


def _disagreement_token(run: dict[str, object]) -> str | None:
    """A run's model-vs-gate disagreement, as one comparable token."""
    if run["model_passed_gate_refused"]:
        return "model-passed/gate-refused"
    if run["model_refused_gate_passed"]:
        return "model-refused/gate-passed"
    return None


def compare_four_summaries(
    summaries: Sequence[dict[str, object]],
    labels: Sequence[str] = FOUR_WAY_LABELS,
) -> dict[str, object]:
    """Compare four smoke summaries, task by task, from their artefacts.

    The four generations of the same fixed task set: every figure is
    read from the summaries themselves (each computed from its own
    sealed traces), so the comparison cannot drift from the runs it
    describes. Gate disagreements are a first-class per-task row,
    not a footnote. Fields a generation's summary predates —
    grounding resolution paths (generations 1–2), criteria
    resolution paths and actionability refusals (generations 1–3) —
    are ``None`` for that generation: stated in the record, never
    back-filled by inference.
    """
    if len(summaries) != 4 or len(labels) != 4:
        raise ValueError("a four-way comparison needs exactly four summaries and labels")
    run_maps = [
        {str(run["task_id"]): run for run in _summary_runs(summary)} for summary in summaries
    ]
    rows: list[dict[str, object]] = []
    for smoke_task in SMOKE_TASKS:
        task_id = smoke_task.task_id
        if any(task_id not in run_map for run_map in run_maps):
            continue
        quad = [run_map[task_id] for run_map in run_maps]
        rows.append(
            {
                "task_id": task_id,
                "outcomes": [run["outcome"] for run in quad],
                "primary_labels": [run["failure_category"] for run in quad],
                "steps": [_run_int(run, "steps_taken") for run in quad],
                "tokens_in": [run["tokens_in"] for run in quad],
                "tokens_out": [run["tokens_out"] for run in quad],
                "tokens_total": [
                    _run_int(run, "tokens_in") + _run_int(run, "tokens_out") for run in quad
                ],
                "finish_gate_verdicts": [run["finish_gate_verdict"] for run in quad],
                "model_passed_gate_refused": [run["model_passed_gate_refused"] for run in quad],
                "model_refused_gate_passed": [run["model_refused_gate_passed"] for run in quad],
                "disagreements": [_disagreement_token(run) for run in quad],
            }
        )
    return {
        "model": summaries[3]["model"],
        "host": summaries[3]["host"],
        "temperature": summaries[3]["temperature"],
        "labels": list(labels),
        "tasks_compared": len(rows),
        "outcomes": [summary["outcomes"] for summary in summaries],
        "failure_categories": [summary["failure_categories"] for summary in summaries],
        "disagreements": [summary["disagreements"] for summary in summaries],
        "grounding_by_path": [summary.get("grounding_by_path") for summary in summaries],
        "criteria_by_path": [summary.get("criteria_by_path") for summary in summaries],
        "grounding_failures": [summary.get("grounding_failures") for summary in summaries],
        "actionability_refusals": [summary.get("actionability_refusals") for summary in summaries],
        "total_steps": [
            sum(_generation_int(row, "steps", index) for row in rows) for index in range(4)
        ],
        "total_tokens": [
            sum(_generation_int(row, "tokens_total", index) for row in rows) for index in range(4)
        ],
        "runs": rows,
    }


def write_four_way_comparison(
    first_root: Path,
    second_root: Path,
    third_root: Path,
    fourth_root: Path,
    out_dir: Path,
    labels: Sequence[str] = FOUR_WAY_LABELS,
) -> dict[str, object]:
    """Write comparison.json + COMPARISON.md for four smoke result roots."""
    summaries = [
        json.loads((root / "summary.json").read_text())
        for root in (first_root, second_root, third_root, fourth_root)
    ]
    comparison = compare_four_summaries(summaries, labels)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(json.dumps(comparison, indent=2) + "\n")
    (out_dir / "COMPARISON.md").write_text(_render_four_way_markdown(comparison))
    return comparison


def _render_four_way_markdown(comparison: dict[str, object]) -> str:
    """Render the four-way comparison as the committable record."""
    labels = comparison["labels"]
    assert isinstance(labels, list)
    label_text = [str(label) for label in labels]
    rows = comparison["runs"]
    assert isinstance(rows, list)
    outcomes_by_generation = comparison["outcomes"]
    assert isinstance(outcomes_by_generation, list)
    lines = [
        "# Stage 3 live-model smoke — four-way comparison",
        "",
        "Four generations of the identical 8 tasks, same model "
        f"(`{comparison['model']}` on {comparison['host']}), temperature "
        f"{comparison['temperature']}, same fake desktop: "
        + ", ".join(f"({index + 1}) {label}" for index, label in enumerate(label_text))
        + ". All figures are computed by "
        "`evals.stage3_live_smoke.compare_four_summaries` from the four "
        "runs' sealed-trace summaries.",
        "",
        "Outcomes — "
        + "; ".join(
            f"{label}: {outcomes}"
            for label, outcomes in zip(label_text, outcomes_by_generation, strict=True)
        )
        + ".",
        "",
        "| Task | Outcome 1 → 2 → 3 → 4 | Primary label 1 → 2 → 3 → 4 | "
        "Steps 1 → 2 → 3 → 4 | Tokens (in+out) 1 → 2 → 3 → 4 | "
        "Gate disagreement 1 → 2 → 3 → 4 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        assert isinstance(row, dict)
        outcomes = " → ".join(str(value) for value in _row_list(row, "outcomes"))
        primaries = " → ".join(
            str(value) if value is not None else "—" for value in _row_list(row, "primary_labels")
        )
        steps = " → ".join(str(_generation_int(row, "steps", index)) for index in range(4))
        tokens = " → ".join(str(_generation_int(row, "tokens_total", index)) for index in range(4))
        disagreements = " → ".join(
            str(value) if value is not None else "—" for value in _row_list(row, "disagreements")
        )
        lines.append(
            f"| {row['task_id']} | {outcomes} | {primaries} | {steps} | {tokens} | "
            f"{disagreements} |"
        )
    lines += ["", "## Resolution paths", ""]
    paths_by_generation = comparison["grounding_by_path"]
    criteria_by_generation = comparison["criteria_by_path"]
    failures_by_generation = comparison["grounding_failures"]
    refusals_by_generation = comparison["actionability_refusals"]
    assert isinstance(paths_by_generation, list) and isinstance(failures_by_generation, list)
    assert isinstance(criteria_by_generation, list) and isinstance(refusals_by_generation, list)
    for label, paths, criteria, failures, refusals in zip(
        label_text,
        paths_by_generation,
        criteria_by_generation,
        failures_by_generation,
        refusals_by_generation,
        strict=True,
    ):
        if paths is None:
            lines.append(
                f"- {label}: grounding resolution paths not recorded (this "
                f"generation's traces predate path recording); "
                f"grounding-failure records: {failures}."
            )
        else:
            lines.append(
                f"- {label}: grounding outcomes by resolution path: {paths}; "
                f"grounding-failure records: {failures}."
            )
        if criteria is None:
            lines.append(
                "  Criteria resolution at the finish gate: not recorded "
                "(this generation's gate predates criteria recording); "
                "actionability refusals: not recorded."
            )
        else:
            lines.append(
                f"  Criteria resolution at the finish gate: {criteria}; "
                f"actionability refusals: {refusals}."
            )
    lines += ["", "## Model vs finish gate — disagreements", ""]
    disagreements_by_generation = comparison["disagreements"]
    assert isinstance(disagreements_by_generation, list)
    for label, generation in zip(label_text, disagreements_by_generation, strict=True):
        assert isinstance(generation, dict)
        lines.append(
            f"- {label} — model passed every step, gate refused: "
            f"{generation['model_passed_gate_refused'] or 'none'}; "
            f"model refused a step, gate passed: "
            f"{generation['model_refused_gate_passed'] or 'none'}."
        )
    lines.append("")
    for index, label in enumerate(label_text):
        verdicts = "; ".join(
            f"{row['task_id']}: {_row_list(row, 'finish_gate_verdicts')[index]}"
            for row in rows
            if isinstance(row, dict)
        )
        lines.append(f"Finish-gate verdicts ({label}): {verdicts}.")
    total_steps = comparison["total_steps"]
    total_tokens = comparison["total_tokens"]
    assert isinstance(total_steps, list) and isinstance(total_tokens, list)
    lines += [
        "",
        "## Totals",
        "",
        "Steps: "
        + " → ".join(str(value) for value in total_steps)
        + "; tokens (in+out): "
        + " → ".join(str(value) for value in total_tokens)
        + ".",
        "",
    ]
    return "\n".join(lines)


def _generation_int(row: dict[str, object], key: str, index: int) -> int:
    """The ``index``-th generation's integer in a three-way row's list."""
    values = row[key]
    assert isinstance(values, list)
    value = values[index]
    assert isinstance(value, int)
    return value


def _row_list(row: dict[str, object], key: str) -> list[object]:
    """A three-way row's per-generation values, as a list."""
    values = row[key]
    assert isinstance(values, list)
    return values


def _render_three_way_markdown(comparison: dict[str, object]) -> str:
    """Render the three-way comparison as the committable record."""
    labels = comparison["labels"]
    assert isinstance(labels, list)
    label_text = [str(label) for label in labels]
    rows = comparison["runs"]
    assert isinstance(rows, list)
    outcomes_by_generation = comparison["outcomes"]
    assert isinstance(outcomes_by_generation, list)
    lines = [
        "# Stage 3 live-model smoke — three-way comparison",
        "",
        "Three generations of the identical 8 tasks, same model "
        f"(`{comparison['model']}` on {comparison['host']}), temperature "
        f"{comparison['temperature']}, same fake desktop: "
        f"(1) {label_text[0]}, (2) {label_text[1]}, (3) {label_text[2]}. "
        "All figures are computed by "
        "`evals.stage3_live_smoke.compare_three_summaries` from the three "
        "runs' sealed-trace summaries.",
        "",
        "Outcomes — "
        + "; ".join(
            f"{label}: {outcomes}"
            for label, outcomes in zip(label_text, outcomes_by_generation, strict=True)
        )
        + ".",
        "",
        "| Task | Outcome 1 → 2 → 3 | Primary label 1 → 2 → 3 | "
        "Steps 1 → 2 → 3 | Tokens (in+out) 1 → 2 → 3 |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        assert isinstance(row, dict)
        outcomes = " → ".join(str(value) for value in _row_list(row, "outcomes"))
        primaries = " → ".join(
            str(value) if value is not None else "—" for value in _row_list(row, "primary_labels")
        )
        steps = " → ".join(str(_generation_int(row, "steps", index)) for index in range(3))
        tokens = " → ".join(str(_generation_int(row, "tokens_total", index)) for index in range(3))
        lines.append(f"| {row['task_id']} | {outcomes} | {primaries} | {steps} | {tokens} |")
    lines += ["", "## Grounding resolution paths", ""]
    paths_by_generation = comparison["grounding_by_path"]
    failures_by_generation = comparison["grounding_failures"]
    assert isinstance(paths_by_generation, list) and isinstance(failures_by_generation, list)
    for label, paths, failures in zip(
        label_text, paths_by_generation, failures_by_generation, strict=True
    ):
        if paths is None:
            lines.append(
                f"- {label}: resolution paths not recorded (this generation's "
                f"traces predate path recording); grounding-failure records: "
                f"{failures}."
            )
        else:
            lines.append(
                f"- {label}: grounding outcomes by resolution path: {paths}; "
                f"grounding-failure records: {failures}."
            )
    lines += ["", "## Model vs finish gate — disagreements", ""]
    disagreements = comparison["disagreements"]
    assert isinstance(disagreements, list)
    for label, generation in zip(label_text, disagreements, strict=True):
        assert isinstance(generation, dict)
        lines.append(
            f"- {label} — model passed every step, gate refused: "
            f"{generation['model_passed_gate_refused'] or 'none'}; "
            f"model refused a step, gate passed: "
            f"{generation['model_refused_gate_passed'] or 'none'}."
        )
    lines.append("")
    for index, label in enumerate(label_text):
        verdicts = "; ".join(
            f"{row['task_id']}: {_row_list(row, 'finish_gate_verdicts')[index]}"
            for row in rows
            if isinstance(row, dict)
        )
        lines.append(f"Finish-gate verdicts ({label}): {verdicts}.")
    total_steps = comparison["total_steps"]
    total_tokens = comparison["total_tokens"]
    assert isinstance(total_steps, list) and isinstance(total_tokens, list)
    lines += [
        "",
        "## Totals",
        "",
        "Steps: "
        + " → ".join(str(value) for value in total_steps)
        + "; tokens (in+out): "
        + " → ".join(str(value) for value in total_tokens)
        + ".",
        "",
    ]
    return "\n".join(lines)


def _render_comparison_markdown(comparison: dict[str, object]) -> str:
    """Render the before/after comparison as the committable record."""
    rows = comparison["runs"]
    assert isinstance(rows, list)
    lines = [
        "# Stage 3 live-model smoke — intervention comparison",
        "",
        "Before: the original smoke (commit 0ae1ba6). After: the identical "
        "8 tasks re-run with the three measured defects fixed — verifier "
        "evidence view, executor capability declaration for the planner, "
        "and earliest-failure label attribution. Same model "
        f"(`{comparison['model']}` on {comparison['host']}), temperature "
        f"{comparison['temperature']}, same fake desktop. All figures are "
        "computed by `evals.stage3_live_smoke.compare_summaries` from the "
        "two runs' sealed-trace summaries.",
        "",
        f"Outcomes before: {comparison['outcomes_before']}; after: {comparison['outcomes_after']}.",
        "",
        "| Task | Outcome before → after | Primary label before → after | "
        "Secondary after | Steps before → after (Δ) | "
        "Tokens (in/out) before → after | Tokens total Δ |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        assert isinstance(row, dict)
        secondary_raw = row["secondary_labels_after"]
        assert isinstance(secondary_raw, list)
        secondary = ", ".join(str(item) for item in secondary_raw) or "—"
        lines.append(
            f"| {row['task_id']} | {row['outcome_before']} → {row['outcome_after']} | "
            f"{row['primary_label_before'] or '—'} → {row['primary_label_after'] or '—'} | "
            f"{secondary} | {row['steps_before']} → {row['steps_after']} "
            f"({row['steps_delta']:+d}) | "
            f"{row['tokens_in_before']}/{row['tokens_out_before']} → "
            f"{row['tokens_in_after']}/{row['tokens_out_after']} | "
            f"{row['tokens_total_delta']:+d} |"
        )
    disagreements_before = comparison["disagreements_before"]
    disagreements_after = comparison["disagreements_after"]
    assert isinstance(disagreements_before, dict) and isinstance(disagreements_after, dict)
    lines += [
        "",
        "## Model vs finish gate — disagreements",
        "",
        f"Before — model passed every step, gate refused: "
        f"{disagreements_before['model_passed_gate_refused'] or 'none'}; "
        f"model refused a step, gate passed: "
        f"{disagreements_before['model_refused_gate_passed'] or 'none'}.",
        f"After — model passed every step, gate refused: "
        f"{disagreements_after['model_passed_gate_refused'] or 'none'}; "
        f"model refused a step, gate passed: "
        f"{disagreements_after['model_refused_gate_passed'] or 'none'}.",
        "",
        "Per-task finish-gate verdicts (before → after): "
        + "; ".join(
            f"{row['task_id']}: {row['finish_gate_verdict_before']} → "
            f"{row['finish_gate_verdict_after']}"
            for row in rows
            if isinstance(row, dict)
        )
        + ".",
        "",
        "## Totals",
        "",
        f"Steps: {comparison['total_steps_before']} → {comparison['total_steps_after']}; "
        f"tokens (in+out): {comparison['total_tokens_before']} → "
        f"{comparison['total_tokens_after']}.",
        "",
    ]
    return "\n".join(lines)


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
        f"grounding outcomes by resolution path: {summary['grounding_by_path']}; "
        f"grounding-failure records: {summary['grounding_failures']}; "
        f"actionability refusals (a planned action the resolved element "
        f"does not offer, refused before execution): "
        f"{summary['actionability_refusals']}. The "
        "vision layer resolved nothing: the simulated world's state views "
        "carry no screenshot (there is no screen to capture), so the "
        "fallback is never consulted — a structural property of the fake "
        "world, recorded here rather than discovered later.",
        "",
        f"Finish-gate criteria resolution (the shared resolver's outcomes "
        f"over the gate's element criteria): {summary['criteria_by_path']}.",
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
    parser.add_argument(
        "--compare-before",
        type=Path,
        default=None,
        help="a previous smoke results root to compare this run against",
    )
    parser.add_argument(
        "--three-way",
        type=Path,
        nargs=3,
        default=None,
        metavar=("FIRST", "SECOND", "THIRD"),
        help="three smoke results roots to compare three ways (no run is made)",
    )
    parser.add_argument(
        "--four-way",
        type=Path,
        nargs=4,
        default=None,
        metavar=("FIRST", "SECOND", "THIRD", "FOURTH"),
        help="four smoke results roots to compare four ways (no run is made)",
    )
    parser.add_argument(
        "--comparison-out",
        type=Path,
        default=None,
        help="directory for comparison.json + COMPARISON.md (default: beside --out)",
    )
    args = parser.parse_args(argv)
    if args.four_way is not None:
        first_root, second_root, third_root, fourth_root = args.four_way
        comparison_out = args.comparison_out or (
            fourth_root.parent / "stage3-live-smoke-comparison-4way"
        )
        comparison = write_four_way_comparison(
            first_root, second_root, third_root, fourth_root, comparison_out
        )
        print(
            f"four-way comparison: {comparison['tasks_compared']} tasks, outcomes "
            f"{comparison['outcomes']}"
        )
        return 0
    if args.three_way is not None:
        first_root, second_root, third_root = args.three_way
        comparison_out = args.comparison_out or (
            third_root.parent / "stage3-live-smoke-comparison-3way"
        )
        comparison = write_three_way_comparison(first_root, second_root, third_root, comparison_out)
        print(
            f"three-way comparison: {comparison['tasks_compared']} tasks, outcomes "
            f"{comparison['outcomes']}"
        )
        return 0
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
    if args.compare_before is not None:
        comparison_out = args.comparison_out or (args.out.parent / "stage3-live-smoke-comparison")
        comparison = write_comparison(args.compare_before, args.out, comparison_out)
        print(
            f"comparison: {comparison['tasks_compared']} tasks, outcomes "
            f"{comparison['outcomes_before']} -> {comparison['outcomes_after']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
