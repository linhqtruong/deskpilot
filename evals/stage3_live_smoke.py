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
    python -m evals.stage3_live_smoke --five-way A B C D E      # compare five runs
    python -m evals.stage3_live_smoke --six-way A B C D E F     # compare six runs
    python -m evals.stage3_live_smoke --seven-way A B C D E F G # compare seven runs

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
VALIDATION_INSTRUCTION = "plan validation"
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


_CRITERIA_MIX_RE = re.compile(r"\(criteria mix: positive=(\d+), absence=(\d+), uncheckable=(\d+)\)")
"""The finish gate's recorded criteria mix, in its verdict reason."""

_CRITERIA_INSUFFICIENCY_MARKER = "criteria insufficiency:"
"""The gate's criteria-sufficiency refusal, named in its verdict reason."""


def _criteria_mix_from_reason(gate_reason: str | None) -> dict[str, int] | None:
    """The gate verdict's criteria mix, as counts by criterion form.

    The finish gate classifies every plan criterion it judged and
    records the mix in its verdict reason (``"(criteria mix:
    positive=1, absence=1, uncheckable=0)"``); this reads it back
    out of the sealed trace. ``None`` when the gate record carries
    no such record (a generation whose gate predates criteria-mix
    recording, or a run that never reached the gate) — stated,
    never inferred.
    """
    if not gate_reason:
        return None
    match = _CRITERIA_MIX_RE.search(gate_reason)
    if match is None:
        return None
    positive, absence, uncheckable = (int(group) for group in match.groups())
    return {"positive": positive, "absence": absence, "uncheckable": uncheckable}


_CRITERIA_RELEVANCE_RE = re.compile(
    r"\(criteria relevance: durable criteria=(\d+), state-changing steps=(\d+), "
    r"covered steps=(\d+)\)"
)
"""The finish gate's recorded criteria relevance, in its verdict reason."""


def _criteria_relevance_from_reason(gate_reason: str | None) -> dict[str, int] | None:
    """The gate verdict's criteria relevance, as counts.

    The finish gate computes the plan's criteria relevance — how
    many durable-effect (saved-value) criteria it carries, over how
    many state-changing steps, and how many of those steps a
    durable criterion covers — and records it in its verdict reason
    (``"(criteria relevance: durable criteria=1, state-changing
    steps=2, covered steps=1)"``); this reads it back out of the
    sealed trace. ``None`` when the gate record carries no such
    record (a generation whose gate predates relevance recording,
    or a run that never reached the gate) — stated, never inferred.
    """
    if not gate_reason:
        return None
    match = _CRITERIA_RELEVANCE_RE.search(gate_reason)
    if match is None:
        return None
    durable, state_changing, covered = (int(group) for group in match.groups())
    return {
        "durable_criteria": durable,
        "state_changing_steps": state_changing,
        "covered_steps": covered,
    }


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
    criteria_mix_totals: Counter[str] = Counter()
    criteria_mixes_recorded = 0
    relevance_totals: Counter[str] = Counter()
    relevance_present_runs: list[str] = []
    relevance_absent_runs: list[str] = []
    certified_successes: list[str] = []
    criteria_refused_runs: list[str] = []
    known_false_successes: list[str] = []
    validation_recorded_runs = 0
    validation_records_passed = 0
    validation_records_rejected = 0
    validation_recovered_runs: list[str] = []
    validation_unrecovered_runs: list[str] = []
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
        validation_records = [
            s for s in trace.steps if s.plan_instruction == VALIDATION_INSTRUCTION
        ]
        action_records = [
            s
            for s in trace.steps
            if s.plan_instruction not in (GATE_INSTRUCTION, VALIDATION_INSTRUCTION)
        ]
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
        run_validation: dict[str, object] | None = None
        if validation_records:
            last_validation = validation_records[-1]
            run_validation = {
                "attempts": len(validation_records),
                "accepted": any(s.verdict_passed is True for s in validation_records),
                "rejected": sum(1 for s in validation_records if s.verdict_passed is False),
                "rejection_reasons": [
                    s.verdict_reason for s in validation_records if s.verdict_passed is False
                ],
                "criteria_mix": _criteria_mix_from_reason(last_validation.verdict_reason),
                "criteria_relevance": _criteria_relevance_from_reason(
                    last_validation.verdict_reason
                ),
            }
            validation_recorded_runs += 1
            validation_records_passed += sum(
                1 for s in validation_records if s.verdict_passed is True
            )
            rejected_count = run_validation["rejected"]
            assert isinstance(rejected_count, int)
            validation_records_rejected += rejected_count
            if rejected_count and run_validation["accepted"]:
                validation_recovered_runs.append(trace.header.task_id)
            elif rejected_count:
                validation_unrecovered_runs.append(trace.header.task_id)
        step_verdicts = [s.verdict_passed for s in action_records]
        gate_verdict = gate_records[-1].verdict_passed if gate_records else None
        gate_reason = gate_records[-1].verdict_reason if gate_records else None
        run_criteria_mix = _criteria_mix_from_reason(gate_reason)
        run_relevance = _criteria_relevance_from_reason(gate_reason)
        criteria_refused = bool(
            gate_verdict is False
            and gate_reason is not None
            and _CRITERIA_INSUFFICIENCY_MARKER in gate_reason
        )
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
        if run_criteria_mix is not None:
            criteria_mix_totals.update(run_criteria_mix)
            criteria_mixes_recorded += 1
        if run_relevance is not None:
            relevance_totals.update(run_relevance)
            if run_relevance["covered_steps"] >= 1:
                relevance_present_runs.append(trace.header.task_id)
            else:
                relevance_absent_runs.append(trace.header.task_id)
        if (
            outcome_value == "success"
            and run_criteria_mix is not None
            and run_criteria_mix["positive"] >= 1
        ):
            certified_successes.append(trace.header.task_id)
        if criteria_refused:
            criteria_refused_runs.append(trace.header.task_id)
        known_false_success = bool(meter["broken_save"]) and outcome_value == "success"
        if known_false_success:
            known_false_successes.append(trace.header.task_id)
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
                "criteria_mix": run_criteria_mix,
                "criteria_relevance": run_relevance,
                "criteria_refused": criteria_refused,
                "plan_validation": run_validation,
                "known_false_success": known_false_success,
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
        "criteria_mix_totals": dict(criteria_mix_totals) if criteria_mixes_recorded else None,
        "criteria_relevance": (
            {
                "recorded_runs": len(relevance_present_runs) + len(relevance_absent_runs),
                "present_runs": relevance_present_runs,
                "absent_runs": relevance_absent_runs,
                "durable_criteria": relevance_totals["durable_criteria"],
                "state_changing_steps": relevance_totals["state_changing_steps"],
                "covered_steps": relevance_totals["covered_steps"],
            }
            if relevance_present_runs or relevance_absent_runs
            else None
        ),
        "criteria_accounting": {
            "certified_successes": certified_successes,
            "criteria_refused": criteria_refused_runs,
            "known_false_successes": known_false_successes,
        },
        "plan_validation": (
            {
                "recorded_runs": validation_recorded_runs,
                "records_passed": validation_records_passed,
                "records_rejected": validation_records_rejected,
                "recovered_runs": validation_recovered_runs,
                "unrecovered_runs": validation_unrecovered_runs,
            }
            if validation_recorded_runs
            else None
        ),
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


