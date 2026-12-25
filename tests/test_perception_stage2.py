"""Stage 2 perception tests: walker, fake backend, service, vision.

Everything here runs against the scripted fake backend — the suite
never needs a live GUI, a fact the stage's design exists to guarantee.
"""

from pathlib import Path

import pytest

from deskpilot.perception.ax import AXTreeProvider, walk_ax_tree
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.perception.service import PerceptionService
from deskpilot.perception.vision import VisionProvider

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def sample_tree() -> FakeAXNode:
    return FakeAXNode(
        role="AXWindow",
        title="Demo",
        children=[
            FakeAXNode(role="AXTextArea", title="Body", value=""),
            FakeAXNode(
                role="AXGroup",
                children=[
                    FakeAXNode(
                        role="AXButton",
                        title="Save",
                        actions=("AXPress",),
                        frame=(10.0, 10.0, 50.0, 20.0),
                    ),
                    FakeAXNode(role="AXButton", title="Cancel", actions=("AXPress",)),
                ],
            ),
        ],
    )


def test_walk_assigns_stable_handles_and_fields():
    elements, truncated = walk_ax_tree(sample_tree())
    assert not truncated
    assert [e.handle for e in elements] == ["w", "w/0", "w/1", "w/1/0", "w/1/1"]
    save = elements[3]
    assert save.role == "AXButton"
    assert save.title == "Save"
    assert save.actions == ("AXPress",)
    assert save.frame is not None
    assert save.frame.centre == (35, 20)
    assert save.depth == 2
    assert save.child_count == 0
    assert elements[0].child_count == 2


def test_walk_respects_the_node_budget():
    elements, truncated = walk_ax_tree(sample_tree(), node_budget=3)
    assert truncated
    assert len(elements) == 3


def test_snapshot_revision_is_stable_and_change_sensitive():
    text_area = FakeAXNode(role="AXTextArea", title="Body", value="")
    save = FakeAXNode(role="AXButton", title="Save", actions=("AXPress",))
    tree = FakeAXNode(role="AXWindow", title="Demo", children=[text_area, save])
    backend = FakeAXBackend(tree)
    first = backend.capture_snapshot()
    assert backend.capture_snapshot().revision == first.revision
    assert backend.current_revision() == first.revision

    text_area.assign_value("typed text")
    assert backend.current_revision() != first.revision

    backend.capture_snapshot()
    stable = backend.current_revision()
    save.rename("Save now")
    assert backend.current_revision() != stable


def test_snapshot_state_view_and_lookup():
    backend = FakeAXBackend(sample_tree())
    snapshot = backend.capture_snapshot()
    view = snapshot.state_view()
    assert view.frontmost_app == "FakeApp"
    assert view.window_title == "Fake Window"
    assert view.element_count == 5
    assert view.ax_revision == snapshot.revision
    assert "FakeApp" in view.summary
    save = snapshot.find(role="AXButton", title="Save")
    assert save is not None and save.handle == "w/1/0"
    assert snapshot.element("w/9") is None


def test_fake_backend_records_actions_and_refuses_unknown_handles():
    backend = FakeAXBackend(sample_tree())
    backend.capture_snapshot()
    backend.perform_action("w/1/0", "AXPress")
    backend.set_value("w/0", "hello")
    backend.focus("w/0")
    assert backend.performed == [("w/1/0", "AXPress")]
    assert backend.value_sets == [("w/0", "hello")]
    assert backend.focused_handles == ["w/0"]
    live = backend.live_element("w/0")
    assert live is not None and live.value == "hello" and live.focused
    with pytest.raises(KeyError):
        backend.perform_action("w/7", "AXPress")
    with pytest.raises(KeyError):
        backend.perform_action("w/1/0", "AXDelete")


def test_fake_backend_live_element_tracks_removal():
    tree = sample_tree()
    backend = FakeAXBackend(tree)
    backend.capture_snapshot()
    assert backend.live_element("w/1/1") is not None
    del tree.children_list[1].children_list[1]
    assert backend.live_element("w/1/1") is None


class _StubScreenshotBackend:
    def __init__(self):
        self.calls = 0

    def capture_png(self, path, *, region=None):
        self.calls += 1
        path.write_bytes(PNG_BYTES)


class _StubProvider:
    def __init__(self, view):
        self._view = view
        self.calls = 0

    def capture(self):
        self.calls += 1
        return self._view


def test_vision_provider_writes_png_artifacts(tmp_path: Path):
    stub = _StubScreenshotBackend()
    provider = VisionProvider(tmp_path, backend=stub)
    first = provider.capture()
    second = provider.capture()
    assert stub.calls == 2
    assert first.screenshot_ref is not None and second.screenshot_ref is not None
    assert first.screenshot_ref != second.screenshot_ref
    data = Path(first.screenshot_ref).read_bytes()
    assert data.startswith(b"\x89PNG")
    assert first.element_count == 0


def test_service_prefers_ax_and_never_touches_vision(tmp_path: Path):
    backend = FakeAXBackend(sample_tree())
    stub = _StubScreenshotBackend()
    service = PerceptionService((AXTreeProvider(backend), VisionProvider(tmp_path, stub)))
    view = service.capture()
    assert view.element_count == 5
    assert view.screenshot_ref is None
    assert stub.calls == 0


def test_service_falls_back_to_screenshot_for_a_root_only_tree(tmp_path: Path):
    backend = FakeAXBackend(FakeAXNode(role="AXWindow", title="Canvas"))
    stub = _StubScreenshotBackend()
    service = PerceptionService((AXTreeProvider(backend), VisionProvider(tmp_path, stub)))
    view = service.capture()
    assert stub.calls == 1
    assert view.screenshot_ref is not None
    assert view.frontmost_app == "FakeApp"


def test_service_with_no_providers_refuses():
    with pytest.raises(RuntimeError):
        PerceptionService(()).capture()
