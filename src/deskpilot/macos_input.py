"""Raw synthetic input for macOS: CGEvent mouse and keyboard.

The fallback hands of the executor, used only for targets the
accessibility tree cannot address. Events are posted to the HID event
tap, so they are indistinguishable from physical input to the
receiving application — which is exactly why raw input sits behind
the executor's guards and the safety gate, and why every dispatch is
traced by the caller.

Text is typed with ``CGEventKeyboardSetUnicodeString`` so it does not
depend on the user's keyboard layout; key combinations use the
standard ANSI virtual keycodes. Like the AX backend, this module
imports its frameworks lazily and requires the process to hold the
macOS Accessibility permission for events to be delivered.
"""

from __future__ import annotations

from typing import Any

_KEYCODES: dict[str, int] = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
    "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15,
    "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22,
    "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29,
    "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36,
    "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43,
    "/": 44, "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49,
    "`": 50, "delete": 51, "escape": 53, "f1": 122, "f2": 120,
    "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "left": 123,
    "right": 124, "down": 125, "up": 126, "enter": 36, "esc": 53,
}  # fmt: skip


def _modifier_flags(quartz: Any, names: list[str]) -> int:
    """Combine Quartz event-flag masks for the named modifiers."""
    flags = 0
    for name in names:
        if name in ("cmd", "command"):
            flags |= quartz.kCGEventFlagMaskCommand
        elif name == "shift":
            flags |= quartz.kCGEventFlagMaskShift
        elif name in ("option", "alt"):
            flags |= quartz.kCGEventFlagMaskAlternate
        elif name in ("ctrl", "control"):
            flags |= quartz.kCGEventFlagMaskControl
        else:
            raise ValueError(f"unknown modifier {name!r}")
    return flags


class QuartzRawInput:
    """A :class:`~deskpilot.executor.RawInputBackend` posting CGEvents."""

    def _post_mouse(self, event_type: int, x: int, y: int) -> None:
        import Quartz

        event = Quartz.CGEventCreateMouseEvent(None, event_type, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def move_to(self, x: int, y: int) -> None:
        """Move the pointer to ``(x, y)``."""
        import Quartz

        self._post_mouse(Quartz.kCGEventMouseMoved, x, y)

    def click(self, x: int, y: int) -> None:
        """Click the left button at ``(x, y)``."""
        import Quartz

        self._post_mouse(Quartz.kCGEventLeftMouseDown, x, y)
        self._post_mouse(Quartz.kCGEventLeftMouseUp, x, y)

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        """Drag from ``(x1, y1)`` to ``(x2, y2)`` in a few steps."""
        import Quartz

        self._post_mouse(Quartz.kCGEventLeftMouseDown, x1, y1)
        steps = 5
        for step in range(1, steps):
            x = int(x1 + (x2 - x1) * step / steps)
            y = int(y1 + (y2 - y1) * step / steps)
            self._post_mouse(Quartz.kCGEventLeftMouseDragged, x, y)
        self._post_mouse(Quartz.kCGEventLeftMouseUp, x2, y2)

    def scroll(self, x: int, y: int, delta_y: int) -> None:
        """Scroll vertically by ``delta_y`` at ``(x, y)``."""
        import Quartz

        event = Quartz.CGEventCreateScrollWheelEvent(
            None, Quartz.kCGScrollEventUnitPixel, 1, delta_y
        )
        Quartz.CGEventSetLocation(event, (x, y))
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def type_text(self, text: str) -> None:
        """Type ``text`` as layout-independent unicode key events."""
        import Quartz

        for char in text:
            if char == "\n":
                self.key_press("return")
                continue
            for key_down in (True, False):
                event = Quartz.CGEventCreateKeyboardEvent(None, 0, key_down)
                Quartz.CGEventKeyboardSetUnicodeString(event, 1, char)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def key_press(self, keys: str) -> None:
        """Press a combination like ``"cmd+s"`` or a single key name."""
        import Quartz

        parts = [part.strip().lower() for part in keys.split("+") if part.strip()]
        if not parts:
            raise ValueError("key_press needs at least one key")
        key = parts[-1]
        modifiers = parts[:-1]
        if key not in _KEYCODES:
            raise ValueError(f"unknown key {key!r} in combination {keys!r}")
        flags = _modifier_flags(Quartz, modifiers)
        for key_down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, _KEYCODES[key], key_down)
            if flags:
                Quartz.CGEventSetFlags(event, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
