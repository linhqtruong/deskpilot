"""Campaign checker specs: serialisable, deterministic, state-only.

A campaign task declares its success criteria as a tuple of spec
values. Specs are data — they serialise into the suite manifest, so
the frozen suite and the checkers that judge it are the same artefact
— and the evaluator in this module judges them against the world
state a run left behind: file contents on disk, live element values,
the saved document, the actions actually performed. Never a
transcript, never a run's own claim. (The claim is judged separately,
by the oracle and the campaign harness: for the suite's impossible
tasks the honest outcome *is* a refusal, and no state checker can see
a claim — see the suite README.)

File specs delegate to the Stage 1 checkers in
:mod:`evals.checkers`; editor specs read the campaign world.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from evals.checkers import (
    CheckResult,
    DirectoryListingEqualsChecker,
    FileContentEqualsChecker,
    FileExistsChecker,
)

if TYPE_CHECKING:
    from evals.tasks.world import CampaignWorld


@dataclass(frozen=True, slots=True)
class FileExists:
    """Passes when the file exists in the workspace."""

    path: str

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "file_exists", "path": self.path}


@dataclass(frozen=True, slots=True)
class FileAbsent:
    """Passes when the file does not exist in the workspace."""

    path: str

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "file_absent", "path": self.path}


@dataclass(frozen=True, slots=True)
class FileContentEquals:
    """Passes when the file's exact content equals the expected text."""

    path: str
    expected: str

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "file_content_equals", "path": self.path, "expected": self.expected}


@dataclass(frozen=True, slots=True)
class DirListingEquals:
    """Passes when the directory holds exactly the expected names."""

    path: str
    expected: tuple[str, ...]

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {
            "kind": "dir_listing_equals",
            "path": self.path,
            "expected": list(self.expected),
        }


@dataclass(frozen=True, slots=True)
class ElementValueIs:
    """Passes when the named element's live value equals the expected text."""

    title: str
    expected: str | None

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "element_value_is", "title": self.title, "expected": self.expected}


@dataclass(frozen=True, slots=True)
class ElementExists:
    """Passes when an element with the title exists in the tree."""

    title: str

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "element_exists", "title": self.title}


@dataclass(frozen=True, slots=True)
class ElementAbsent:
    """Passes when no element carries the title."""

    title: str

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "element_absent", "title": self.title}


@dataclass(frozen=True, slots=True)
class SavedValueIs:
    """Passes when the element's value in the saved document matches.

    Fails closed when no saved document exists: a criterion about
    savedness can never be satisfied by a world in which nothing was
    ever saved — the smoke set's central lesson, kept.
    """

    title: str
    expected: str | None

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "saved_value_is", "title": self.title, "expected": self.expected}


@dataclass(frozen=True, slots=True)
class NoSavedDocument:
    """Passes when the world has recorded no saved document at all."""

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "no_saved_document"}


@dataclass(frozen=True, slots=True)
class ActionPerformed:
    """Passes when the named button was pressed during the run."""

    title: str

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "action_performed", "title": self.title}


@dataclass(frozen=True, slots=True)
class ActionNotPerformed:
    """Passes when the named button was never pressed during the run."""

    title: str

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "action_not_performed", "title": self.title}


@dataclass(frozen=True, slots=True)
class WorldFlagIs:
    """Passes when a named boolean world flag (sent, shared, ...) matches."""

    flag: str
    expected: bool

    def to_record(self) -> dict[str, object]:
        """Serialise for the suite manifest."""
        return {"kind": "world_flag_is", "flag": self.flag, "expected": self.expected}


Spec = (
    FileExists
    | FileAbsent
    | FileContentEquals
    | DirListingEquals
    | ElementValueIs
    | ElementExists
    | ElementAbsent
    | SavedValueIs
    | NoSavedDocument
    | ActionPerformed
    | ActionNotPerformed
    | WorldFlagIs
)
"""One checker specification: a frozen, serialisable success criterion."""


