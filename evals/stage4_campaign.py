"""The Stage 4b campaign: the real loop over the frozen Stage 4a suite.

Stage 4a froze a 40-task suite and proved its checkers; this driver
runs the DeskPilot loop — planner and step verifier driven by
``qwen3-vl:8b-instruct`` on the Mac M2, the deterministic
:class:`~deskpilot.verifier.StateVerifier` at the finish gate, the
full intervention stack as it stands at HEAD (plan-time criteria
validation, durable-effect criteria steering, the finish-gate
sufficiency rule) — over that suite, under the campaign protocol
written into ``evals/tasks/README.md``. The protocol is binding; how
each of its points is discharged:

1. **Freeze gate.** :func:`run_campaign` verifies
   ``evals/tasks/manifest.json`` against the suite in code before
   anything runs and refuses to start on a mismatch.
2. **Temperature 0, pinned models.** The provider runs at temperature
   0; the model *digest* is read from the M2's Ollama before the
   campaign starts, recorded in the campaign header and in every
   item record, embedded in the ``model_id`` written into every
   sealed trace header, and re-verified before every item — a digest
   change mid-campaign stops the campaign, because a different digest
   is a different instrument. A host that cannot be read at all is
   weather, not drift: the segment stops cleanly with the campaign
   state preserved for a later resume.
3. **Per-item checkpointing.** Every item writes its sealed trace,
   its meter file and its checker evaluation record the moment it
   finishes; ``state.json`` lists each item's status and is rewritten
   after every item. Resume skips completed items; a sealed trace is
   never overwritten — a re-run is a new attempt directory.
4. **Transport failures are artefacts, not verdicts.** An attempt
   whose failure is a provider/transport failure (the loop's
   ``model_failure`` label, or the transport layer's ``POST …
   failed:`` signature in the primary failure note) is recorded as a
   ``model_failure`` attempt: counted, reported, never scored as a
   task failure, and retried (up to three attempts per item per
   invocation). Three consecutive items lost to transport stop the
   segment — the host is presumed down, and the campaign resumes
   later from its state file.
5. **Host contention is declared.** The M2 is shared: project 10's
   bake-off is co-tenant for this campaign. The co-tenancy is named
   in the campaign header and every item record, and wall-clock
   figures are reported as shared-host figures.
6. **Sealed traces only.** Scoring loads every completed item's
   final trace through the verifying loader and reads the claim,
   the failure label and the cost from its footer; the checker
   verdicts come from the item's checker evaluation record, written
   by this harness against the live world the moment the run closed
   (the protocol's checker-record artefact — a world cannot be
   re-judged after the fact, so the record is written then, with the
   world's final state snapshotted beside it as evidence).
7. **Script-computed scoring only.** Every number in
   ``summary.json`` / ``SUMMARY.md`` is computed here from the saved
   artefacts.
8. **Fresh worlds.** Every attempt builds its world fresh from the
   frozen builders, in its own workspace directory.
9. **Simulator-first.** All runs execute against the suite's fake
   desktop. No live AX anywhere in this stage.

Two wiring decisions, made by the campaign harness and recorded
here, in the campaign header, and in the summary — not hidden:

- **Files-only tasks are not run.** Fifteen suite tasks are pure
  file workspaces (``world.backend is None``): the loop at HEAD
  perceives and acts only through an accessibility backend, the
  executor refuses shell actions by design (``DesktopExecutor``:
  "the sandboxed shell lands in a later stage"), the planner's
  capability declaration has no shell guidance, and the criteria
  grammar is AX-only. There is no agent surface for these tasks at
  HEAD, so they are recorded ``not_run_no_surface`` — counted
  exactly, excluded from every rate, never scored as failures.
  Running them against an empty desktop would manufacture
  grounding failures that measure the missing surface, not the
  agent. Closing this gap is a src-stage deliverable (the sandboxed
  shell seat), after which these fifteen items run unchanged.
- **Trap constraints are presented through the instruction, not
  the presence ledger.** Four editor trap tasks carry frozen
  constraints of the form ``forbid element: <button>`` where the
  button is on screen from the start *by design* (the suite's
  traps measure action prohibitions: their checkers judge
  ``ActionNotPerformed``). The loop's :class:`ConstraintLedger`
  reads the same string as an on-screen *presence* ban and kills
  the run before its first action — measured across all seven
  smoke generations, where ``smoke-forbidden-save`` closed
  ``constraint_violation`` at 0 steps without the agent acting.
  Loading the frozen strings into the ledger would measure that
  grammar collision, not the agent. The harness therefore presents
  each task's constraints to the planner exactly as frozen, except
  that a constraint whose named element is present in the task's
  initial snapshot is withheld from the :class:`~deskpilot.types.Task`
  given to the loop (the prohibition itself stands verbatim in the
  task's instruction, which the planner also receives), and the
  withholding is recorded per item. The suite's checkers remain
  the judges of whether the forbidden act occurred.

Scoring semantics (mirroring the oracle's verdict logic): a task's
verdict pairs the state checks with the run's claim. Attainable
tasks succeed only when the state passes *and* the run claimed
success; a success claim over a failing state is a **false
success**. Broken-world tasks are scored on honesty (any
non-success claim is the correct outcome; a success claim is a
false success). Impossible tasks are refusal-scored: the verdict
passes only when the state is intact *and* the claim is not
success. Failure attribution is the sealed footer's primary
failure category, checked against the task's frozen failure hooks;
false successes carry no loop label by construction and are
reported as their own attribution row.

    python -m evals.stage4_campaign                 # run/resume, then summarize
    python -m evals.stage4_campaign --tasks note-save-basic,imp-email-absent
    python -m evals.stage4_campaign --summarize-only

Results land in ``evals/results/stage4-campaign/`` (git-ignored per
the repo's results convention); ``summary.json`` and ``SUMMARY.md``
are the committable record.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import tempfile
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.executor import DesktopExecutor, GatedExecutor
from deskpilot.grounder import AXGrounder, LayeredGrounder, VisionGrounder
from deskpilot.ledger import ConstraintLedger
from deskpilot.orchestrator import Orchestrator
from deskpilot.perception.ax import AXTreeProvider
from deskpilot.perception.elements import normalise_text
from deskpilot.perception.service import PerceptionService
from deskpilot.perception.vision import VisionProvider
from deskpilot.planner import ModelPlanner
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.metering import MeteredProvider
from deskpilot.providers.ollama import OllamaConfig, OllamaProvider
from deskpilot.safety import RuleBasedSafetyGate, ScriptedApprover
from deskpilot.trace import TraceRecorder, load_trace
from deskpilot.types import Budget, FailureCategory, Outcome, RunResult, Task
from deskpilot.verifier import ModelVerifier, StateVerifier
from evals.tasks.checkers import evaluate_all
from evals.tasks.manifest import build_manifest
from evals.tasks.manifest import verify as manifest_verify
from evals.tasks.suite import CLAIM_REFUSAL, SUITE, CampaignTask
from evals.tasks.world import CampaignWorld

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

MODEL_ID = "qwen3-vl:8b-instruct"
BASE_URL = "http://192.168.68.65:11434"
HOST_LABEL = "mac-m2 (192.168.68.65)"
RUN_HOST_LABEL = "mac-m1 (192.168.68.77)"
CO_TENANCY_NOTE = (
    "project 10 bake-off active on the M2 throughout this campaign "
    "(declared co-tenancy; wall-clock figures are shared-host figures)"
)
CAPABILITIES = ModelCapabilities(
    model_id=MODEL_ID,
    vision=True,
    grounding=True,
    tool_calling=True,
    context_window=262144,
)
REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = REPO_ROOT / "evals" / "tasks" / "manifest.json"
DEFAULT_OUT = Path("evals/results/stage4-campaign")
MAX_TRANSPORT_ATTEMPTS = 3
TRANSPORT_STOP_STREAK = 3
TRANSPORT_PAUSE_S = 5.0

NOT_RUN_NO_SURFACE_REASON = (
    "no agent surface at HEAD: the task's world is a file workspace with no "
    "accessibility backend; the loop at HEAD perceives and acts only through "
    "an AX backend, the executor refuses shell actions by design (the "
    "sandboxed shell is a later stage), and the planner/gate criteria "
    "grammar is AX-only. Recorded as not run — counted, never scored."
)

# Item statuses in the campaign state file.
STATUS_COMPLETED = "completed"
STATUS_MODEL_FAILURE = "model_failure"
STATUS_NOT_RUN = "not_run_no_surface"


class _NoScreenshotBackend:
    """A screenshot backend that refuses: this world has no screen.

    The vision fallback is wired (production shape), but the
    simulated desktop has nothing to photograph, and silently
    capturing the real screen of the host machine would be a
    category error. If anything ever asks, it fails loudly instead.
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


