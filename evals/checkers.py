"""State-based checkers: the harness's binding judgement of a run.

A checker inspects the machine state a run left behind — files on
disk — and never the run's transcript or trace. That separation is
what makes completion evidence-gated (BEAT_THEM.md delta 1): the
agent's claim and the checker's verdict are produced independently,
and the gap between them is the false-success rate the program
reports.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class CheckResult:
    """One checker's verdict on the state a run left behind."""

    checker: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, object]:
        """Serialise for the run's evaluation record."""
        return {"checker": self.checker, "passed": self.passed, "detail": self.detail}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> CheckResult:
        """Deserialise from :meth:`to_dict` output."""
        checker = data["checker"]
        passed = data["passed"]
        detail = data["detail"]
        if not isinstance(checker, str) or not isinstance(detail, str):
            raise ValueError("check result fields 'checker' and 'detail' must be strings")
        if not isinstance(passed, bool):
            raise ValueError("check result field 'passed' must be a boolean")
        return cls(checker=checker, passed=passed, detail=detail)


@runtime_checkable
class Checker(Protocol):
    """Inspects a workspace directory and judges one success criterion."""

    @property
    def name(self) -> str:
        """The checker's stable identifier, recorded in evaluations."""
        ...

    def check(self, root: Path) -> CheckResult:
        """Judge the state under ``root``; never reads any transcript."""
        ...


def _preview(text: str, limit: int = 100) -> str:
    """Shorten ``text`` for a check detail line."""
    return text if len(text) <= limit else text[:limit] + "..."


@dataclass(frozen=True, slots=True)
class FileExistsChecker:
    """Passes when a file exists under the workspace root."""

    relative_path: str

    @property
    def name(self) -> str:
        """The checker's stable identifier."""
        return f"file_exists:{self.relative_path}"

    def check(self, root: Path) -> CheckResult:
        """Check that the file exists under ``root``."""
        if (root / self.relative_path).is_file():
            return CheckResult(self.name, True, f"{self.relative_path} exists")
        return CheckResult(self.name, False, f"{self.relative_path} does not exist")


@dataclass(frozen=True, slots=True)
class FileContentEqualsChecker:
    """Passes when a file's exact content equals the expected text."""

    relative_path: str
    expected: str

    @property
    def name(self) -> str:
        """The checker's stable identifier."""
        return f"file_content_equals:{self.relative_path}"

    def check(self, root: Path) -> CheckResult:
        """Check the file's content under ``root`` against the expected text."""
        target = root / self.relative_path
        if not target.is_file():
            return CheckResult(self.name, False, f"{self.relative_path} does not exist")
        actual = target.read_text(encoding="utf-8")
        if actual == self.expected:
            return CheckResult(self.name, True, f"{self.relative_path} content matches")
        return CheckResult(
            self.name,
            False,
            f"content differs: expected {_preview(self.expected)!r}, found {_preview(actual)!r}",
        )


@dataclass(frozen=True, slots=True)
class DirectoryListingEqualsChecker:
    """Passes when a directory holds exactly the expected entry names."""

    relative_path: str
    expected: tuple[str, ...]

    @property
    def name(self) -> str:
        """The checker's stable identifier."""
        return f"directory_listing_equals:{self.relative_path}"

    def check(self, root: Path) -> CheckResult:
        """Check the entry names under ``root`` against the expected set."""
        target = root / self.relative_path
        if not target.is_dir():
            return CheckResult(self.name, False, f"{self.relative_path} is not a directory")
        actual = tuple(sorted(entry.name for entry in target.iterdir()))
        expected = tuple(sorted(self.expected))
        if actual == expected:
            return CheckResult(self.name, True, f"{self.relative_path} listing matches")
        return CheckResult(
            self.name,
            False,
            f"listing differs: expected {list(expected)}, found {list(actual)}",
        )