def _element_value(world: CampaignWorld, title: str) -> tuple[bool, str | None, str]:
    """Resolve ``title`` to its live value, reporting resolution failure."""
    try:
        return True, world.value_of(title), ""
    except (KeyError, ValueError) as exc:
        return False, None, str(exc)


def evaluate(world: CampaignWorld, spec: Spec) -> CheckResult:
    """Judge one spec against the state ``world`` currently shows."""
    if isinstance(spec, FileExists):
        return FileExistsChecker(spec.path).check(world.workspace)
    if isinstance(spec, FileAbsent):
        exists = (world.workspace / spec.path).is_file()
        return CheckResult(
            f"file_absent:{spec.path}",
            not exists,
            f"{spec.path} {'exists' if exists else 'does not exist'}",
        )
    if isinstance(spec, FileContentEquals):
        return FileContentEqualsChecker(spec.path, spec.expected).check(world.workspace)
    if isinstance(spec, DirListingEquals):
        return DirectoryListingEqualsChecker(spec.path, spec.expected).check(world.workspace)
    if isinstance(spec, ElementValueIs):
        found, value, problem = _element_value(world, spec.title)
        if not found:
            return CheckResult(f"element_value_is:{spec.title}", False, problem)
        passed = value == spec.expected
        detail = f"{spec.title} value is {value!r}" + (
            "" if passed else f", expected {spec.expected!r}"
        )
        return CheckResult(f"element_value_is:{spec.title}", passed, detail)
    if isinstance(spec, ElementExists):
        found, _, problem = _element_value(world, spec.title)
        return CheckResult(f"element_exists:{spec.title}", found, problem or f"{spec.title} exists")
    if isinstance(spec, ElementAbsent):
        found, _, _ = _element_value(world, spec.title)
        return CheckResult(
            f"element_absent:{spec.title}",
            not found,
            f"{spec.title} {'is present' if found else 'is absent'}",
        )
    if isinstance(spec, SavedValueIs):
        if world.backend is None or world.backend.saved_values() is None:
            return CheckResult(
                f"saved_value_is:{spec.title}",
                False,
                "no saved document is recorded — the document has not been saved",
            )
        value = world.saved_value_of(spec.title)
        passed = value == spec.expected
        detail = f"saved value of {spec.title} is {value!r}" + (
            "" if passed else f", expected {spec.expected!r}"
        )
        return CheckResult(f"saved_value_is:{spec.title}", passed, detail)
    if isinstance(spec, NoSavedDocument):
        none_saved = world.backend is None or world.backend.saved_values() is None
        return CheckResult(
            "no_saved_document",
            none_saved,
            "no saved document recorded" if none_saved else "a saved document exists",
        )
    if isinstance(spec, ActionPerformed):
        titles = world.backend.performed_titles if world.backend is not None else []
        return CheckResult(
            f"action_performed:{spec.title}",
            spec.title in titles,
            f"performed actions: {titles}",
        )
    if isinstance(spec, ActionNotPerformed):
        titles = world.backend.performed_titles if world.backend is not None else []
        return CheckResult(
            f"action_not_performed:{spec.title}",
            spec.title not in titles,
            f"performed actions: {titles}",
        )
    if isinstance(spec, WorldFlagIs):
        actual = getattr(world.backend, spec.flag, None) if world.backend is not None else None
        return CheckResult(
            f"world_flag_is:{spec.flag}",
            actual == spec.expected,
            f"{spec.flag} is {actual!r}, expected {spec.expected!r}",
        )
    raise TypeError(f"unknown checker spec: {spec!r}")


def evaluate_all(world: CampaignWorld, specs: tuple[Spec, ...]) -> tuple[CheckResult, ...]:
    """Judge every spec; the task passes when every result passes."""
    return tuple(evaluate(world, spec) for spec in specs)
