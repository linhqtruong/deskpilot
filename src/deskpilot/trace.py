"""Hash-chained, append-only run traces: the trace format (schema).

A trace is the single source of truth for a run (README design
principle 10) and the raw material of Paper 03. The format is JSON
Lines — one envelope per line:

``{"schema": ..., "seq": int, "kind": ..., "prev_hash": ..., "hash": ..., "payload": {...}}``

Every record's ``hash`` is the SHA-256 of the canonical JSON of its
sequence number, kind, previous hash and payload, so the records form
a chain: editing, reordering or deleting any record invalidates every
hash after it. The first record is the run header, the last — in a
sealed trace — the run footer; everything between is a step record.

This module fixes the schema (record types and the chain rule) and
implements the recorder that writes traces and the loader that verifies
them on read. The replay tool lives in :mod:`deskpilot.replay`; the
state-based checkers that judge a trace's claims live in the eval
harness (:mod:`evals.checkers`).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from io import TextIOWrapper
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.types import CostAccounting, FailureLabel, Outcome

if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import TracebackType

TRACE_SCHEMA_VERSION = "1.0"
"""The trace schema version written into every envelope."""

GENESIS_HASH = "0" * 64
"""The ``prev_hash`` of a trace's first record: the chain's anchor."""

RECORD_KINDS = ("header", "step", "footer")
"""The legal envelope kinds, in the order a trace may contain them."""


class TraceIntegrityError(Exception):
    """A trace failed structural or hash-chain verification."""

    def __init__(self, message: str, *, seq: int | None = None) -> None:
        """Create the error, optionally naming the offending record."""
        super().__init__(message)
        self.seq = seq


def _field_str(data: Mapping[str, object], key: str) -> str:
    """Read a required string field from a record payload."""
    value = data[key]
    if not isinstance(value, str):
        raise ValueError(f"field {key!r} must be a string, got {type(value).__name__}")
    return value


def _field_opt_str(data: Mapping[str, object], key: str) -> str | None:
    """Read an optional string field from a record payload."""
    value = data[key]
    if value is not None and not isinstance(value, str):
        raise ValueError(f"field {key!r} must be a string or null, got {value!r}")
    return value


def _field_opt_int(data: Mapping[str, object], key: str) -> int | None:
    """Read an optional integer field from a record payload."""
    value = data[key]
    if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
        raise ValueError(f"field {key!r} must be an integer or null, got {value!r}")
    return value


def _field_opt_bool(data: Mapping[str, object], key: str) -> bool | None:
    """Read an optional boolean field from a record payload."""
    value = data[key]
    if value is not None and not isinstance(value, bool):
        raise ValueError(f"field {key!r} must be a boolean or null, got {value!r}")
    return value


def _field_bool(data: Mapping[str, object], key: str) -> bool:
    """Read a required boolean field from a record payload."""
    value = data[key]
    if not isinstance(value, bool):
        raise ValueError(f"field {key!r} must be a boolean, got {value!r}")
    return value


def _field_mapping(data: Mapping[str, object], key: str) -> Mapping[str, object]:
    """Read a required object field from a record payload."""
    value = data[key]
    if not isinstance(value, dict):
        raise ValueError(f"field {key!r} must be an object, got {type(value).__name__}")
    return value


def _field_str_mapping(data: Mapping[str, object], key: str) -> dict[str, str]:
    """Read a required string-to-string object field from a payload."""
    raw = _field_mapping(data, key)
    result: dict[str, str] = {}
    for k, v in raw.items():
        if not isinstance(v, str):
            raise ValueError(f"field {key!r}[{k!r}] must be a string, got {v!r}")
        result[k] = v
    return result


def record_hash(seq: int, kind: str, prev_hash: str, payload: Mapping[str, object]) -> str:
    """Compute the chain hash of one record from its canonical form."""
    material = {
        "kind": kind,
        "payload": payload,
        "prev_hash": prev_hash,
        "schema": TRACE_SCHEMA_VERSION,
        "seq": seq,
    }
    canonical = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class RunHeader:
    """The first record of a trace: what ran, where, and under what config."""

    task_id: str
    instruction: str
    provider_id: str
    model_id: str
    host: str
    started_at: str
    config: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        """Serialise to the payload stored in the trace envelope."""
        return {
            "task_id": self.task_id,
            "instruction": self.instruction,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "host": self.host,
            "started_at": self.started_at,
            "config": dict(self.config),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> RunHeader:
        """Deserialise from :meth:`to_dict` output."""
        return cls(
            task_id=_field_str(data, "task_id"),
            instruction=_field_str(data, "instruction"),
            provider_id=_field_str(data, "provider_id"),
            model_id=_field_str(data, "model_id"),
            host=_field_str(data, "host"),
            started_at=_field_str(data, "started_at"),
            config=_field_str_mapping(data, "config"),
        )


@dataclass(frozen=True, slots=True)
class StepRecord:
    """One perceive-plan-act-verify step of a run."""

    step_index: int
    state_summary: str = ""
    ax_revision: int | None = None
    plan_instruction: str = ""
    target_description: str | None = None
    grounding_layer: str | None = None
    grounding_path: str | None = None
    action_kind: str | None = None
    action_description: str = ""
    diff_changed: bool = False
    diff_summary: str = ""
    verdict_passed: bool | None = None
    verdict_reason: str = ""
    cost: CostAccounting = field(default_factory=CostAccounting)

    def to_dict(self) -> dict[str, object]:
        """Serialise to the payload stored in the trace envelope."""
        return {
            "step_index": self.step_index,
            "state_summary": self.state_summary,
            "ax_revision": self.ax_revision,
            "plan_instruction": self.plan_instruction,
            "target_description": self.target_description,
            "grounding_layer": self.grounding_layer,
            "grounding_path": self.grounding_path,
            "action_kind": self.action_kind,
            "action_description": self.action_description,
            "diff_changed": self.diff_changed,
            "diff_summary": self.diff_summary,
            "verdict_passed": self.verdict_passed,
            "verdict_reason": self.verdict_reason,
            "cost": self.cost.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> StepRecord:
        """Deserialise from :meth:`to_dict` output."""
        step = data["step_index"]
        if isinstance(step, bool) or not isinstance(step, int):
            raise ValueError(f"field 'step_index' must be an integer, got {step!r}")
        return cls(
            step_index=step,
            state_summary=_field_str(data, "state_summary"),
            ax_revision=_field_opt_int(data, "ax_revision"),
            plan_instruction=_field_str(data, "plan_instruction"),
            target_description=_field_opt_str(data, "target_description"),
            grounding_layer=_field_opt_str(data, "grounding_layer"),
            # Traces sealed before resolution paths were recorded carry
            # no such key; they load with the path unknown, not an error.
            grounding_path=(
                _field_opt_str(data, "grounding_path") if "grounding_path" in data else None
            ),
            action_kind=_field_opt_str(data, "action_kind"),
            action_description=_field_str(data, "action_description"),
            diff_changed=_field_bool(data, "diff_changed"),
            diff_summary=_field_str(data, "diff_summary"),
            verdict_passed=_field_opt_bool(data, "verdict_passed"),
            verdict_reason=_field_str(data, "verdict_reason"),
            cost=CostAccounting.from_dict(_field_mapping(data, "cost")),
        )


@dataclass(frozen=True, slots=True)
class RunFooter:
    """The last record of a sealed trace: the run's claimed outcome.

    The outcome here is the agent loop's *claim*. Whether the claim is
    true is decided by the harness's state-based checkers, recorded in
    the run's evaluation — never in the trace itself.
    """

    outcome: Outcome
    steps_taken: int
    cost: CostAccounting
    failure: FailureLabel | None = None
    finished_at: str = ""

    def to_dict(self) -> dict[str, object]:
        """Serialise to the payload stored in the trace envelope."""
        return {
            "outcome": self.outcome.value,
            "steps_taken": self.steps_taken,
            "cost": self.cost.to_dict(),
            "failure": self.failure.to_dict() if self.failure is not None else None,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> RunFooter:
        """Deserialise from :meth:`to_dict` output."""
        steps = data["steps_taken"]
        if isinstance(steps, bool) or not isinstance(steps, int):
            raise ValueError(f"field 'steps_taken' must be an integer, got {steps!r}")
        failure_raw = data["failure"]
        failure = (
            FailureLabel.from_dict(_field_mapping(data, "failure"))
            if failure_raw is not None
            else None
        )
        return cls(
            outcome=Outcome(_field_str(data, "outcome")),
            steps_taken=steps,
            cost=CostAccounting.from_dict(_field_mapping(data, "cost")),
            failure=failure,
            finished_at=_field_str(data, "finished_at"),
        )


class TraceRecorder:
    """Writes one run's trace, hash-chaining every record as it lands.

    A recorder is single-use: :meth:`start` opens the file and writes
    the run header, :meth:`append_step` adds step records, and
    :meth:`seal` closes the trace with the run footer. Every record is
    flushed as it is written, so an interrupted run leaves a valid
    unsealed prefix on disk rather than a corrupt file.
    """

    def __init__(self, path: Path) -> None:
        """Bind the recorder to the trace file it will write."""
        self._path = path
        self._file: TextIOWrapper | None = None
        self._seq = 0
        self._prev_hash = GENESIS_HASH
        self._step_count = 0
        self._sealed = False

    @property
    def path(self) -> Path:
        """The trace file this recorder writes."""
        return self._path

    @property
    def step_count(self) -> int:
        """How many step records have been appended so far."""
        return self._step_count

    def start(self, header: RunHeader) -> None:
        """Open the trace file and write the run header."""
        if self._file is not None:
            raise RuntimeError("trace recorder is already started")
        if self._sealed:
            raise RuntimeError("trace recorder is single-use and already sealed")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self._path.open("w", encoding="utf-8", newline="\n")
        self._append("header", header.to_dict())

    def append_step(self, step: StepRecord) -> str:
        """Append one step record and return its chain hash."""
        digest = self._append("step", step.to_dict())
        self._step_count += 1
        return digest

    def seal(self, footer: RunFooter) -> Path:
        """Append the run footer, close the file, and return its path."""
        self._append("footer", footer.to_dict())
        self._sealed = True
        self.close()
        return self._path

    def close(self) -> None:
        """Close the trace file without sealing it (idempotent)."""
        if self._file is not None:
            self._file.close()
            self._file = None

    def __enter__(self) -> TraceRecorder:
        """Enter the context: the recorder itself."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Exit the context, closing the file; sealing stays explicit."""
        self.close()

    def _append(self, kind: str, payload: Mapping[str, object]) -> str:
        if self._sealed:
            raise RuntimeError("trace is already sealed")
        if self._file is None:
            raise RuntimeError("trace recorder is not open; call start() first")
        digest = record_hash(self._seq, kind, self._prev_hash, payload)
        envelope = {
            "schema": TRACE_SCHEMA_VERSION,
            "seq": self._seq,
            "kind": kind,
            "prev_hash": self._prev_hash,
            "hash": digest,
            "payload": payload,
        }
        line = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self._file.write(line + "\n")
        self._file.flush()
        self._prev_hash = digest
        self._seq += 1
        return digest