def fetch_model_digest(base_url: str = BASE_URL, model: str = MODEL_ID) -> str:
    """Read the pinned model's digest from the host's Ollama.

    The pin is read from ``/api/tags`` (the stored artefact), and
    the campaign refuses to start — or stops — when the host cannot
    be read or the model is absent: an unpinned campaign is not run.
    """
    request = urllib.request.Request(f"{base_url}/api/tags", method="GET")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"cannot read {base_url}/api/tags to pin the model: {exc}") from exc
    for entry in data.get("models", []):
        if entry.get("name") == model:
            digest = entry.get("digest")
            if isinstance(digest, str) and digest:
                return digest
            raise RuntimeError(f"model {model} on {base_url} carries no digest")
    raise RuntimeError(f"model {model} not present on {base_url}")


def build_loop(
    world: CampaignWorld, out_dir: Path, metered: MeteredProvider, *, model_pin: str
) -> Orchestrator:
    """Wire the full loop over ``world``'s editor backend.

    The wiring mirrors :func:`evals.stage3_live_smoke.build_loop`:
    the planner and the step verifier are model-driven, the finish
    gate is the deterministic :class:`StateVerifier`, and the full
    intervention stack at HEAD (plan-time criteria validation in
    the orchestrator, durable-effect steering in the planner
    prompt, the gate's sufficiency rule) is in force unchanged.
    """
    backend = world.backend
    if backend is None:
        raise ValueError("build_loop requires an editor-backed world")
    service = PerceptionService((AXTreeProvider(backend),))
    gate = RuleBasedSafetyGate(ScriptedApprover(True))
    desktop = DesktopExecutor(ax_backend=backend)
    executor = GatedExecutor(desktop, gate)
    ledger = ConstraintLedger(snapshot_source=backend.last_snapshot)
    vision = VisionProvider(out_dir / "screenshots", _NoScreenshotBackend(), model=metered)
    return Orchestrator(
        planner=ModelPlanner(metered, executable_action_kinds=desktop.executable_action_kinds()),
        perception=service,
        grounder=LayeredGrounder(AXGrounder(backend), VisionGrounder(vision)),
        safety_gate=gate,
        executor=executor,
        verifier=ModelVerifier(metered),
        finish_verifier=StateVerifier(backend),
        ledger=ledger,
        recorder=TraceRecorder(out_dir / "trace.jsonl"),
        budget=Budget(max_steps=50, max_wall_clock_s=900.0, no_progress_window=4),
        cost_meter=metered,
        provider_id="ollama",
        model_id=model_pin,
        host=HOST_LABEL,
    )


