"""The trace-event bridge and the History index (DESIGN §13.2, §6).

The UI consumes run traces; it never writes them. This module is
the whole of that consumption:

- :class:`TraceFollower` — the trace-event bridge. It tails one
  trace file as the :class:`~deskpilot.trace.TraceRecorder`
  appends to it, verifying every new record against the hash chain
  before yielding it, exactly as the loader verifies a sealed
  file. The file is opened read-only; the bridge has no write
  path, so a UI bug cannot reach the evidence.
- :class:`HistoryIndex` — every recorded run under the results
  roots, each rendered through the shared view model
  (:mod:`deskpilot.ui_state`), so History and the live view
  cannot disagree. A trace that fails integrity is not partially
  trusted: its entry carries the break location and *no* display
  state (DESIGN §12) — nothing from it is rendered as fact.
- :func:`recorded_checker_verdict` — the one checker verdict the
  recorded artefacts support: the live-smoke harness's worlds
  record in each run's ``meter.json`` whether the world's Save
  ever persisted (``broken_save``). Where a run claimed success in
  a broken-Save world, the saved-document checker refutes it —
  the same computation the eval summarizer records as
  ``known_false_success``. No other verdict is synthesised: a
  confirmation is never invented from the absence of a refutation.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.trace import (
    GENESIS_HASH,
    RECORD_KINDS,
    TRACE_SCHEMA_VERSION,
    RunFooter,
    RunHeader,
    StepRecord,
    TraceIntegrityError,
    load_trace,
    record_hash,
)
from deskpilot.types import Outcome
from deskpilot.ui_state import CheckerVerdict, RunDisplayState, render_trace

if TYPE_CHECKING:
    from collections.abc import Sequence

TRACE_FILENAME = "trace.jsonl"
"""The trace file's name inside every run directory."""

_BUNDLE_FILES = ("trace.jsonl", "ledger.json", "meter.json")
"""The per-run artefacts an audit bundle carries (DESIGN §6.2)."""


class TraceFollower:
    """A read-only, chain-verifying tail of one trace file.

    :meth:`poll` returns the records appended since the last poll
    (possibly none), each verified against the running chain —
    schema, sequence, kind order and hash, the loader's rules.
    A record that fails verification raises
    :class:`TraceIntegrityError`, as it does on load. Only
    complete lines are consumed; a record mid-append is left for
    the next poll.
    """

    def __init__(self, path: Path) -> None:
        """Bind the follower to ``path`` (not opened until polled)."""
        self._path = path
        self._offset = 0
        self._seq = 0
        self._prev_hash = GENESIS_HASH
        self._seen_header = False
        self._seen_footer = False

    @property
    def path(self) -> Path:
        """The trace file this follower reads."""
        return self._path

    def poll(self) -> tuple[RunHeader | StepRecord | RunFooter, ...]:
        """Read and verify every record appended since the last poll."""
        if not self._path.exists():
            return ()
        with self._path.open("rb") as handle:
            handle.seek(self._offset)
            chunk = handle.read()
        if not chunk:
            return ()
        text = chunk.decode("utf-8")
        lines = text.split("\n")
        # The final element is a partial line (or empty when the
        # chunk ended at a newline): only complete lines are
        # consumed, the rest is re-read on the next poll.
        complete = lines[:-1]
        records: list[RunHeader | StepRecord | RunFooter] = []
        consumed = 0
        for line in complete:
            records.append(self._verify_line(line))
            consumed += len(line.encode("utf-8")) + 1
        self._offset += consumed
        return tuple(records)

    def _verify_line(self, line: str) -> RunHeader | StepRecord | RunFooter:
        seq = self._seq
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TraceIntegrityError(f"record is not valid JSON: {exc}", seq=seq) from exc
        if not isinstance(raw, dict):
            raise TraceIntegrityError("record envelope is not a JSON object", seq=seq)
        if raw.get("schema") != TRACE_SCHEMA_VERSION:
            raise TraceIntegrityError(f"unsupported trace schema {raw.get('schema')!r}", seq=seq)
        if raw.get("seq") != seq or isinstance(raw.get("seq"), bool):
            raise TraceIntegrityError(
                f"record sequence is {raw.get('seq')!r}, expected {seq}", seq=seq
            )
        kind = raw.get("kind")
        if kind not in RECORD_KINDS:
            raise TraceIntegrityError(f"unknown record kind {kind!r}", seq=seq)
        if raw.get("prev_hash") != self._prev_hash:
            raise TraceIntegrityError("prev_hash does not continue the chain", seq=seq)
        payload = raw.get("payload")
        if not isinstance(payload, dict):
            raise TraceIntegrityError("record payload is not a JSON object", seq=seq)
        digest = raw.get("hash")
        if not isinstance(digest, str) or digest != record_hash(
            seq, str(kind), self._prev_hash, payload
        ):
            raise TraceIntegrityError("record hash does not match its contents", seq=seq)
        if self._seen_footer:
            raise TraceIntegrityError("record found after the run footer", seq=seq)
        try:
            if kind == "header":
                if self._seen_header:
                    raise TraceIntegrityError("trace has more than one header", seq=seq)
                record: RunHeader | StepRecord | RunFooter = RunHeader.from_dict(payload)
                self._seen_header = True
            elif kind == "step":
                if not self._seen_header:
                    raise TraceIntegrityError("step record before the header", seq=seq)
                record = StepRecord.from_dict(payload)
            else:
                if not self._seen_header:
                    raise TraceIntegrityError("footer record before the header", seq=seq)
                record = RunFooter.from_dict(payload)
                self._seen_footer = True
        except ValueError as exc:
            raise TraceIntegrityError(f"invalid {kind} payload: {exc}", seq=seq) from exc
        self._prev_hash = digest
        self._seq += 1
        return record


