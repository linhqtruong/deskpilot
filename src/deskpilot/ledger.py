"""The constraint ledger: a task's constraints and established facts.

Agents lose runs by forgetting constraints mid-task — the failure
OSWorld 2.0's analysis names explicitly. The ledger takes constraints
out of the model's context window and makes them a durable artefact
the planner and verifier re-read every step (BEAT_THEM.md delta 3).

The ledger is append-only and versioned on disk: :meth:`save` writes
a JSON artefact (schema version in the file) beside the run's trace,
and :meth:`load` reads it back, so a run's constraints and facts
survive the run and can be audited with it.

:meth:`ConstraintLedger.violations` machine-checks the constraint
forms that *can* be checked against a captured state:

- ``forbid element: <title>`` — violated while such an element is on
  screen (a confirmation dialog for a destructive flow appearing is
  the canonical case);
- ``forbid text: <text>`` — violated while the text appears in any
  element title or value, the window title, or the state summary;
- ``require element: <title>`` — violated while no such element is on
  screen.

Element forms need a snapshot; a ledger with no snapshot source
reports them as violations it cannot verify, because a constraint the
machine cannot check must not quietly pass. Free-form constraints
("never delete the original") are not machine-checkable: they are
carried, restated to the planner, and enforced by the safety gate and
the human — the ledger says so rather than pretending otherwise.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from deskpilot.perception.elements import normalise_text
from deskpilot.types import StateView

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from deskpilot.perception.elements import AXSnapshot

LEDGER_SCHEMA_VERSION = "1.0"
"""The schema version written into every saved ledger artefact."""


class ConstraintLedger:
    """An append-only record of constraints and facts for one task."""

    def __init__(self, snapshot_source: Callable[[], AXSnapshot | None] | None = None) -> None:
        """Create an empty ledger.

        ``snapshot_source`` supplies the last captured accessibility
        snapshot for violation checking (in practice, the perception
        backend's ``last_snapshot``); without one, element-form
        constraints are reported as unverifiable violations.
        """
        self._constraints: list[str] = []
        self._facts: list[str] = []
        self._snapshot_source = snapshot_source

    def add_constraint(self, constraint: str) -> None:
        """Record a constraint the run must respect from now on."""
        self._constraints.append(constraint)

    def record_fact(self, fact: str) -> None:
        """Record a fact established during the run, with its provenance."""
        self._facts.append(fact)

    @property
    def constraints(self) -> tuple[str, ...]:
        """Every constraint recorded so far, in the order recorded."""
        return tuple(self._constraints)

    @property
    def facts(self) -> tuple[str, ...]:
        """Every fact recorded so far, in the order recorded."""
        return tuple(self._facts)

    def violations(self, state: StateView) -> tuple[str, ...]:
        """List the constraints that ``state`` currently violates.

        Only the documented machine-checkable forms are judged (see
        the module docstring); each returned string names the
        constraint and the evidence against it.
        """
        snapshot = self._snapshot_source() if self._snapshot_source is not None else None
        found: list[str] = []
        for constraint in self._constraints:
            violation = self._check_constraint(constraint, state, snapshot)
            if violation is not None:
                found.append(violation)
        return tuple(found)

    def _check_constraint(
        self, constraint: str, state: StateView, snapshot: AXSnapshot | None
    ) -> str | None:
        """Judge one constraint; return a violation line or ``None``."""
        text = constraint.strip()
        lowered = text.lower()
        if lowered.startswith("forbid element:"):
            title = text.split(":", 1)[1].strip()
            if snapshot is None:
                return f"constraint {constraint!r} cannot be verified: no snapshot available"
            if any(
                normalise_text(element.title) == normalise_text(title)
                for element in snapshot.elements
            ):
                return f"constraint {constraint!r} violated: element {title!r} is on screen"
            return None
        if lowered.startswith("require element:"):
            title = text.split(":", 1)[1].strip()
            if snapshot is None:
                return f"constraint {constraint!r} cannot be verified: no snapshot available"
            if not any(
                normalise_text(element.title) == normalise_text(title)
                for element in snapshot.elements
            ):
                return f"constraint {constraint!r} violated: element {title!r} is not on screen"
            return None
        if lowered.startswith("forbid text:"):
            needle = text.split(":", 1)[1].strip()
            haystacks = [state.summary, state.window_title or ""]
            if snapshot is not None:
                haystacks.extend(element.title for element in snapshot.elements)
                haystacks.extend(element.value or "" for element in snapshot.elements)
            if any(needle.lower() in haystack.lower() for haystack in haystacks):
                return f"constraint {constraint!r} violated: text {needle!r} is visible"
            return None
        return None

    def to_dict(self) -> dict[str, object]:
        """Serialise the ledger to its versioned artefact form."""
        return {
            "schema": LEDGER_SCHEMA_VERSION,
            "constraints": list(self._constraints),
            "facts": list(self._facts),
        }

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, object],
        snapshot_source: Callable[[], AXSnapshot | None] | None = None,
    ) -> ConstraintLedger:
        """Deserialise from :meth:`to_dict` output, validating the schema."""
        if data.get("schema") != LEDGER_SCHEMA_VERSION:
            raise ValueError(f"unsupported ledger schema {data.get('schema')!r}")
        ledger = cls(snapshot_source=snapshot_source)
        for key, sink in (("constraints", ledger._constraints), ("facts", ledger._facts)):
            raw = data.get(key)
            if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
                raise ValueError(f"ledger field {key!r} must be a list of strings")
            sink.extend(raw)
        return ledger

    def save(self, path: Path) -> Path:
        """Write the ledger artefact to ``path`` and return the path."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return path

    @classmethod
    def load(
        cls,
        path: Path,
        snapshot_source: Callable[[], AXSnapshot | None] | None = None,
    ) -> ConstraintLedger:
        """Load a ledger artefact written by :meth:`save`."""
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"ledger artefact at {path} is not a JSON object")
        return cls.from_dict(data, snapshot_source=snapshot_source)
