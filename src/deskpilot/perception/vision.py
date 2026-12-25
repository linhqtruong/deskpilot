"""The vision perception provider: screenshots as trace artifacts.

The fallback layer. A capture writes a PNG into the provider's
artifact directory and returns a :class:`~deskpilot.types.StateView`
whose ``screenshot_ref`` names the file — screenshots are referenced
by the trace, never inlined into it, so traces stay small and the
images stay inspectable.

Coordinate grounding within a screenshot is a model task, and Stage 3
implements it as one: :meth:`VisionProvider.ground` asks the attached
model provider to locate the target and parses a strict JSON reply.
The provider is attached by configuration (the loop's wiring decides
which brain grounds), never hard-wired here. Without a model the
method refuses — a guessed coordinate is worse than an honest
refusal. One limit is stated plainly: the provider interface is
text-based, so the model receives the screenshot's reference and the
target description; a provider whose channel carries the image bytes
themselves is a transport upgrade behind the same interface, not a
change to this contract.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from deskpilot.providers.base import ChatMessage, parse_json_object
from deskpilot.types import StateView

if TYPE_CHECKING:
    from deskpilot.providers.base import ModelProvider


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


_GROUNDING_SYSTEM = """\
You are the vision grounding component of a desktop automation agent.
Given a screenshot reference and a target description, reply with
exactly one JSON object: {"x": <integer>, "y": <integer>} — the pixel
coordinates of the centre of the target in the screenshot. If the
target is not visible, reply {"x": -1, "y": -1}."""


class VisionProvider:
    """Captures screenshots into an artifact directory; grounds in them."""

    def __init__(
        self,
        artifact_dir: Path,
        backend: ScreenshotBackend | None = None,
        *,
        model: ModelProvider | None = None,
    ) -> None:
        """Bind the provider to its artifact directory and backend.

        ``model`` is the provider grounding asks; it is configuration,
        supplied by the wiring, and may be attached later with
        :meth:`attach_model`. Captures never need it — only
        :meth:`ground` does.
        """
        self._artifact_dir = artifact_dir
        self._backend = backend if backend is not None else ScreencaptureBackend()
        self._model = model
        self._counter = 0

    @property
    def artifact_dir(self) -> Path:
        """The directory screenshot artifacts are written to."""
        return self._artifact_dir

    def attach_model(self, model: ModelProvider) -> None:
        """Attach the model provider grounding will ask."""
        self._model = model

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

        Asks the attached model provider and parses its JSON reply.
        Raises :class:`RuntimeError` when no model is attached, when
        the provider fails, when the reply is not a JSON object with
        integer coordinates, or when the model reports the target is
        not visible (negative coordinates) — every failure is a
        refusal with a reason, never a guessed point.
        """
        if self._model is None:
            raise RuntimeError(
                "vision grounding requires a model provider; this VisionProvider was "
                "constructed without one (grounding models are attached by configuration)"
            )
        if not self._model.capabilities.grounding:
            raise RuntimeError(
                f"model {self._model.capabilities.model_id!r} does not declare a grounding "
                "capability (model-swap contract, BEAT_THEM.md delta 10)"
            )
        completion = self._model.complete(
            [
                ChatMessage(role="system", content=_GROUNDING_SYSTEM),
                ChatMessage(
                    role="user",
                    content=f"Screenshot: {screenshot_ref}\nTarget: {target}",
                ),
            ]
        )
        try:
            data = parse_json_object(completion.text)
        except ValueError as exc:
            raise RuntimeError(
                f"vision model reply is not a JSON coordinate object: {exc}"
            ) from exc
        x, y = data.get("x"), data.get("y")
        if (
            isinstance(x, bool)
            or isinstance(y, bool)
            or not isinstance(x, int)
            or not isinstance(y, int)
        ):
            raise RuntimeError(f"vision model reply coordinates are not integers: {data!r}")
        if x < 0 or y < 0:
            raise RuntimeError(f"vision model reports {target!r} is not visible in the screenshot")
        return (x, y)