def recorded_checker_verdict(run_dir: Path, claimed: Outcome | None) -> CheckerVerdict | None:
    """The checker verdict a run's recorded artefacts support, if any.

    Only the refutation is recorded data: the live-smoke harness
    writes ``broken_save`` into each run's ``meter.json`` — the
    world it built never persisted a save — so a success *claimed*
    in such a world is refuted by the saved-document checker (the
    eval summarizer's ``known_false_success`` computation). Every
    other case returns ``None``: no verdict is supplied, and the
    run renders on its gate record alone.
    """
    if claimed is not Outcome.SUCCESS:
        return None
    meter_path = run_dir / "meter.json"
    if not meter_path.exists():
        return None
    try:
        meter = json.loads(meter_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(meter, dict) or meter.get("broken_save") is not True:
        return None
    return CheckerVerdict(
        checker="saved-document state checker",
        passed=False,
        detail="the run's world recorded broken_save=true in its "
        "meter: no save was ever persisted, so the saved document "
        "does not hold the note the run claimed to have saved",
    )


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """One recorded run, as History lists it.

    Exactly one of ``state`` / ``integrity_error`` is set: a
    verified trace renders through the view model; a failed one
    carries only the break's location and message (DESIGN §12).
    """

    run_dir: Path
    trace_path: Path
    label: str
    state: RunDisplayState | None
    integrity_error: str | None
    integrity_seq: int | None
    duration_s: float | None

    @property
    def integrity_failed(self) -> bool:
        """Whether this entry is an integrity failure, not a run."""
        return self.state is None


def _duration_s(state: RunDisplayState) -> float | None:
    """A run's wall duration from its header/footer timestamps."""
    if state.finished_at is None:
        return None
    try:
        started = datetime.fromisoformat(state.started_at)
        finished = datetime.fromisoformat(state.finished_at)
    except ValueError:
        return None
    return (finished - started).total_seconds()


class HistoryIndex:
    """Every recorded run under the results roots, rendered once.

    Construction scans and renders eagerly: the index is the
    snapshot the window opens with, and re-scanning is how it
    refreshes. Rendering goes through
    :func:`deskpilot.ui_state.render_trace` — the same function
    the live view uses — with the recorded checker verdict where
    one exists.
    """

    def __init__(self, entries: tuple[HistoryEntry, ...]) -> None:
        """Wrap an already-built entry tuple (see :meth:`scan`)."""
        self._entries = entries

    @property
    def entries(self) -> tuple[HistoryEntry, ...]:
        """All entries, newest first."""
        return self._entries

    @classmethod
    def scan(cls, roots: Sequence[Path]) -> HistoryIndex:
        """Scan ``roots`` for run directories and render every trace."""
        trace_paths: list[Path] = []
        for root in roots:
            if not root.exists():
                continue
            if (root / TRACE_FILENAME).exists():
                trace_paths.append(root / TRACE_FILENAME)
            else:
                trace_paths.extend(sorted(root.rglob(TRACE_FILENAME)))
        entries = [cls._entry(trace_path) for trace_path in trace_paths]
        entries.sort(key=_entry_sort_key, reverse=True)
        return cls(tuple(entries))

    @staticmethod
    def _entry(trace_path: Path) -> HistoryEntry:
        run_dir = trace_path.parent
        try:
            trace = load_trace(trace_path)
        except TraceIntegrityError as exc:
            return HistoryEntry(
                run_dir=run_dir,
                trace_path=trace_path,
                label=run_dir.name,
                state=None,
                integrity_error=str(exc),
                integrity_seq=exc.seq,
                duration_s=None,
            )
        except OSError as exc:
            return HistoryEntry(
                run_dir=run_dir,
                trace_path=trace_path,
                label=run_dir.name,
                state=None,
                integrity_error=f"trace could not be read: {exc}",
                integrity_seq=None,
                duration_s=None,
            )
        claimed = trace.footer.outcome if trace.footer is not None else None
        state = render_trace(trace, checker=recorded_checker_verdict(run_dir, claimed))
        return HistoryEntry(
            run_dir=run_dir,
            trace_path=trace_path,
            label=run_dir.name,
            state=state,
            integrity_error=None,
            integrity_seq=None,
            duration_s=_duration_s(state),
        )


def _entry_sort_key(entry: HistoryEntry) -> str:
    """Newest-first ordering key: start time, else file mtime."""
    if entry.state is not None:
        return entry.state.started_at
    try:
        mtime = entry.trace_path.stat().st_mtime
    except OSError:
        return ""
    return datetime.fromtimestamp(mtime, tz=UTC).isoformat()


def export_run(run_dir: Path, dest_root: Path) -> Path:
    """Write a run's audit bundle under ``dest_root``; return its path.

    The bundle (DESIGN §6.2) carries the run's own artefacts —
    trace, ledger, meter — plus the suite summary that records
    the run's evaluation, where one exists beside the run. Files
    are copied, never moved: the recorded run stays byte-identical.
    """
    if not (run_dir / TRACE_FILENAME).exists():
        raise FileNotFoundError(f"no trace in run directory {run_dir}")
    bundle = dest_root / run_dir.name
    bundle.mkdir(parents=True, exist_ok=True)
    for name in _BUNDLE_FILES:
        source = run_dir / name
        if source.exists():
            shutil.copy2(source, bundle / name)
    summary = run_dir.parent / "summary.json"
    if summary.exists():
        shutil.copy2(summary, bundle / "summary.json")
    return bundle


__all__ = [
    "TRACE_FILENAME",
    "HistoryEntry",
    "HistoryIndex",
    "TraceFollower",
    "export_run",
    "recorded_checker_verdict",
]