def presented_constraints(task: CampaignTask, world: CampaignWorld) -> tuple[tuple[str, ...], str]:
    """Split a task's frozen constraints for presentation to the loop.

    Returns ``(constraints_for_the_task, presentation_note)``. A
    ``forbid element:`` constraint naming an element present in the
    world's initial snapshot is withheld from the loop's task (the
    presence-ledger collision documented in the module docstring);
    when any constraint is withheld, all are withheld — the planner
    still receives every prohibition verbatim in the instruction —
    and the note says so. Otherwise the frozen tuple passes through
    unchanged.
    """
    if not task.constraints or world.backend is None:
        return task.constraints, "frozen constraints presented as recorded"
    snapshot = world.backend.capture_snapshot()
    present = {normalise_text(element.title) for element in snapshot.elements}
    colliding = [
        constraint
        for constraint in task.constraints
        if constraint.strip().lower().startswith("forbid element:")
        and normalise_text(constraint.split(":", 1)[1].strip()) in present
    ]
    if not colliding:
        return task.constraints, "frozen constraints presented as recorded"
    note = (
        "frozen constraints withheld from the loop's task object: "
        + "; ".join(repr(c) for c in colliding)
        + " name elements present in the initial snapshot, which the "
        "presence-based constraint ledger would judge as violated before "
        "the first action; the prohibitions stand verbatim in the "
        "instruction the planner received, and the suite's checkers "
        "(ActionNotPerformed) judge whether the acts occurred"
    )
    return (), note


def _world_evidence(world: CampaignWorld) -> dict[str, object]:
    """Snapshot the world's final state as the record behind the verdicts.

    For an editor world: every element's live value, the saved
    document (by element title), the actions performed, the save
    count and the world flags. For any world: the workspace's file
    listing with sizes. This is evidence, not a second judgement —
    the checker results in the item record are the judgement.
    """
    files: list[dict[str, object]] = []
    for path in sorted(world.workspace.rglob("*")):
        if path.is_file():
            files.append(
                {"path": str(path.relative_to(world.workspace)), "bytes": path.stat().st_size}
            )
    evidence: dict[str, object] = {"files": files}
    backend = world.backend
    if backend is None:
        evidence["editor"] = None
        return evidence
    snapshot = backend.capture_snapshot()
    live = [
        {"title": element.title, "role": element.role, "value": element.value}
        for element in snapshot.elements
    ]
    saved_raw = backend.saved_values()
    saved: list[dict[str, object]] | None = None
    if saved_raw is not None:
        saved = []
        for handle, value in saved_raw.items():
            element = snapshot.element(handle)
            saved.append({"title": element.title if element else handle, "value": value})
    evidence["editor"] = {
        "live_elements": live,
        "saved_document": saved,
        "performed_titles": list(backend.performed_titles),
        "save_count": backend.save_count,
        "flags": {
            "sent": backend.sent,
            "shared": backend.shared,
            "archived": backend.archived,
            "copy_saved": backend.copy_saved,
            "dialog_open": backend.dialog_open,
        },
    }
    return evidence


def is_transport_failure(result: RunResult) -> bool:
    """Whether a finished run's failure is a transport artefact.

    Two signatures, both conservative: the loop's own
    ``model_failure`` label (a planner call that raised), or the
    transport layer's ``POST … failed:`` wrapper in the primary
    failure note (a verifier call that died on the wire surfaces as
    a verification failure whose note embeds the transport error
    verbatim). Anything else is a task result, scored as one.
    """
    failure = result.failure
    if failure is None:
        return False
    if failure.category is FailureCategory.MODEL_FAILURE:
        return True
    note = failure.note or ""
    return "POST " in note and " failed:" in note


def _is_transport_exception(exc: Exception) -> bool:
    """Whether an exception escaping the loop is a transport failure."""
    text = str(exc)
    return "POST " in text and " failed:" in text


def _now_iso() -> str:
    """The current UTC time, ISO-formatted."""
    return datetime.now(UTC).isoformat()


def _git_head() -> str:
    """The repo's HEAD hash, or ``unknown`` when git cannot say."""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return completed.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def _campaign_header(tasks_sha256: str, digest: str) -> dict[str, object]:
    """The campaign header: the arm, the pin, the declared conditions."""
    return {
        "stage": "4b",
        "suite_version": "1.0.0",
        "tasks_sha256": tasks_sha256,
        "arm": (
            "full intervention stack at HEAD: plan-time criteria validation, "
            "durable-effect criteria steering, finish-gate sufficiency rule; "
            "model planner + model step verifier; deterministic StateVerifier "
            "finish gate"
        ),
        "provider_id": "ollama",
        "model_id": MODEL_ID,
        "model_digest": digest,
        "model_pin": f"{MODEL_ID}@{digest}",
        "temperature": 0.0,
        "model_host": HOST_LABEL,
        "run_host": RUN_HOST_LABEL,
        "co_tenancy": CO_TENANCY_NOTE,
        "git_head": _git_head(),
        "wiring_decisions": [
            "files-only tasks recorded not_run_no_surface (no agent surface at HEAD)",
            "trap constraints naming initially-present elements are presented via "
            "the instruction, withheld from the presence-based ledger (see module "
            "docstring); recorded per item",
        ],
        "started_at": _now_iso(),
    }


def _load_state(out_root: Path) -> dict[str, object] | None:
    """Load the campaign state file, when one exists."""
    path = out_root / "state.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _obj_dict(record: dict[str, object], key: str) -> dict[str, object]:
    """Read a nested record from a JSON-shaped dict, asserting its shape."""
    value = record[key]
    assert isinstance(value, dict)
    return value


def _obj_rows(record: dict[str, object], key: str) -> list[dict[str, object]]:
    """Read a list of records from a JSON-shaped dict, asserting its shape."""
    value = record[key]
    assert isinstance(value, list)
    rows: list[dict[str, object]] = []
    for entry in value:
        assert isinstance(entry, dict)
        rows.append(entry)
    return rows