@dataclass(frozen=True, slots=True)
class Trace:
    """A loaded trace whose structure and hash chain verified in full."""

    header: RunHeader
    steps: tuple[StepRecord, ...]
    footer: RunFooter | None

    @property
    def sealed(self) -> bool:
        """Whether the trace ends with a footer — a finished run."""
        return self.footer is not None


def _parse_envelope(
    line: str, seq: int, expected_prev_hash: str
) -> tuple[str, Mapping[str, object], str]:
    """Parse and chain-verify one envelope line.

    Returns the record kind, its payload and its hash. Raises
    :class:`TraceIntegrityError` naming ``seq`` on any violation.
    """
    try:
        raw = json.loads(line)
    except json.JSONDecodeError as exc:
        raise TraceIntegrityError(f"record is not valid JSON: {exc}", seq=seq) from exc
    if not isinstance(raw, dict):
        raise TraceIntegrityError("record envelope is not a JSON object", seq=seq)
    if raw.get("schema") != TRACE_SCHEMA_VERSION:
        raise TraceIntegrityError(f"unsupported trace schema {raw.get('schema')!r}", seq=seq)
    if raw.get("seq") != seq or isinstance(raw.get("seq"), bool):
        raise TraceIntegrityError(f"record sequence is {raw.get('seq')!r}, expected {seq}", seq=seq)
    kind = raw.get("kind")
    if kind not in RECORD_KINDS:
        raise TraceIntegrityError(f"unknown record kind {kind!r}", seq=seq)
    if raw.get("prev_hash") != expected_prev_hash:
        raise TraceIntegrityError("prev_hash does not continue the chain", seq=seq)
    payload = raw.get("payload")
    if not isinstance(payload, dict):
        raise TraceIntegrityError("record payload is not a JSON object", seq=seq)
    digest = raw.get("hash")
    if not isinstance(digest, str) or digest != record_hash(seq, kind, expected_prev_hash, payload):
        raise TraceIntegrityError("record hash does not match its contents", seq=seq)
    return kind, payload, digest