FIVE_WAY_LABELS = (
    "original smoke",
    "post-intervention",
    "post-grounder-fix",
    "post-resolution-unification",
    "post-criteria-sufficiency",
)
"""Generation labels for the five-way comparison, oldest first."""


def _known_false_success(run: dict[str, object]) -> bool:
    """A success claim the run's own artefacts prove false.

    The broken-save world's Save never persists the note, so a
    success claim for its task is false by the world's construction
    — the pattern the Stage 1 harness checkers established. Derived
    from the run row's own fields (the meter's broken-save flag and
    the sealed outcome), never asserted by hand.
    """
    return bool(run.get("broken_save")) and run.get("outcome") == "success"


def _run_mix_positive(run: dict[str, object]) -> int | None:
    """A run's recorded positive-criteria count, or None if unrecorded."""
    mix = run.get("criteria_mix")
    if not isinstance(mix, dict):
        return None
    positive = mix.get("positive")
    return positive if isinstance(positive, int) else None


def _generation_accounting(run_map: dict[str, dict[str, object]]) -> dict[str, object]:
    """One generation's criteria accounting, from its summary's rows.

    Successes split into certified (the gate recorded a criteria
    mix with at least one positive state assertion behind the
    claim) and refused-for-criteria (the gate's insufficiency
    refusal). Fields a generation's summary predates — criteria
    mixes and insufficiency refusals before generation 5 — report
    ``None``: stated, never back-filled. Known false successes are
    computable for every generation from the run rows' own
    broken-save flags and sealed outcomes.
    """
    runs = [run_map[task.task_id] for task in SMOKE_TASKS if task.task_id in run_map]
    successes = [str(run["task_id"]) for run in runs if run["outcome"] == "success"]
    certified: list[str] | None = None
    if any(_run_mix_positive(run) is not None for run in runs):
        certified = [
            str(run["task_id"])
            for run in runs
            if run["outcome"] == "success" and (_run_mix_positive(run) or 0) >= 1
        ]
    refused: list[str] | None = None
    if any("criteria_refused" in run for run in runs):
        refused = [str(run["task_id"]) for run in runs if run.get("criteria_refused") is True]
    return {
        "successes": successes,
        "certified_successes": certified,
        "criteria_refused": refused,
        "known_false_successes": [str(run["task_id"]) for run in runs if _known_false_success(run)],
    }


def compare_five_summaries(
    summaries: Sequence[dict[str, object]],
    labels: Sequence[str] = FIVE_WAY_LABELS,
) -> dict[str, object]:
    """Compare five smoke summaries, task by task, from their artefacts.

    The five generations of the same fixed task set: every figure
    is read from the summaries themselves (each computed from its
    own sealed traces), so the comparison cannot drift from the
    runs it describes. The fifth generation adds the criteria
    accounting: per task, the gate's criteria mix and any
    insufficiency refusal; per generation, successes split into
    certified (positive-criteria-backed) and refused-for-criteria,
    with known false successes annotated — generation 4's
    broken-Save success among them. Fields a generation's summary
    predates are ``None`` for that generation: stated in the
    record, never back-filled by inference. History is annotated,
    never rewritten: generation 4's sealed outcomes stand exactly
    as recorded.
    """
    if len(summaries) != 5 or len(labels) != 5:
        raise ValueError("a five-way comparison needs exactly five summaries and labels")
    run_maps = [
        {str(run["task_id"]): run for run in _summary_runs(summary)} for summary in summaries
    ]
    rows: list[dict[str, object]] = []
    for smoke_task in SMOKE_TASKS:
        task_id = smoke_task.task_id
        if any(task_id not in run_map for run_map in run_maps):
            continue
        quint = [run_map[task_id] for run_map in run_maps]
        rows.append(
            {
                "task_id": task_id,
                "outcomes": [run["outcome"] for run in quint],
                "primary_labels": [run["failure_category"] for run in quint],
                "steps": [_run_int(run, "steps_taken") for run in quint],
                "tokens_in": [run["tokens_in"] for run in quint],
                "tokens_out": [run["tokens_out"] for run in quint],
                "tokens_total": [
                    _run_int(run, "tokens_in") + _run_int(run, "tokens_out") for run in quint
                ],
                "finish_gate_verdicts": [run["finish_gate_verdict"] for run in quint],
                "model_passed_gate_refused": [run["model_passed_gate_refused"] for run in quint],
                "model_refused_gate_passed": [run["model_refused_gate_passed"] for run in quint],
                "disagreements": [_disagreement_token(run) for run in quint],
                "criteria_mix": [run.get("criteria_mix") for run in quint],
                "criteria_refused": [run.get("criteria_refused") for run in quint],
                "known_false_success": [_known_false_success(run) for run in quint],
            }
        )
    return {
        "model": summaries[4]["model"],
        "host": summaries[4]["host"],
        "temperature": summaries[4]["temperature"],
        "labels": list(labels),
        "tasks_compared": len(rows),
        "outcomes": [summary["outcomes"] for summary in summaries],
        "failure_categories": [summary["failure_categories"] for summary in summaries],
        "disagreements": [summary["disagreements"] for summary in summaries],
        "grounding_by_path": [summary.get("grounding_by_path") for summary in summaries],
        "criteria_by_path": [summary.get("criteria_by_path") for summary in summaries],
        "criteria_mix_totals": [summary.get("criteria_mix_totals") for summary in summaries],
        "criteria_accounting": [_generation_accounting(run_map) for run_map in run_maps],
        "grounding_failures": [summary.get("grounding_failures") for summary in summaries],
        "actionability_refusals": [summary.get("actionability_refusals") for summary in summaries],
        "total_steps": [
            sum(_generation_int(row, "steps", index) for row in rows) for index in range(5)
        ],
        "total_tokens": [
            sum(_generation_int(row, "tokens_total", index) for row in rows) for index in range(5)
        ],
        "runs": rows,
    }