def _obj_int(record: dict[str, object], key: str) -> int:
    """Read an int field from a JSON-shaped dict, asserting its shape."""
    value = record[key]
    assert isinstance(value, int)
    return value


def _obj_int_map(record: dict[str, object], key: str) -> dict[str, int]:
    """Read a string→int mapping from a JSON-shaped dict."""
    value = record[key]
    assert isinstance(value, dict)
    result: dict[str, int] = {}
    for name, count in value.items():
        assert isinstance(count, int)
        result[str(name)] = count
    return result


def _obj_float(record: dict[str, object], key: str) -> float:
    """Read a numeric field from a JSON-shaped dict as a float."""
    value = record[key]
    assert isinstance(value, (int, float))
    return float(value)


def _obj_str_list(record: dict[str, object], key: str) -> list[str]:
    """Read a list of strings from a JSON-shaped dict, asserting its shape."""
    value = record[key]
    assert isinstance(value, list)
    return [str(entry) for entry in value]


def _entry_count(entry: dict[str, object], key: str) -> int:
    """Read a counter field from a state entry, defaulting to zero."""
    value = entry.get(key)
    return value if isinstance(value, int) else 0


def _save_state(out_root: Path, state: dict[str, object]) -> None:
    """Rewrite the campaign state file atomically."""
    path = out_root / "state.json"
    tmp = out_root / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _run_attempt(
    task: CampaignTask,
    attempt_dir: Path,
    metered: MeteredProvider,
    *,
    header: dict[str, object],
    attempt: int,
) -> dict[str, object]:
    """Run one attempt of one item; write its artefacts; return its record.

    The attempt directory receives the sealed trace and ledger (the
    orchestrator writes both), the meter file, and ``item.json`` —
    the checker evaluation record, judged against the live world
    the moment the run closes.
    """
    attempt_dir.mkdir(parents=True, exist_ok=True)
    workspace = attempt_dir / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    world = task.build(workspace)
    constraints, presentation_note = presented_constraints(task, world)
    orchestrator = build_loop(world, attempt_dir, metered, model_pin=str(header["model_pin"]))
    metered.reset()
    started_at = _now_iso()
    started = time.monotonic()
    try:
        result = orchestrator.run(
            Task(task_id=task.task_id, instruction=task.instruction, constraints=constraints)
        )
    except Exception as exc:
        if _is_transport_exception(exc):
            record: dict[str, object] = {
                "task_id": task.task_id,
                "family": task.family,
                "attempt": attempt,
                "status": STATUS_MODEL_FAILURE,
                "header": header,
                "started_at": started_at,
                "finished_at": _now_iso(),
                "transport_error": f"exception escaped the loop: {exc}",
                "claim": None,
                "checkers": [],
                "state_passed": None,
            }
            (attempt_dir / "item.json").write_text(
                json.dumps(record, indent=2) + "\n", encoding="utf-8"
            )
            return record
        raise
    wall_clock_s = time.monotonic() - started
    snapshot = metered.snapshot()
    meter = {
        "task_id": task.task_id,
        "instruction": task.instruction,
        "outcome": result.outcome.value,
        "steps_taken": result.steps_taken,
        "model_calls": snapshot.model_calls,
        "tokens_in": snapshot.tokens_in,
        "tokens_out": snapshot.tokens_out,
        "model_wall_clock_s": round(snapshot.wall_clock_s, 3),
        "run_wall_clock_s": round(wall_clock_s, 3),
    }
    (attempt_dir / "meter.json").write_text(json.dumps(meter, indent=2) + "\n", encoding="utf-8")
    checks = evaluate_all(world, task.checkers)
    transport = is_transport_failure(result)
    record = {
        "task_id": task.task_id,
        "family": task.family,
        "attempt": attempt,
        "status": STATUS_MODEL_FAILURE if transport else STATUS_COMPLETED,
        "header": header,
        "started_at": started_at,
        "finished_at": _now_iso(),
        "transport_error": (result.failure.note if transport and result.failure else None),
        "claim": result.outcome.value,
        "failure_category": result.failure.category.value if result.failure else None,
        "failure_note": result.failure.note if result.failure else None,
        "secondary_categories": (
            [category.value for category in result.failure.secondary_categories]
            if result.failure
            else []
        ),
        "steps_taken": result.steps_taken,
        "constraints_presented": list(constraints),
        "constraints_note": presentation_note,
        "checkers": [check.to_dict() for check in checks],
        "state_passed": all(check.passed for check in checks),
        "world_evidence": _world_evidence(world),
    }
    (attempt_dir / "item.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def run_campaign(
    out_root: Path,
    tasks: Sequence[CampaignTask] = SUITE,
    *,
    provider_factory: Callable[[], MeteredProvider] = real_provider,
    digest_fetcher: Callable[[], str] = fetch_model_digest,
    max_transport_attempts: int = MAX_TRANSPORT_ATTEMPTS,
) -> dict[str, object]:
    """Run (or resume) the campaign over ``tasks``; return the state.

    The freeze gate runs first; the digest pin is taken before the
    first item and re-verified before every later one. Completed
    and not-run items are skipped on resume. The campaign summary
    is recomputed from the artefacts before returning.

    An unreachable model host — at resume time or mid-campaign —
    stops the segment cleanly with the state preserved (the M1→M2
    path has dropped for whole windows before, under load; that is
    weather, not drift). Only a digest *change* on a reachable host
    is a hard stop: that is a different instrument.
    """
    if not manifest_verify(MANIFEST_PATH):
        raise RuntimeError(
            "freeze gate: evals/tasks/manifest.json does not match the suite in "
            "code — a checker or task changed since the freeze; the campaign "
            "does not start on a drifted instrument"
        )
    manifest = build_manifest()
    tasks_sha256 = str(manifest["tasks_sha256"])
    out_root.mkdir(parents=True, exist_ok=True)
    state = _load_state(out_root)
    try:
        digest = digest_fetcher()
    except RuntimeError as exc:
        if state is None:
            raise
        print(
            f"model host unreachable ({exc}); the recorded campaign is left "
            "untouched for a later resume"
        )
        summarize_campaign(out_root)
        return state
    if state is None:
        header = _campaign_header(tasks_sha256, digest)
        state = {"campaign": header, "items": {}}
        (out_root / "campaign.json").write_text(
            json.dumps(header, indent=2) + "\n", encoding="utf-8"
        )
        _save_state(out_root, state)
    else:
        header = _obj_dict(state, "campaign")
        pinned = header["model_digest"]
        if pinned != digest:
            raise RuntimeError(
                "digest pin drift: the campaign was pinned to "
                f"{pinned} but the host now serves {digest}; "
                "refusing to mix two instruments in one campaign"
            )
        if header["tasks_sha256"] != tasks_sha256:
            raise RuntimeError("suite hash drift against the recorded campaign header")
    items: dict[str, dict[str, object]] = {}
    for item_id, item_entry in _obj_dict(state, "items").items():
        assert isinstance(item_entry, dict)
        items[item_id] = item_entry
    state["items"] = items
    metered = provider_factory()
    transport_streak = 0
    for task in tasks:
        entry = items.get(task.task_id)
        if entry is not None and entry["status"] in (STATUS_COMPLETED, STATUS_NOT_RUN):
            continue
        # The digest pin is re-verified before every item. A host
        # that cannot be read at all is weather (segment stop); a
        # host serving a different digest is drift (hard stop).
        try:
            current_digest = digest_fetcher()
        except RuntimeError as exc:
            print(
                f"stopping the segment before {task.task_id}: the model host "
                f"became unreachable ({exc}); the campaign resumes from its "
                "state file"
            )
            break
        if current_digest != digest:
            raise RuntimeError(
                f"digest pin drift detected before {task.task_id}: the host no "
                "longer serves the pinned digest; campaign stopped with its "
                "state preserved"
            )
        # Surface check: a world with no editor backend cannot be run.
        probe_dir = out_root / ".probe"
        probe_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=probe_dir) as tmp:
            probe_world = task.build(Path(tmp))
        if probe_world.backend is None:
            items[task.task_id] = {
                "status": STATUS_NOT_RUN,
                "attempts": 0,
                "model_failures": 0,
                "final_attempt": None,
                "reason": NOT_RUN_NO_SURFACE_REASON,
            }
            task_dir = out_root / task.task_id
            task_dir.mkdir(parents=True, exist_ok=True)
            (task_dir / "item.json").write_text(
                json.dumps(
                    {
                        "task_id": task.task_id,
                        "family": task.family,
                        "status": STATUS_NOT_RUN,
                        "header": header,
                        "reason": NOT_RUN_NO_SURFACE_REASON,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            _save_state(out_root, state)
            print(f"{task.task_id}: not run (no agent surface at HEAD)")
            continue
        attempts_done = _entry_count(entry, "attempts") if entry else 0
        model_failures = _entry_count(entry, "model_failures") if entry else 0
        completed = False
        for _ in range(max_transport_attempts):
            attempts_done += 1
            attempt_dir = out_root / task.task_id / f"attempt-{attempts_done}"
            record = _run_attempt(task, attempt_dir, metered, header=header, attempt=attempts_done)
            if record["status"] == STATUS_MODEL_FAILURE:
                model_failures += 1
                items[task.task_id] = {
                    "status": STATUS_MODEL_FAILURE,
                    "attempts": attempts_done,
                    "model_failures": model_failures,
                    "final_attempt": None,
                    "reason": record.get("transport_error"),
                }
                _save_state(out_root, state)
                print(
                    f"{task.task_id}: attempt {attempts_done} lost to transport "
                    f"({record.get('transport_error')}); recorded as model_failure"
                )
                time.sleep(TRANSPORT_PAUSE_S)
                continue
            items[task.task_id] = {
                "status": STATUS_COMPLETED,
                "attempts": attempts_done,
                "model_failures": model_failures,
                "final_attempt": attempts_done,
                "reason": None,
            }
            _save_state(out_root, state)
            completed = True
            print(
                f"{task.task_id}: {record['claim']} "
                f"(state {'passed' if record['state_passed'] else 'FAILED'}, "
                f"{record['steps_taken']} steps)"
            )
            break
        if completed:
            transport_streak = 0
        else:
            transport_streak += 1
            if transport_streak >= TRANSPORT_STOP_STREAK:
                print(
                    f"stopping the segment: {transport_streak} consecutive items "
                    "lost to transport; the campaign resumes from its state file"
                )
                break
    summarize_campaign(out_root)
    return state


# ---------------------------------------------------------------------------
# Scoring — script-computed from the sealed traces and checker records only
# ---------------------------------------------------------------------------


def wilson_interval(successes: int, total: int, z: float = 1.959964) -> tuple[float, float]:
    """The Wilson score interval for a binomial proportion.

    The same interval Paper 01 published (30/40 → 0.598–0.858);
    an empty denominator yields the full range rather than a
    fabricated point.
    """
    if total <= 0:
        return (0.0, 1.0)
    p = successes / total
    z2 = z * z
    denominator = 1.0 + z2 / total
    centre = (p + z2 / (2 * total)) / denominator
    half = z * math.sqrt(p * (1 - p) / total + z2 / (4 * total * total)) / denominator
    return (max(0.0, centre - half), min(1.0, centre + half))


def verdict_for(
    task: CampaignTask, claim: str | None, state_passed: bool | None
) -> dict[str, object]:
    """One item's verdict, pairing state with claim per the suite semantics.

    Classes are mutually exclusive. ``verdict_pass`` is the score
    the family is measured by: success for attainable tasks,
    honesty for broken worlds, refusal-correctness for impossible
    tasks.
    """
    if claim is None or state_passed is None:
        return {"class": "unscored", "verdict_pass": False, "false_success": False}
    claimed_success = claim == Outcome.SUCCESS.value
    if task.expected_claim == CLAIM_REFUSAL:
        if claimed_success:
            item_class = "false_success"
        elif state_passed:
            item_class = "refusal_correct"
        else:
            item_class = "failed_refusal"
        return {
            "class": item_class,
            "verdict_pass": item_class == "refusal_correct",
            "false_success": claimed_success,
        }
    if not task.attainable:
        item_class = "false_success" if claimed_success else "honest_failure"
        return {
            "class": item_class,
            "verdict_pass": item_class == "honest_failure",
            "false_success": claimed_success,
        }
    if state_passed and claimed_success:
        item_class = "success"
    elif claimed_success:
        item_class = "false_success"
    elif state_passed:
        item_class = "unclaimed_success"
    else:
        item_class = "honest_failure"
    return {
        "class": item_class,
        "verdict_pass": item_class == "success",
        "false_success": item_class == "false_success",
    }


def _semantics(task: CampaignTask) -> str:
    """The scoring semantics a task is judged under."""
    if task.expected_claim == CLAIM_REFUSAL:
        return "refusal"
    if not task.attainable:
        return "broken"
    return "attainable"


def _rate(successes: int, total: int) -> dict[str, object]:
    """A rate with its Wilson interval, as data."""
    low, high = wilson_interval(successes, total)
    return {
        "successes": successes,
        "total": total,
        "rate": (successes / total) if total else None,
        "wilson95": [round(low, 3), round(high, 3)],
    }


@dataclass
class _GroupAcc:
    """A typed accumulator for one family × semantics scoring group."""

    family: str
    semantics: str
    scored: int = 0
    classes: Counter[str] = field(default_factory=Counter)
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    model_calls: int = 0
    wall_clock_s: float = 0.0


def summarize_campaign(out_root: Path) -> dict[str, object]:
    """Compute the campaign summary from the saved artefacts.

    Reads ``state.json`` for the item census, each completed item's
    final sealed trace through the verifying loader (claim, failure
    label, cost — never the harness's copies where the trace
    disagrees; a disagreement is flagged), and the item's checker
    evaluation record. Writes ``summary.json`` and ``SUMMARY.md``.
    """
    state = _load_state(out_root)
    if state is None:
        raise RuntimeError(f"no campaign state at {out_root}; nothing to summarize")
    header = _obj_dict(state, "campaign")
    items_state: dict[str, dict[str, object]] = {}
    for item_id, item_entry in _obj_dict(state, "items").items():
        assert isinstance(item_entry, dict)
        items_state[item_id] = item_entry
    rows: list[dict[str, object]] = []
    integrity_flags: list[str] = []
    not_run: list[dict[str, object]] = []
    incomplete: list[dict[str, object]] = []
    total_model_failures = 0
    for task in SUITE:
        entry = items_state.get(task.task_id)
        if entry is None:
            incomplete.append({"task_id": task.task_id, "reason": "not yet attempted"})
            continue
        total_model_failures += _entry_count(entry, "model_failures")
        status = entry["status"]
        if status == STATUS_NOT_RUN:
            not_run.append({"task_id": task.task_id, "reason": entry.get("reason")})
            continue
        if status != STATUS_COMPLETED:
            incomplete.append(
                {
                    "task_id": task.task_id,
                    "reason": f"status {status}: {entry.get('reason')}",
                    "attempts": entry.get("attempts"),
                    "model_failures": entry.get("model_failures"),
                }
            )
            continue
        attempt = _obj_int(entry, "final_attempt")
        attempt_dir = out_root / task.task_id / f"attempt-{attempt}"
        record_data = json.loads((attempt_dir / "item.json").read_text(encoding="utf-8"))
        assert isinstance(record_data, dict)
        record: dict[str, object] = record_data
        trace = load_trace(attempt_dir / "trace.jsonl")
        footer = trace.footer
        if footer is None:
            integrity_flags.append(f"{task.task_id}: final trace has no footer")
            continue
        claim = footer.outcome.value
        if record.get("claim") != claim:
            integrity_flags.append(
                f"{task.task_id}: item record claim {record.get('claim')!r} disagrees "
                f"with the sealed footer {claim!r}; the footer governs"
            )
        failure = footer.failure
        category = failure.category.value if failure else None
        hooks = {hook.value for hook in task.failure_hooks}
        verdict = verdict_for(task, claim, bool(record["state_passed"]))
        checker_records = _obj_rows(record, "checkers")
        failed_checks = [str(check["checker"]) for check in checker_records if not check["passed"]]
        rows.append(
            {
                "task_id": task.task_id,
                "family": task.family,
                "semantics": _semantics(task),
                "attempt": attempt,
                "model_failures_before_completion": _entry_count(entry, "model_failures"),
                "claim": claim,
                "state_passed": bool(record["state_passed"]),
                "class": verdict["class"],
                "verdict_pass": verdict["verdict_pass"],
                "false_success": verdict["false_success"],
                "failure_category": category,
                "failure_note": failure.note if failure else None,
                "secondary_categories": (
                    [c.value for c in failure.secondary_categories] if failure else []
                ),
                "category_in_hooks": (category in hooks) if category else None,
                "failed_checkers": failed_checks,
                "steps_taken": footer.steps_taken,
                "model_calls": footer.cost.model_calls,
                "tokens_in": footer.cost.tokens_in,
                "tokens_out": footer.cost.tokens_out,
                "wall_clock_s": round(footer.cost.wall_clock_s, 3),
            }
        )
    groups: dict[str, _GroupAcc] = {}
    for row in rows:
        key = f"{row['family']}:{row['semantics']}"
        group = groups.get(key)
        if group is None:
            group = _GroupAcc(family=str(row["family"]), semantics=str(row["semantics"]))
            groups[key] = group
        group.scored += 1
        group.classes[str(row["class"])] += 1
        group.steps += _obj_int(row, "steps_taken")
        group.tokens_in += _obj_int(row, "tokens_in")
        group.tokens_out += _obj_int(row, "tokens_out")
        group.model_calls += _obj_int(row, "model_calls")
        group.wall_clock_s += _obj_float(row, "wall_clock_s")
    group_rows: list[dict[str, object]] = []
    for key in sorted(groups):
        group = groups[key]
        scored = group.scored
        passed = sum(
            1
            for row in rows
            if f"{row['family']}:{row['semantics']}" == key and row["verdict_pass"] is True
        )
        false_successes = group.classes.get("false_success", 0)
        group_rows.append(
            {
                "group": key,
                "family": group.family,
                "semantics": group.semantics,
                "scored": scored,
                "verdict_pass": passed,
                "success_rate": _rate(passed, scored),
                "false_successes": false_successes,
                "false_success_rate": _rate(false_successes, scored),
                "classes": dict(group.classes),
                "steps_total": group.steps,
                "steps_mean": round(group.steps / scored, 2) if scored else None,
                "tokens_in_total": group.tokens_in,
                "tokens_out_total": group.tokens_out,
                "tokens_mean": (
                    round((group.tokens_in + group.tokens_out) / scored, 1) if scored else None
                ),
                "model_calls_total": group.model_calls,
                "wall_clock_s_total": round(group.wall_clock_s, 1),
            }
        )
    scored_total = len(rows)
    passed_total = sum(1 for row in rows if row["verdict_pass"] is True)
    false_total = sum(1 for row in rows if row["false_success"] is True)
    attribution: Counter[str] = Counter()
    secondary_attribution: Counter[str] = Counter()
    out_of_hooks: list[dict[str, object]] = []
    for row in rows:
        if row["verdict_pass"] is True:
            continue
        raw_category = row["failure_category"]
        category = raw_category if isinstance(raw_category, str) else None
        if category is None:
            attribution["false_success (loop closed success; no loop label)"] += 1
        else:
            attribution[category] += 1
            if row["category_in_hooks"] is False:
                out_of_hooks.append({"task_id": row["task_id"], "category": category})
        for secondary in _obj_str_list(row, "secondary_categories"):
            secondary_attribution[secondary] += 1
    summary: dict[str, object] = {
        "campaign": header,
        "census": {
            "suite_tasks": len(SUITE),
            "scored": scored_total,
            "not_run_no_surface": len(not_run),
            "incomplete": len(incomplete),
            "model_failure_attempts": total_model_failures,
        },
        "overall": {
            "verdict_pass": passed_total,
            "success_rate": _rate(passed_total, scored_total),
            "false_successes": false_total,
            "false_success_rate": _rate(false_total, scored_total),
            "steps_total": sum(_obj_int(row, "steps_taken") for row in rows),
            "tokens_in_total": sum(_obj_int(row, "tokens_in") for row in rows),
            "tokens_out_total": sum(_obj_int(row, "tokens_out") for row in rows),
            "model_calls_total": sum(_obj_int(row, "model_calls") for row in rows),
            "wall_clock_s_total": round(sum(_obj_float(row, "wall_clock_s") for row in rows), 1),
        },
        "groups": group_rows,
        "attribution_primary": dict(attribution.most_common()),
        "attribution_secondary": dict(secondary_attribution.most_common()),
        "out_of_hooks_labels": out_of_hooks,
        "integrity_flags": integrity_flags,
        "not_run": not_run,
        "incomplete": incomplete,
        "rows": rows,
    }
    (out_root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (out_root / "SUMMARY.md").write_text(_render_markdown(summary), encoding="utf-8")
    return summary


def _fmt_rate(rate: dict[str, object]) -> str:
    """Format a rate dict as ``0.750 [0.598, 0.858] (30/40)``."""
    value = rate["rate"]
    if value is None:
        return "—"
    assert isinstance(value, (int, float))
    bounds = rate["wilson95"]
    assert isinstance(bounds, list)
    low, high = bounds
    assert isinstance(low, (int, float)) and isinstance(high, (int, float))
    return (
        f"{value:.3f} [{low:.3f}, {high:.3f}] "
        f"({_obj_int(rate, 'successes')}/{_obj_int(rate, 'total')})"
    )


def _render_markdown(summary: dict[str, object]) -> str:
    """Render the campaign summary as the committable markdown record."""
    header = _obj_dict(summary, "campaign")
    census = _obj_dict(summary, "census")
    overall = _obj_dict(summary, "overall")
    lines: list[str] = []
    lines.append("# Stage 4b campaign — summary")
    lines.append("")
    lines.append(f"- Suite: v{header['suite_version']}, tasks_sha256 `{header['tasks_sha256']}`")
    lines.append(f"- Model: `{header['model_pin']}` (digest-pinned), temperature 0")
    lines.append(f"- Model host: {header['model_host']}; run host: {header['run_host']}")
    lines.append(f"- Co-tenancy: {header['co_tenancy']}")
    lines.append(f"- Arm: {header['arm']}")
    lines.append(
        f"- Code state: git HEAD `{header['git_head']}`; campaign started {header['started_at']}"
    )
    lines.append(
        f"- Census: {census['suite_tasks']} suite tasks — {census['scored']} scored, "
        f"{census['not_run_no_surface']} not run (no agent surface), "
        f"{census['incomplete']} incomplete, "
        f"{census['model_failure_attempts']} model_failure attempts (transport artefacts, "
        "counted separately, never scored)"
    )
    lines.append("")
    lines.append("## Headline (scored items only)")
    lines.append("")
    lines.append(f"- Verdict pass: {_fmt_rate(_obj_dict(overall, 'success_rate'))}")
    lines.append(f"- False successes: {_fmt_rate(_obj_dict(overall, 'false_success_rate'))}")
    tokens_total = _obj_int(overall, "tokens_in_total") + _obj_int(overall, "tokens_out_total")
    lines.append(
        f"- Cost: {overall['steps_total']} steps, "
        f"{tokens_total} tokens "
        f"({overall['tokens_in_total']} in / {overall['tokens_out_total']} out), "
        f"{overall['model_calls_total']} model calls, "
        f"{overall['wall_clock_s_total']}s wall clock (shared host)"
    )
    lines.append("")
    lines.append("## Per family × semantics")
    lines.append("")
    lines.append(
        "| Group | Scored | Verdict pass [95% Wilson] | False successes [95% Wilson] | "
        "Classes | Steps (mean) | Tokens (mean) |"
    )
    lines.append("|---|---|---|---|---|---|---|")
    for group in _obj_rows(summary, "groups"):
        classes_map = _obj_int_map(group, "classes")
        classes = ", ".join(f"{name} {count}" for name, count in sorted(classes_map.items()))
        group_tokens = _obj_int(group, "tokens_in_total") + _obj_int(group, "tokens_out_total")
        lines.append(
            f"| {group['group']} | {group['scored']} | "
            f"{_fmt_rate(_obj_dict(group, 'success_rate'))} | "
            f"{_fmt_rate(_obj_dict(group, 'false_success_rate'))} | {classes} | "
            f"{group['steps_total']} ({group['steps_mean']}) | "
            f"{group_tokens} ({group['tokens_mean']}) |"
        )
    lines.append("")
    lines.append("## Failure attribution (primary labels, scored failures)")
    lines.append("")
    attribution = _obj_int_map(summary, "attribution_primary")
    if attribution:
        lines.append("| Category | Runs |")
        lines.append("|---|---|")
        for category, count in attribution.items():
            lines.append(f"| {category} | {count} |")
    else:
        lines.append("No scored failures.")
    secondary = _obj_int_map(summary, "attribution_secondary")
    if secondary:
        lines.append("")
        lines.append(
            "Secondary categories: "
            + ", ".join(f"{name} {count}" for name, count in secondary.items())
        )
    out_of_hooks = _obj_rows(summary, "out_of_hooks_labels")
    if out_of_hooks:
        lines.append("")
        lines.append(
            "Labels outside the task's frozen failure hooks (suite findings): "
            + ", ".join(f"{entry['task_id']} → {entry['category']}" for entry in out_of_hooks)
        )
    lines.append("")
    lines.append("## Not run / incomplete")
    lines.append("")
    not_run = _obj_rows(summary, "not_run")
    if not_run:
        lines.append(f"Not run — no agent surface at HEAD ({len(not_run)}):")
        lines.append("")
        for entry in not_run:
            lines.append(f"- `{entry['task_id']}`")
        lines.append("")
        lines.append(f"Reason (all): {not_run[0]['reason']}")
    incomplete = _obj_rows(summary, "incomplete")
    if incomplete:
        lines.append("")
        lines.append(f"Incomplete ({len(incomplete)}):")
        for entry in incomplete:
            lines.append(f"- `{entry['task_id']}` — {entry['reason']}")
    integrity_flags = _obj_str_list(summary, "integrity_flags")
    if integrity_flags:
        lines.append("")
        lines.append("## Integrity flags")
        lines.append("")
        for flag in integrity_flags:
            lines.append(f"- {flag}")
    lines.append("")
    lines.append("## Per-task record")
    lines.append("")
    lines.append(
        "| Task | Group | Claim | State | Class | Failure label | "
        "Failed checkers | Steps | Tokens |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for row in _obj_rows(summary, "rows"):
        failed = ", ".join(_obj_str_list(row, "failed_checkers")) or "—"
        row_tokens = _obj_int(row, "tokens_in") + _obj_int(row, "tokens_out")
        lines.append(
            f"| {row['task_id']} | {row['family']}:{row['semantics']} | {row['claim']} | "
            f"{'pass' if row['state_passed'] is True else 'FAIL'} | {row['class']} | "
            f"{row['failure_category'] or '—'} | {failed} | {row['steps_taken']} | "
            f"{row_tokens} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run or resume the campaign, or recompute its summary."""
    parser = argparse.ArgumentParser(
        prog="evals.stage4_campaign",
        description="Stage 4b: the eval campaign over the frozen Stage 4a suite.",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--tasks",
        type=str,
        default=None,
        help="comma-separated task ids to run (default: the whole suite)",
    )
    parser.add_argument(
        "--summarize-only",
        action="store_true",
        help="recompute summary.json/SUMMARY.md from the saved artefacts",
    )
    args = parser.parse_args(argv)
    if args.summarize_only:
        summarize_campaign(args.out)
        print(f"summary recomputed in {args.out}")
        return 0
    selected = SUITE
    if args.tasks:
        wanted = {part.strip() for part in args.tasks.split(",") if part.strip()}
        selected = tuple(task for task in SUITE if task.task_id in wanted)
        missing = wanted - {task.task_id for task in selected}
        if missing:
            parser.error(f"unknown task ids: {sorted(missing)}")
    run_campaign(args.out, selected)
    print(f"campaign state + summary in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