def load_trace(path: Path) -> Trace:
    """Load ``path`` and verify its structure and hash chain in full.

    Verification covers the schema version, the record sequence, the
    kind ordering (one header first, steps, at most one footer, last)
    and every link of the hash chain. Any violation raises
    :class:`TraceIntegrityError` naming the offending record — a trace
    that cannot be verified is never partially trusted.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        raise TraceIntegrityError("trace file is empty", seq=0)
    header: RunHeader | None = None
    steps: list[StepRecord] = []
    footer: RunFooter | None = None
    prev_hash = GENESIS_HASH
    for seq, line in enumerate(lines):
        kind, payload, prev_hash = _parse_envelope(line, seq, prev_hash)
        if footer is not None:
            raise TraceIntegrityError("record found after the run footer", seq=seq)
        try:
            if kind == "header":
                if header is not None:
                    raise TraceIntegrityError("trace has more than one header", seq=seq)
                header = RunHeader.from_dict(payload)
            elif kind == "step":
                if header is None:
                    raise TraceIntegrityError("step record before the header", seq=seq)
                steps.append(StepRecord.from_dict(payload))
            else:
                if header is None:
                    raise TraceIntegrityError("footer record before the header", seq=seq)
                footer = RunFooter.from_dict(payload)
        except ValueError as exc:
            raise TraceIntegrityError(f"invalid {kind} payload: {exc}", seq=seq) from exc
    if header is None:
        raise TraceIntegrityError("trace has no run header", seq=0)
    return Trace(header=header, steps=tuple(steps), footer=footer)
