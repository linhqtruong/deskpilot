"""The vision perception provider: screenshots as trace artifacts.

The fallback layer. A capture writes a PNG into the provider's
artifact directory and returns a :class:`~deskpilot.types.StateView`
whose ``screenshot_ref`` names the file — screenshots are referenced
by the trace, never inlined into it, so traces stay small and the
images stay inspectable. Coordinate grounding within a screenshot
needs a vision model behind the grounder; that lands in Stage 3, and
:meth:`VisionProvider.ground` says so rather than guessing.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Protocol, runtime_checkable

from deskpilot.types import StateView


@runtime_checkable
class ScreenshotBackend(Protocol):
    """Writes a screenshot of the screen (or a region) to a PNG file."""

    def capture_png(self, path: Path, *, region: tuple[int, int, int, int] | None = None) -> None:
        """Capture to ``path``; ``region`` is ``(x, y, width, height)``."""
        ...


class ScreencaptureBackend:
    """A :class:`ScreenshotBackend` over the macOS ``screencapture`` tool."""

    def capture_png(self, path: Path, *, region: tuple[int, int, int, int] | None = None) -> None:
        """Capture the screen (or ``region``) to ``path`` as a PNG."""
        command = ["/usr/sbin/screencapture", "-x", "-t", "png"]
        if region is not None:
            x, y, width, height = region
            command += ["-R", f"{x},{y},{width},{height}"]
        command.append(str(path))
        subprocess.run(command, check=True, timeout=30, capture_output=True)


class VisionProvider:
    """Captures screenshots into an artifact directory."""

    def __init__(
        self,
        artifact_dir: Path,
        backend: ScreenshotBackend | None = None,
    ) -> None:
        """Bind the provider to its artifact directory and backend."""
        self._artifact_dir = artifact_dir
        self._backend = backend if backend is not None else ScreencaptureBackend()
        self._counter = 0

    @property
    def artifact_dir(self) -> Path:
        """The directory screenshot artifacts are written to."""
        return self._artifact_dir

    def capture(self) -> StateView:
        """Capture a screenshot as a state view referencing the artifact."""
        self._artifact_dir.mkdir(parents=True, exist_ok=True)
        self._counter += 1
        path = self._artifact_dir / f"screenshot-{self._counter:04d}.png"
        self._backend.capture_png(path)
        return StateView(
            ax_revision=0,
            screenshot_ref=str(path),
            summary=f"screenshot captured to {path.name} (vision fallback)",
        )

    def ground(self, screenshot_ref: str, target: str) -> tuple[int, int]:
        """Locate ``target`` in the screenshot named by ``screenshot_ref``.

        Grounding is a model task: it lands with the grounder and the
        vision model provider in Stage 3. Until then this raises, as
        the Stage 0 contract requires — a guessed coordinate is worse
        than an honest refusal.
        """
        raise NotImplementedError(
            "VisionProvider.ground is implemented in Stage 3 (vision grounding)"
        )