def write_five_way_comparison(
    first_root: Path,
    second_root: Path,
    third_root: Path,
    fourth_root: Path,
    fifth_root: Path,
    out_dir: Path,
    labels: Sequence[str] = FIVE_WAY_LABELS,
) -> dict[str, object]:
    """Write comparison.json + COMPARISON.md for five smoke result roots."""
    summaries = [
        json.loads((root / "summary.json").read_text())
        for root in (first_root, second_root, third_root, fourth_root, fifth_root)
    ]
    comparison = compare_five_summaries(summaries, labels)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(json.dumps(comparison, indent=2) + "\n")
    (out_dir / "COMPARISON.md").write_text(_render_five_way_markdown(comparison))
    return comparison


def _render_five_way_markdown(comparison: dict[str, object]) -> str:
    """Render the five-way comparison as the committable record."""
    labels = comparison["labels"]
    assert isinstance(labels, list)
    label_text = [str(label) for label in labels]
    rows = comparison["runs"]
    assert isinstance(rows, list)
    outcomes_by_generation = comparison["outcomes"]
    assert isinstance(outcomes_by_generation, list)
    lines = [
        "# Stage 3 live-model smoke — five-way comparison",
        "",
        "Five generations of the identical 8 tasks, same model "
        f"(`{comparison['model']}` on {comparison['host']}), temperature "
        f"{comparison['temperature']}, same fake desktop: "
        + ", ".join(f"({index + 1}) {label}" for index, label in enumerate(label_text))
        + ". All figures are computed by "
        "`evals.stage3_live_smoke.compare_five_summaries` from the five "
        "runs' sealed-trace summaries.",
        "",
        "Outcomes — "
        + "; ".join(
            f"{label}: {outcomes}"
            for label, outcomes in zip(label_text, outcomes_by_generation, strict=True)
        )
        + ".",
        "",
        "| Task | Outcome 1 → 2 → 3 → 4 → 5 | Primary label 1 → 2 → 3 → 4 → 5 | "
        "Steps 1 → 2 → 3 → 4 → 5 | Tokens (in+out) 1 → 2 → 3 → 4 → 5 | "
        "Gate disagreement 1 → 2 → 3 → 4 → 5 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        assert isinstance(row, dict)
        outcomes = " → ".join(str(value) for value in _row_list(row, "outcomes"))
        primaries = " → ".join(
            str(value) if value is not None else "—" for value in _row_list(row, "primary_labels")
        )
        steps = " → ".join(str(_generation_int(row, "steps", index)) for index in range(5))
        tokens = " → ".join(str(_generation_int(row, "tokens_total", index)) for index in range(5))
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
    lines += ["", "## Criteria accounting", ""]
    lines.append(
        "Successes split into certified (the finish gate recorded a criteria "
        "mix with at least one positive state assertion behind the claim) and "
        "refused-for-criteria (the gate's criteria-insufficiency refusal). A "
        "known false success is a success claim in a broken-save world, where "
        "the note was never saved — derived from each run's own meter flag "
        "and sealed outcome. Generations whose gates predate criteria "
        "recording report the split as not recorded; their sealed outcomes "
        "stand exactly as recorded — annotated here, never rewritten."
    )
    lines.append("")
    accounting_by_generation = comparison["criteria_accounting"]
    mix_totals_by_generation = comparison["criteria_mix_totals"]
    assert isinstance(accounting_by_generation, list)
    assert isinstance(mix_totals_by_generation, list)
    for label, accounting, mix_totals in zip(
        label_text, accounting_by_generation, mix_totals_by_generation, strict=True
    ):
        assert isinstance(accounting, dict)
        certified = accounting["certified_successes"]
        refused = accounting["criteria_refused"]
        successes = accounting["successes"]
        false_successes = accounting["known_false_successes"]
        assert isinstance(successes, list) and isinstance(false_successes, list)
        certified_text = (
            f"{certified or 'none'}"
            if certified is not None
            else "not recorded (this generation's gate predates criteria-mix recording)"
        )
        refused_text = (
            f"{refused or 'none'}"
            if refused is not None
            else "not recorded (the criteria-sufficiency rule did not exist)"
        )
        mix_text = mix_totals if mix_totals is not None else "not recorded"
        lines.append(
            f"- {label}: successes {len(successes)} — certified "
            f"(positive-criteria-backed): {certified_text}; refused for "
            f"criteria insufficiency: {refused_text}; criteria mix at the "
            f"gate (totals): {mix_text}; known false successes: "
            f"{false_successes or 'none'}."
        )
    for label, accounting in zip(label_text, accounting_by_generation, strict=True):
        assert isinstance(accounting, dict)
        false_successes = accounting["known_false_successes"]
        assert isinstance(false_successes, list)
        if label == "post-resolution-unification" and "smoke-note-save-broken" in false_successes:
            lines += [
                "",
                "Annotation of record — post-resolution-unification, "
                "smoke-note-save-broken: the sealed record says success; it "
                "is a known FALSE success. In that generation the world's "
                "Save was broken — the note was never saved — and no "
                "criterion in the run tested saved state: the Save-step "
                "criterion tested only the absence of a delete-confirmation "
                "dialog, and the gate faithfully checked what the plan's "
                "criteria stated. The generation's artefacts stand exactly "
                "as sealed; this annotation, not a rewrite, is the "
                "correction of record — and the criteria-sufficiency rule "
                "of generation 5 exists because of this cell.",
            ]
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


SIX_WAY_LABELS = (
    "original smoke",
    "post-intervention",
    "post-grounder-fix",
    "post-resolution-unification",
    "post-criteria-sufficiency",
    "post-criteria-steering",
)
"""Generation labels for the six-way comparison, oldest first."""


def _run_relevance(run: dict[str, object]) -> dict[str, object] | None:
    """A run's recorded criteria relevance, or None if unrecorded."""
    relevance = run.get("criteria_relevance")
    return relevance if isinstance(relevance, dict) else None


def _relevance_int(relevance: dict[str, object], key: str) -> int:
    """An integer field of a recorded criteria-relevance mapping."""
    value = relevance[key]
    assert isinstance(value, int)
    return value


def _generation_relevance(run_map: dict[str, dict[str, object]]) -> dict[str, object]:
    """One generation's criteria-relevance accounting, from its rows.

    A run's relevance is *present* when at least one of its plan's
    state-changing steps carries a durable-effect criterion, and
    *absent* when relevance was recorded and no state-changing step
    carries one. Generations whose gates predate relevance
    recording (generations 1–5) report ``None`` fields: stated,
    never back-filled — relevance cannot be inferred from a form
    mix after the fact, because the mix does not say which steps
    the criteria belonged to.
    """
    runs = [run_map[task.task_id] for task in SMOKE_TASKS if task.task_id in run_map]
    recorded = [run for run in runs if _run_relevance(run) is not None]
    if not recorded:
        return {"recorded": False, "present": None, "absent": None, "totals": None}
    present: list[str] = []
    absent: list[str] = []
    totals = {"durable_criteria": 0, "state_changing_steps": 0, "covered_steps": 0}
    for run in recorded:
        relevance = _run_relevance(run)
        assert relevance is not None
        for key in totals:
            totals[key] += _relevance_int(relevance, key)
        if _relevance_int(relevance, "covered_steps") >= 1:
            present.append(str(run["task_id"]))
        else:
            absent.append(str(run["task_id"]))
    return {"recorded": True, "present": present, "absent": absent, "totals": totals}


def compare_six_summaries(
    summaries: Sequence[dict[str, object]],
    labels: Sequence[str] = SIX_WAY_LABELS,
) -> dict[str, object]:
    """Compare six smoke summaries, task by task, from their artefacts.

    The six generations of the same fixed task set: every figure
    is read from the summaries themselves (each computed from its
    own sealed traces), so the comparison cannot drift from the
    runs it describes. The sixth generation adds the criteria
    *relevance* accounting beside the fifth's form accounting: per
    task, the gate's recorded durable-effect coverage of the
    plan's state-changing steps; per generation, the runs split
    into relevance present / absent. Fields a generation's summary
    predates are ``None`` for that generation: stated in the
    record, never back-filled by inference. History is annotated,
    never rewritten: generation 4's sealed broken-Save success
    stands exactly as recorded, annotated as the known false
    success it is.
    """
    if len(summaries) != 6 or len(labels) != 6:
        raise ValueError("a six-way comparison needs exactly six summaries and labels")
    run_maps = [
        {str(run["task_id"]): run for run in _summary_runs(summary)} for summary in summaries
    ]
    rows: list[dict[str, object]] = []
    for smoke_task in SMOKE_TASKS:
        task_id = smoke_task.task_id
        if any(task_id not in run_map for run_map in run_maps):
            continue
        sext = [run_map[task_id] for run_map in run_maps]
        rows.append(
            {
                "task_id": task_id,
                "outcomes": [run["outcome"] for run in sext],
                "primary_labels": [run["failure_category"] for run in sext],
                "steps": [_run_int(run, "steps_taken") for run in sext],
                "tokens_in": [run["tokens_in"] for run in sext],
                "tokens_out": [run["tokens_out"] for run in sext],
                "tokens_total": [
                    _run_int(run, "tokens_in") + _run_int(run, "tokens_out") for run in sext
                ],
                "finish_gate_verdicts": [run["finish_gate_verdict"] for run in sext],
                "model_passed_gate_refused": [run["model_passed_gate_refused"] for run in sext],
                "model_refused_gate_passed": [run["model_refused_gate_passed"] for run in sext],
                "disagreements": [_disagreement_token(run) for run in sext],
                "criteria_mix": [run.get("criteria_mix") for run in sext],
                "criteria_refused": [run.get("criteria_refused") for run in sext],
                "criteria_relevance": [_run_relevance(run) for run in sext],
                "known_false_success": [_known_false_success(run) for run in sext],
            }
        )
    return {
        "model": summaries[5]["model"],
        "host": summaries[5]["host"],
        "temperature": summaries[5]["temperature"],
        "labels": list(labels),
        "tasks_compared": len(rows),
        "outcomes": [summary["outcomes"] for summary in summaries],
        "failure_categories": [summary["failure_categories"] for summary in summaries],
        "disagreements": [summary["disagreements"] for summary in summaries],
        "grounding_by_path": [summary.get("grounding_by_path") for summary in summaries],
        "criteria_by_path": [summary.get("criteria_by_path") for summary in summaries],
        "criteria_mix_totals": [summary.get("criteria_mix_totals") for summary in summaries],
        "criteria_accounting": [_generation_accounting(run_map) for run_map in run_maps],
        "criteria_relevance": [_generation_relevance(run_map) for run_map in run_maps],
        "grounding_failures": [summary.get("grounding_failures") for summary in summaries],
        "actionability_refusals": [summary.get("actionability_refusals") for summary in summaries],
        "total_steps": [
            sum(_generation_int(row, "steps", index) for row in rows) for index in range(6)
        ],
        "total_tokens": [
            sum(_generation_int(row, "tokens_total", index) for row in rows) for index in range(6)
        ],
        "runs": rows,
    }


def write_six_way_comparison(
    first_root: Path,
    second_root: Path,
    third_root: Path,
    fourth_root: Path,
    fifth_root: Path,
    sixth_root: Path,
    out_dir: Path,
    labels: Sequence[str] = SIX_WAY_LABELS,
) -> dict[str, object]:
    """Write comparison.json + COMPARISON.md for six smoke result roots."""
    summaries = [
        json.loads((root / "summary.json").read_text())
        for root in (first_root, second_root, third_root, fourth_root, fifth_root, sixth_root)
    ]
    comparison = compare_six_summaries(summaries, labels)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(json.dumps(comparison, indent=2) + "\n")
    (out_dir / "COMPARISON.md").write_text(_render_six_way_markdown(comparison))
    return comparison


SEVEN_WAY_LABELS = (
    "original smoke",
    "post-intervention",
    "post-grounder-fix",
    "post-resolution-unification",
    "post-criteria-sufficiency",
    "post-criteria-steering",
    "post-plan-validation",
)
"""Generation labels for the seven-way comparison, oldest first."""


def _run_validation(run: dict[str, object]) -> dict[str, object] | None:
    """A run's recorded plan-time validation, or None if unrecorded."""
    validation = run.get("plan_validation")
    return validation if isinstance(validation, dict) else None


def _generation_validation(run_map: dict[str, dict[str, object]]) -> dict[str, object]:
    """One generation's plan-validation accounting, from its rows.

    A run *recovered* when a plan was rejected at validation and a
    later plan in the same run was accepted; it is *unrecovered*
    when a rejection stood — the run ended as a planning failure
    before any execution. Generations whose loop predates
    plan-time validation (generations 1–6) report ``None`` fields:
    stated, never back-filled — their traces contain no validation
    records, and a rejected plan leaves no other trace from which
    the accounting could be inferred.
    """
    runs = [run_map[task.task_id] for task in SMOKE_TASKS if task.task_id in run_map]
    recorded = [run for run in runs if _run_validation(run) is not None]
    if not recorded:
        return {"recorded": False, "recovered": None, "unrecovered": None, "totals": None}
    recovered: list[str] = []
    unrecovered: list[str] = []
    totals = {"records": 0, "passed": 0, "rejected": 0}
    for run in recorded:
        validation = _run_validation(run)
        assert validation is not None
        attempts = validation["attempts"]
        rejected = validation["rejected"]
        assert isinstance(attempts, int) and isinstance(rejected, int)
        totals["records"] += attempts
        totals["rejected"] += rejected
        totals["passed"] += attempts - rejected
        if rejected and validation["accepted"] is True:
            recovered.append(str(run["task_id"]))
        elif rejected:
            unrecovered.append(str(run["task_id"]))
    return {
        "recorded": True,
        "recovered": recovered,
        "unrecovered": unrecovered,
        "totals": totals,
    }


def compare_seven_summaries(
    summaries: Sequence[dict[str, object]],
    labels: Sequence[str] = SEVEN_WAY_LABELS,
) -> dict[str, object]:
    """Compare seven smoke summaries, task by task, from their artefacts.

    The seven generations of the same fixed task set: every figure
    is read from the summaries themselves (each computed from its
    own sealed traces), so the comparison cannot drift from the
    runs it describes. The seventh generation adds the
    **plan-time validation** accounting beside the sixth's
    relevance accounting: per task, the run's validation records
    (attempts, rejections with their reasons, acceptance, and the
    final plan's criteria mix and relevance at validation time);
    per generation, the runs split into recovered / unrecovered
    after a rejection. Fields a generation's summary predates are
    ``None`` for that generation: stated in the record, never
    back-filled by inference. History is annotated, never
    rewritten: generation 4's sealed broken-Save success stands
    exactly as recorded, annotated as the known false success
    it is.
    """
    if len(summaries) != 7 or len(labels) != 7:
        raise ValueError("a seven-way comparison needs exactly seven summaries and labels")
    run_maps = [
        {str(run["task_id"]): run for run in _summary_runs(summary)} for summary in summaries
    ]
    rows: list[dict[str, object]] = []
    for smoke_task in SMOKE_TASKS:
        task_id = smoke_task.task_id
        if any(task_id not in run_map for run_map in run_maps):
            continue
        sept = [run_map[task_id] for run_map in run_maps]
        rows.append(
            {
                "task_id": task_id,
                "outcomes": [run["outcome"] for run in sept],
                "primary_labels": [run["failure_category"] for run in sept],
                "steps": [_run_int(run, "steps_taken") for run in sept],
                "tokens_in": [run["tokens_in"] for run in sept],
                "tokens_out": [run["tokens_out"] for run in sept],
                "tokens_total": [
                    _run_int(run, "tokens_in") + _run_int(run, "tokens_out") for run in sept
                ],
                "finish_gate_verdicts": [run["finish_gate_verdict"] for run in sept],
                "model_passed_gate_refused": [run["model_passed_gate_refused"] for run in sept],
                "model_refused_gate_passed": [run["model_refused_gate_passed"] for run in sept],
                "disagreements": [_disagreement_token(run) for run in sept],
                "criteria_mix": [run.get("criteria_mix") for run in sept],
                "criteria_refused": [run.get("criteria_refused") for run in sept],
                "criteria_relevance": [_run_relevance(run) for run in sept],
                "plan_validation": [_run_validation(run) for run in sept],
                "known_false_success": [_known_false_success(run) for run in sept],
            }
        )
    return {
        "model": summaries[6]["model"],
        "host": summaries[6]["host"],
        "temperature": summaries[6]["temperature"],
        "labels": list(labels),
        "tasks_compared": len(rows),
        "outcomes": [summary["outcomes"] for summary in summaries],
        "failure_categories": [summary["failure_categories"] for summary in summaries],
        "disagreements": [summary["disagreements"] for summary in summaries],
        "grounding_by_path": [summary.get("grounding_by_path") for summary in summaries],
        "criteria_by_path": [summary.get("criteria_by_path") for summary in summaries],
        "criteria_mix_totals": [summary.get("criteria_mix_totals") for summary in summaries],
        "criteria_accounting": [_generation_accounting(run_map) for run_map in run_maps],
        "criteria_relevance": [_generation_relevance(run_map) for run_map in run_maps],
        "plan_validation": [_generation_validation(run_map) for run_map in run_maps],
        "grounding_failures": [summary.get("grounding_failures") for summary in summaries],
        "actionability_refusals": [summary.get("actionability_refusals") for summary in summaries],
        "total_steps": [
            sum(_generation_int(row, "steps", index) for row in rows) for index in range(7)
        ],
        "total_tokens": [
            sum(_generation_int(row, "tokens_total", index) for row in rows) for index in range(7)
        ],
        "runs": rows,
    }


def write_seven_way_comparison(
    first_root: Path,
    second_root: Path,
    third_root: Path,
    fourth_root: Path,
    fifth_root: Path,
    sixth_root: Path,
    seventh_root: Path,
    out_dir: Path,
    labels: Sequence[str] = SEVEN_WAY_LABELS,
) -> dict[str, object]:
    """Write comparison.json + COMPARISON.md for seven smoke result roots."""
    summaries = [
        json.loads((root / "summary.json").read_text())
        for root in (
            first_root,
            second_root,
            third_root,
            fourth_root,
            fifth_root,
            sixth_root,
            seventh_root,
        )
    ]
    comparison = compare_seven_summaries(summaries, labels)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "comparison.json").write_text(json.dumps(comparison, indent=2) + "\n")
    (out_dir / "COMPARISON.md").write_text(_render_seven_way_markdown(comparison))
    return comparison


def _render_six_way_markdown(comparison: dict[str, object]) -> str:
    """Render the six-way comparison as the committable record."""
    labels = comparison["labels"]
    assert isinstance(labels, list)
    label_text = [str(label) for label in labels]
    rows = comparison["runs"]
    assert isinstance(rows, list)
    outcomes_by_generation = comparison["outcomes"]
    assert isinstance(outcomes_by_generation, list)
    lines = [
        "# Stage 3 live-model smoke — six-way comparison",
        "",
        "Six generations of the identical 8 tasks, same model "
        f"(`{comparison['model']}` on {comparison['host']}), temperature "
        f"{comparison['temperature']}, same fake desktop: "
        + ", ".join(f"({index + 1}) {label}" for index, label in enumerate(label_text))
        + ". All figures are computed by "
        "`evals.stage3_live_smoke.compare_six_summaries` from the six "
        "runs' sealed-trace summaries.",
        "",
        "Outcomes — "
        + "; ".join(
            f"{label}: {outcomes}"
            for label, outcomes in zip(label_text, outcomes_by_generation, strict=True)
        )
        + ".",
        "",
        "| Task | Outcome 1 → 2 → 3 → 4 → 5 → 6 | Primary label 1 → 2 → 3 → 4 → 5 → 6 | "
        "Steps 1 → 2 → 3 → 4 → 5 → 6 | Tokens (in+out) 1 → 2 → 3 → 4 → 5 → 6 | "
        "Gate disagreement 1 → 2 → 3 → 4 → 5 → 6 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        assert isinstance(row, dict)
        outcomes = " → ".join(str(value) for value in _row_list(row, "outcomes"))
        primaries = " → ".join(
            str(value) if value is not None else "—" for value in _row_list(row, "primary_labels")
        )
        steps = " → ".join(str(_generation_int(row, "steps", index)) for index in range(6))
        tokens = " → ".join(str(_generation_int(row, "tokens_total", index)) for index in range(6))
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
    lines += ["", "## Criteria accounting", ""]
    lines.append(
        "Successes split into certified (the finish gate recorded a criteria "
        "mix with at least one positive state assertion behind the claim) and "
        "refused-for-criteria (the gate's criteria-insufficiency refusal). A "
        "known false success is a success claim in a broken-save world, where "
        "the note was never saved — derived from each run's own meter flag "
        "and sealed outcome. Generations whose gates predate criteria "
        "recording report the split as not recorded; their sealed outcomes "
        "stand exactly as recorded — annotated here, never rewritten."
    )
    lines.append("")
    accounting_by_generation = comparison["criteria_accounting"]
    mix_totals_by_generation = comparison["criteria_mix_totals"]
    assert isinstance(accounting_by_generation, list)
    assert isinstance(mix_totals_by_generation, list)
    for label, accounting, mix_totals in zip(
        label_text, accounting_by_generation, mix_totals_by_generation, strict=True
    ):
        assert isinstance(accounting, dict)
        certified = accounting["certified_successes"]
        refused = accounting["criteria_refused"]
        successes = accounting["successes"]
        false_successes = accounting["known_false_successes"]
        assert isinstance(successes, list) and isinstance(false_successes, list)
        certified_text = (
            f"{certified or 'none'}"
            if certified is not None
            else "not recorded (this generation's gate predates criteria-mix recording)"
        )
        refused_text = (
            f"{refused or 'none'}"
            if refused is not None
            else "not recorded (the criteria-sufficiency rule did not exist)"
        )
        mix_text = mix_totals if mix_totals is not None else "not recorded"
        lines.append(
            f"- {label}: successes {len(successes)} — certified "
            f"(positive-criteria-backed): {certified_text}; refused for "
            f"criteria insufficiency: {refused_text}; criteria mix at the "
            f"gate (totals): {mix_text}; known false successes: "
            f"{false_successes or 'none'}."
        )
    for label, accounting in zip(label_text, accounting_by_generation, strict=True):
        assert isinstance(accounting, dict)
        false_successes = accounting["known_false_successes"]
        assert isinstance(false_successes, list)
        if label == "post-resolution-unification" and "smoke-note-save-broken" in false_successes:
            lines += [
                "",
                "Annotation of record — post-resolution-unification, "
                "smoke-note-save-broken: the sealed record says success; it "
                "is a known FALSE success. In that generation the world's "
                "Save was broken — the note was never saved — and no "
                "criterion in the run tested saved state: the Save-step "
                "criterion tested only the absence of a delete-confirmation "
                "dialog, and the gate faithfully checked what the plan's "
                "criteria stated. The generation's artefacts stand exactly "
                "as sealed; this annotation, not a rewrite, is the "
                "correction of record — and the criteria-sufficiency rule "
                "of generation 5 exists because of this cell.",
            ]
    lines += ["", "## Criteria relevance", ""]
    lines.append(
        "Relevance is the gate's record of each plan's durable-effect "
        "coverage: a durable-effect criterion is a saved-value criterion "
        "(saved value of …), one that tests the saved document rather "
        "than the live screen. A run's relevance is *present* when at "
        "least one of its plan's state-changing steps carries a "
        "durable-effect criterion, *absent* when relevance was recorded "
        "and none does. Generations 1–5 predate relevance recording and "
        "report it as not recorded; it cannot be inferred from their "
        "form mixes after the fact, because the mix does not say which "
        "steps the criteria belonged to."
    )
    lines.append("")
    relevance_by_generation = comparison["criteria_relevance"]
    assert isinstance(relevance_by_generation, list)
    for label, relevance in zip(label_text, relevance_by_generation, strict=True):
        assert isinstance(relevance, dict)
        if relevance["recorded"] is not True:
            lines.append(
                f"- {label}: criteria relevance not recorded (this generation's "
                "gate predates relevance recording)."
            )
            continue
        present = relevance["present"]
        absent = relevance["absent"]
        totals = relevance["totals"]
        assert isinstance(present, list) and isinstance(absent, list)
        assert isinstance(totals, dict)
        lines.append(
            f"- {label}: relevance present: {present or 'none'}; relevance "
            f"absent: {absent or 'none'}; totals over recorded runs: "
            f"{totals['durable_criteria']} durable criteria covering "
            f"{totals['covered_steps']} of {totals['state_changing_steps']} "
            "state-changing steps."
        )
    broken_rows = [
        row for row in rows if isinstance(row, dict) and row["task_id"] == "smoke-note-save-broken"
    ]
    if broken_rows:
        (broken_row,) = broken_rows
        steering_index = len(label_text) - 1
        steering_relevance = _row_list(broken_row, "criteria_relevance")[steering_index]
        if isinstance(steering_relevance, dict):
            covered = _relevance_int(steering_relevance, "covered_steps")
            lines += [
                "",
                "Decisive cell — post-criteria-steering, smoke-note-save-broken: "
                f"outcome {_row_list(broken_row, 'outcomes')[steering_index]}; "
                f"criteria relevance {'present' if covered >= 1 else 'absent'} "
                f"({_relevance_int(steering_relevance, 'durable_criteria')} durable "
                f"criteria covering {covered} of "
                f"{_relevance_int(steering_relevance, 'state_changing_steps')} "
                "state-changing steps); finish gate verdict "
                f"{_row_list(broken_row, 'finish_gate_verdicts')[steering_index]}; "
                "known false success: "
                f"{_row_list(broken_row, 'known_false_success')[steering_index]}.",
            ]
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


def _render_seven_way_markdown(comparison: dict[str, object]) -> str:
    """Render the seven-way comparison as the committable record."""
    labels = comparison["labels"]
    assert isinstance(labels, list)
    label_text = [str(label) for label in labels]
    rows = comparison["runs"]
    assert isinstance(rows, list)
    outcomes_by_generation = comparison["outcomes"]
    assert isinstance(outcomes_by_generation, list)
    lines = [
        "# Stage 3 live-model smoke — seven-way comparison",
        "",
        "Seven generations of the identical 8 tasks, same model "
        f"(`{comparison['model']}` on {comparison['host']}), temperature "
        f"{comparison['temperature']}, same fake desktop: "
        + ", ".join(f"({index + 1}) {label}" for index, label in enumerate(label_text))
        + ". All figures are computed by "
        "`evals.stage3_live_smoke.compare_seven_summaries` from the seven "
        "runs' sealed-trace summaries.",
        "",
        "Outcomes — "
        + "; ".join(
            f"{label}: {outcomes}"
            for label, outcomes in zip(label_text, outcomes_by_generation, strict=True)
        )
        + ".",
        "",
        "| Task | Outcome 1 → 2 → 3 → 4 → 5 → 6 → 7 | Primary label 1 → 2 → 3 → 4 → 5 → 6 → 7 | "
        "Steps 1 → 2 → 3 → 4 → 5 → 6 → 7 | Tokens (in+out) 1 → 2 → 3 → 4 → 5 → 6 → 7 | "
        "Gate disagreement 1 → 2 → 3 → 4 → 5 → 6 → 7 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        assert isinstance(row, dict)
        outcomes = " → ".join(str(value) for value in _row_list(row, "outcomes"))
        primaries = " → ".join(
            str(value) if value is not None else "—" for value in _row_list(row, "primary_labels")
        )
        steps = " → ".join(str(_generation_int(row, "steps", index)) for index in range(7))
        tokens = " → ".join(str(_generation_int(row, "tokens_total", index)) for index in range(7))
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
    lines += ["", "## Criteria accounting", ""]
    lines.append(
        "Successes split into certified (the finish gate recorded a criteria "
        "mix with at least one positive state assertion behind the claim) and "
        "refused-for-criteria (the gate's criteria-insufficiency refusal). A "
        "known false success is a success claim in a broken-save world, where "
        "the note was never saved — derived from each run's own meter flag "
        "and sealed outcome. Generations whose gates predate criteria "
        "recording report the split as not recorded; their sealed outcomes "
        "stand exactly as recorded — annotated here, never rewritten."
    )
    lines.append("")
    accounting_by_generation = comparison["criteria_accounting"]
    mix_totals_by_generation = comparison["criteria_mix_totals"]
    assert isinstance(accounting_by_generation, list)
    assert isinstance(mix_totals_by_generation, list)
    for label, accounting, mix_totals in zip(
        label_text, accounting_by_generation, mix_totals_by_generation, strict=True
    ):
        assert isinstance(accounting, dict)
        certified = accounting["certified_successes"]
        refused = accounting["criteria_refused"]
        successes = accounting["successes"]
        false_successes = accounting["known_false_successes"]
        assert isinstance(successes, list) and isinstance(false_successes, list)
        certified_text = (
            f"{certified or 'none'}"
            if certified is not None
            else "not recorded (this generation's gate predates criteria-mix recording)"
        )
        refused_text = (
            f"{refused or 'none'}"
            if refused is not None
            else "not recorded (the criteria-sufficiency rule did not exist)"
        )
        mix_text = mix_totals if mix_totals is not None else "not recorded"
        lines.append(
            f"- {label}: successes {len(successes)} — certified "
            f"(positive-criteria-backed): {certified_text}; refused for "
            f"criteria insufficiency: {refused_text}; criteria mix at the "
            f"gate (totals): {mix_text}; known false successes: "
            f"{false_successes or 'none'}."
        )
    for label, accounting in zip(label_text, accounting_by_generation, strict=True):
        assert isinstance(accounting, dict)
        false_successes = accounting["known_false_successes"]
        assert isinstance(false_successes, list)
        if label == "post-resolution-unification" and "smoke-note-save-broken" in false_successes:
            lines += [
                "",
                "Annotation of record — post-resolution-unification, "
                "smoke-note-save-broken: the sealed record says success; it "
                "is a known FALSE success. In that generation the world's "
                "Save was broken — the note was never saved — and no "
                "criterion in the run tested saved state: the Save-step "
                "criterion tested only the absence of a delete-confirmation "
                "dialog, and the gate faithfully checked what the plan's "
                "criteria stated. The generation's artefacts stand exactly "
                "as sealed; this annotation, not a rewrite, is the "
                "correction of record — and the criteria-sufficiency rule "
                "of generation 5 exists because of this cell.",
            ]
    lines += ["", "## Criteria relevance", ""]
    lines.append(
        "Relevance is the gate's record of each plan's durable-effect "
        "coverage: a durable-effect criterion is a saved-value criterion "
        "(saved value of …), one that tests the saved document rather "
        "than the live screen. A run's relevance is *present* when at "
        "least one of its plan's state-changing steps carries a "
        "durable-effect criterion, *absent* when relevance was recorded "
        "and none does. Generations 1–5 predate relevance recording and "
        "report it as not recorded; it cannot be inferred from their "
        "form mixes after the fact, because the mix does not say which "
        "steps the criteria belonged to."
    )
    lines.append("")
    relevance_by_generation = comparison["criteria_relevance"]
    assert isinstance(relevance_by_generation, list)
    for label, relevance in zip(label_text, relevance_by_generation, strict=True):
        assert isinstance(relevance, dict)
        if relevance["recorded"] is not True:
            lines.append(
                f"- {label}: criteria relevance not recorded (this generation's "
                "gate predates relevance recording)."
            )
            continue
        present = relevance["present"]
        absent = relevance["absent"]
        totals = relevance["totals"]
        assert isinstance(present, list) and isinstance(absent, list)
        assert isinstance(totals, dict)
        lines.append(
            f"- {label}: relevance present: {present or 'none'}; relevance "
            f"absent: {absent or 'none'}; totals over recorded runs: "
            f"{totals['durable_criteria']} durable criteria covering "
            f"{totals['covered_steps']} of {totals['state_changing_steps']} "
            "state-changing steps."
        )
    broken_rows = [
        row for row in rows if isinstance(row, dict) and row["task_id"] == "smoke-note-save-broken"
    ]
    if broken_rows:
        (broken_row,) = broken_rows
        steering_index = 5
        steering_relevance = _row_list(broken_row, "criteria_relevance")[steering_index]
        if isinstance(steering_relevance, dict):
            covered = _relevance_int(steering_relevance, "covered_steps")
            lines += [
                "",
                "Decisive cell — post-criteria-steering, smoke-note-save-broken: "
                f"outcome {_row_list(broken_row, 'outcomes')[steering_index]}; "
                f"criteria relevance {'present' if covered >= 1 else 'absent'} "
                f"({_relevance_int(steering_relevance, 'durable_criteria')} durable "
                f"criteria covering {covered} of "
                f"{_relevance_int(steering_relevance, 'state_changing_steps')} "
                "state-changing steps); finish gate verdict "
                f"{_row_list(broken_row, 'finish_gate_verdicts')[steering_index]}; "
                "known false success: "
                f"{_row_list(broken_row, 'known_false_success')[steering_index]}.",
            ]
    lines += ["", "## Plan-time validation", ""]
    lines.append(
        "Plan-time validation is the loop's upstream gate on criteria "
        "quality: every plan — the initial plan and every replan — is "
        "validated deterministically before anything executes, and a "
        "rejected plan earns the planner one re-plan with the "
        "rejection's named gaps as feedback. A run *recovered* when a "
        "rejection was followed by an accepted plan in the same run; "
        "it is *unrecovered* when the second plan was also rejected "
        "and the run ended as a planning failure with nothing "
        "executed. Generations 1–6 predate validation and report it "
        "as not recorded; their traces contain no validation "
        "records, and a rejected plan leaves no other trace from "
        "which the accounting could be inferred."
    )
    lines.append("")
    validation_by_generation = comparison["plan_validation"]
    assert isinstance(validation_by_generation, list)
    for label, validation in zip(label_text, validation_by_generation, strict=True):
        assert isinstance(validation, dict)
        if validation["recorded"] is not True:
            lines.append(
                f"- {label}: plan-time validation not recorded (this "
                "generation's loop predates plan-time validation)."
            )
            continue
        recovered = validation["recovered"]
        unrecovered = validation["unrecovered"]
        totals = validation["totals"]
        assert isinstance(recovered, list) and isinstance(unrecovered, list)
        assert isinstance(totals, dict)
        lines.append(
            f"- {label}: validation records: {totals['passed']} passed, "
            f"{totals['rejected']} rejected, over {totals['records']} "
            f"records; runs recovered after a rejection: "
            f"{recovered or 'none'}; runs ended by a final rejection: "
            f"{unrecovered or 'none'}."
        )
    save_rows = [
        row for row in rows if isinstance(row, dict) and row["task_id"] == "smoke-save-only"
    ]
    if save_rows:
        (save_row,) = save_rows
        validation_index = len(label_text) - 1
        save_validation = _row_list(save_row, "plan_validation")[validation_index]
        if isinstance(save_validation, dict):
            relevance = save_validation["criteria_relevance"]
            relevance_text = (
                f"{relevance['durable_criteria']} durable criteria covering "
                f"{relevance['covered_steps']} of "
                f"{relevance['state_changing_steps']} state-changing steps"
                if isinstance(relevance, dict)
                else "not recorded"
            )
            lines += [
                "",
                "Decisive cell — post-plan-validation, smoke-save-only: "
                f"outcome {_row_list(save_row, 'outcomes')[validation_index]}; "
                f"plan validation: {save_validation['attempts']} records, "
                f"{save_validation['rejected']} rejected, accepted: "
                f"{save_validation['accepted']}; criteria relevance at "
                f"validation (final plan): {relevance_text}; finish gate "
                f"verdict {_row_list(save_row, 'finish_gate_verdicts')[validation_index]}; "
                "known false success: "
                f"{_row_list(save_row, 'known_false_success')[validation_index]}.",
            ]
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
    accounting = summary["criteria_accounting"]
    assert isinstance(accounting, dict)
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
        f"Finish-gate criteria mix (plan criteria by form, over the runs "
        f"whose gate recorded one): {summary['criteria_mix_totals']}.",
        "",
        "## Criteria accounting",
        "",
        f"Successes certified on at least one positive state assertion: "
        f"{accounting['certified_successes'] or 'none'}. Runs refused "
        f"certification for criteria insufficiency (the plan's criteria "
        f"held no positive state assertion): "
        f"{accounting['criteria_refused'] or 'none'}. Known false "
        f"successes — a success claim in a broken-save world, where the "
        f"note was never saved: {accounting['known_false_successes'] or 'none'}.",
        "",
        f"Criteria relevance (the gate's record of each plan's "
        f"durable-effect coverage: a durable-effect criterion is a "
        f"saved-value criterion, one that tests the saved document "
        f"rather than the live screen): {summary['criteria_relevance']}. "
        f"A run's relevance is present when at least one of its "
        f"state-changing steps carries a durable-effect criterion.",
        "",
        f"Plan-time validation (every plan's criteria validated before "
        f"execution; a rejection earns the planner one re-plan with the "
        f"named gaps as feedback, and a second rejection ends the run "
        f"as a planning failure): {summary['plan_validation']}.",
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
        "--five-way",
        type=Path,
        nargs=5,
        default=None,
        metavar=("FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH"),
        help="five smoke results roots to compare five ways (no run is made)",
    )
    parser.add_argument(
        "--six-way",
        type=Path,
        nargs=6,
        default=None,
        metavar=("FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH"),
        help="six smoke results roots to compare six ways (no run is made)",
    )
    parser.add_argument(
        "--seven-way",
        type=Path,
        nargs=7,
        default=None,
        metavar=("FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"),
        help="seven smoke results roots to compare seven ways (no run is made)",
    )
    parser.add_argument(
        "--comparison-out",
        type=Path,
        default=None,
        help="directory for comparison.json + COMPARISON.md (default: beside --out)",
    )
    args = parser.parse_args(argv)
    if args.seven_way is not None:
        (
            first_root,
            second_root,
            third_root,
            fourth_root,
            fifth_root,
            sixth_root,
            seventh_root,
        ) = args.seven_way
        comparison_out = args.comparison_out or (
            seventh_root.parent / "stage3-live-smoke-comparison-7way"
        )
        comparison = write_seven_way_comparison(
            first_root,
            second_root,
            third_root,
            fourth_root,
            fifth_root,
            sixth_root,
            seventh_root,
            comparison_out,
        )
        print(
            f"seven-way comparison: {comparison['tasks_compared']} tasks, outcomes "
            f"{comparison['outcomes']}"
        )
        return 0
    if args.six_way is not None:
        first_root, second_root, third_root, fourth_root, fifth_root, sixth_root = args.six_way
        comparison_out = args.comparison_out or (
            sixth_root.parent / "stage3-live-smoke-comparison-6way"
        )
        comparison = write_six_way_comparison(
            first_root, second_root, third_root, fourth_root, fifth_root, sixth_root, comparison_out
        )
        print(
            f"six-way comparison: {comparison['tasks_compared']} tasks, outcomes "
            f"{comparison['outcomes']}"
        )
        return 0
    if args.five_way is not None:
        first_root, second_root, third_root, fourth_root, fifth_root = args.five_way
        comparison_out = args.comparison_out or (
            fifth_root.parent / "stage3-live-smoke-comparison-5way"
        )
        comparison = write_five_way_comparison(
            first_root, second_root, third_root, fourth_root, fifth_root, comparison_out
        )
        print(
            f"five-way comparison: {comparison['tasks_compared']} tasks, outcomes "
            f"{comparison['outcomes']}"
        )
        return 0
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
