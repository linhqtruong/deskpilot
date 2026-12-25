"""Stage 3 grounder tests: AX resolution, vision fallback, layering.

All against the fake backend and the fake provider — the grounding
*logic* (matching, refusal, layer policy, reply parsing) is what is
under test, never a real screen or a real model.
"""

from pathlib import Path

import pytest

from deskpilot.grounder import AXGrounder, GroundingError, LayeredGrounder, VisionGrounder
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.perception.vision import VisionProvider
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.types import GroundingLayer, StateView

CAPS = ModelCapabilities(
    model_id="fake-vision",
    vision=True,
    grounding=True,
    tool_calling=False,
    context_window=32768,
)


def _backend() -> FakeAXBackend:
    save = FakeAXNode(
        role="AXButton", title="Save", actions=("AXPress",), frame=(10.0, 40.0, 60.0, 24.0)
    )
    body = FakeAXNode(role="AXTextArea", title="Note body", value="")
    disabled = FakeAXNode(role="AXButton", title="Export", enabled=False)
    window = FakeAXNode(role="AXWindow", title="Demo", children=[body, save, disabled])
    return FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")


def _state(backend: FakeAXBackend, **kwargs) -> StateView:
    return backend.capture_snapshot().state_view()


# -- AXGrounder ----------------------------------------------------------------


def test_ax_grounder_resolves_an_exact_title():
    backend = _backend()
    target = AXGrounder(backend).resolve("Save", _state(backend))
    assert target.layer is GroundingLayer.ACCESSIBILITY
    assert target.ax_path == "w/1"
    assert (target.x, target.y) == (40, 52)  # frame centre


def test_ax_grounder_understands_role_words_and_articles():
    backend = _backend()
    state = _state(backend)
    grounder = AXGrounder(backend)
    assert grounder.resolve("the Save button", state).ax_path == "w/1"
    assert grounder.resolve("the Note body text area", state).ax_path == "w/0"


def test_ax_grounder_falls_back_to_containment():
    backend = _backend()
    target = AXGrounder(backend).resolve("the Sav button", _state(backend))
    assert target.ax_path == "w/1"


def test_ax_grounder_resolves_a_disabled_element_only_as_a_last_resort():
    backend = _backend()
    target = AXGrounder(backend).resolve("Export", _state(backend))
    assert target.ax_path == "w/2"


def test_ax_grounder_refuses_an_unknown_target():
    backend = _backend()
    with pytest.raises(GroundingError, match="no accessibility element matches"):
        AXGrounder(backend).resolve("the Print button", _state(backend))


def test_ax_grounder_records_the_title_resolution_path():
    backend = _backend()
    target = AXGrounder(backend).resolve("the Save button", _state(backend))
    assert target.resolution_path == "title"


# -- AXGrounder role resolution -------------------------------------------------


def _rich_backend() -> FakeAXBackend:
    body = FakeAXNode(role="AXTextArea", title="Note body", value="")
    save = FakeAXNode(
        role="AXButton", title="Save", actions=("AXPress",), frame=(10.0, 40.0, 60.0, 24.0)
    )
    delete = FakeAXNode(role="AXButton", title="Delete", actions=("AXPress",))
    status = FakeAXNode(role="AXStaticText", title="Status", value="Not saved")
    window = FakeAXNode(role="AXWindow", title="Demo", children=[body, save, delete, status])
    return FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")


def test_ax_grounder_resolves_a_role_only_target():
    backend = _backend()
    target = AXGrounder(backend).resolve("the TextArea", _state(backend))
    assert target.layer is GroundingLayer.ACCESSIBILITY
    assert target.ax_path == "w/0"
    assert target.resolution_path == "role"


def test_ax_grounder_resolves_role_names_in_any_orthography():
    backend = _rich_backend()
    state = _state(backend)
    grounder = AXGrounder(backend)
    assert grounder.resolve("the text area", state).ax_path == "w/0"
    assert grounder.resolve("the StaticText element", state).ax_path == "w/3"
    assert grounder.resolve("the static text", state).ax_path == "w/3"


def test_ax_grounder_refuses_an_ambiguous_role_reference():
    backend = _rich_backend()
    with pytest.raises(GroundingError, match="ambiguous") as excinfo:
        AXGrounder(backend).resolve("the button", _state(backend))
    assert excinfo.value.resolution_path == "refused-ambiguous"


def test_ax_grounder_disabled_elements_do_not_create_ambiguity():
    backend = _backend()
    target = AXGrounder(backend).resolve("the button", _state(backend))
    assert target.ax_path == "w/1"
    assert target.resolution_path == "role"


def test_ax_grounder_ordinal_picks_by_snapshot_order():
    backend = _rich_backend()
    state = _state(backend)
    grounder = AXGrounder(backend)
    assert grounder.resolve("the first button", state).ax_path == "w/1"
    second = grounder.resolve("the second button", state)
    assert second.ax_path == "w/2"
    assert second.resolution_path == "role"


def test_ax_grounder_role_qualifier_without_a_match_refuses_unresolved():
    backend = _backend()
    with pytest.raises(GroundingError, match="no accessibility element matches") as excinfo:
        AXGrounder(backend).resolve("the Email button", _state(backend))
    assert excinfo.value.resolution_path == "refused-unresolved"


def test_ax_grounder_absent_role_refuses_unresolved():
    backend = _backend()
    with pytest.raises(GroundingError, match="no AXSlider element") as excinfo:
        AXGrounder(backend).resolve("the slider", _state(backend))
    assert excinfo.value.resolution_path == "refused-unresolved"


def test_ax_grounder_refuses_without_a_snapshot():
    backend = _backend()
    with pytest.raises(GroundingError, match="no accessibility snapshot"):
        AXGrounder(backend).resolve("Save", StateView(ax_revision=1))


def test_ax_grounder_refuses_a_state_from_another_revision():
    backend = _backend()
    state = _state(backend)
    stale = StateView(ax_revision=state.ax_revision + 1)
    with pytest.raises(GroundingError, match="re-perceive"):
        AXGrounder(backend).resolve("Save", stale)


# -- VisionProvider.ground ------------------------------------------------------


class _StubScreenshot:
    def capture_png(self, path, *, region=None):
        path.write_bytes(b"\x89PNG\r\n\x1a\n")


def _vision(tmp_path: Path, provider) -> VisionProvider:
    return VisionProvider(tmp_path, backend=_StubScreenshot(), model=provider)


def test_vision_ground_returns_model_coordinates(tmp_path):
    provider = FakeProvider(CAPS, replies=['{"x": 120, "y": 45}'])
    vision = _vision(tmp_path, provider)
    assert vision.ground("shot.png", "the OK button") == (120, 45)
    (_call,) = provider.calls
    assert "the OK button" in _call[-1].content


def test_vision_ground_refuses_without_a_model(tmp_path):
    vision = VisionProvider(tmp_path, backend=_StubScreenshot())
    with pytest.raises(RuntimeError, match="requires a model provider"):
        vision.ground("shot.png", "anything")


def test_vision_ground_refuses_a_model_without_the_capability(tmp_path):
    caps = ModelCapabilities(
        model_id="blind", vision=False, grounding=False, tool_calling=False, context_window=1
    )
    vision = _vision(tmp_path, FakeProvider(caps, replies=['{"x": 1, "y": 2}']))
    with pytest.raises(RuntimeError, match="does not declare a grounding"):
        vision.ground("shot.png", "anything")


@pytest.mark.parametrize("reply", ['{"x": -1, "y": -1}', "not json", '{"x": "left", "y": 3}'])
def test_vision_ground_refuses_unusable_replies(tmp_path, reply):
    vision = _vision(tmp_path, FakeProvider(CAPS, replies=[reply]))
    with pytest.raises(RuntimeError):
        vision.ground("shot.png", "the OK button")


# -- VisionGrounder + LayeredGrounder --------------------------------------------


def test_vision_grounder_needs_a_screenshot(tmp_path):
    vision = _vision(tmp_path, FakeProvider(CAPS, replies=['{"x": 1, "y": 2}']))
    with pytest.raises(GroundingError, match="no screenshot"):
        VisionGrounder(vision).resolve("the OK button", StateView(ax_revision=0))


def test_vision_grounder_returns_a_vision_target(tmp_path):
    vision = _vision(tmp_path, FakeProvider(CAPS, replies=['{"x": 33, "y": 44}']))
    state = StateView(ax_revision=0, screenshot_ref="shot.png")
    target = VisionGrounder(vision).resolve("the OK button", state)
    assert target.layer is GroundingLayer.VISION
    assert (target.x, target.y) == (33, 44)
    assert target.ax_path is None


def test_layered_grounder_prefers_accessibility(tmp_path):
    backend = _backend()
    vision = _vision(tmp_path, FakeProvider(CAPS, replies=['{"x": 1, "y": 1}']))
    layered = LayeredGrounder(AXGrounder(backend), VisionGrounder(vision))
    state = backend.capture_snapshot().state_view()
    state = StateView(
        ax_revision=state.ax_revision,
        frontmost_app=state.frontmost_app,
        window_title=state.window_title,
        element_count=state.element_count,
        screenshot_ref="shot.png",
        summary=state.summary,
    )
    target = layered.resolve("the Save button", state)
    assert target.layer is GroundingLayer.ACCESSIBILITY


def test_layered_grounder_falls_back_to_vision_on_a_miss(tmp_path):
    backend = _backend()
    vision = _vision(tmp_path, FakeProvider(CAPS, replies=['{"x": 9, "y": 9}']))
    layered = LayeredGrounder(AXGrounder(backend), VisionGrounder(vision))
    snapshot_view = backend.capture_snapshot().state_view()
    state = StateView(
        ax_revision=snapshot_view.ax_revision,
        screenshot_ref="shot.png",
        summary=snapshot_view.summary,
    )
    target = layered.resolve("the Print button", state)
    assert target.layer is GroundingLayer.VISION
    assert (target.x, target.y) == (9, 9)


def test_layered_grounder_does_not_fall_back_without_a_screenshot(tmp_path):
    backend = _backend()
    vision = _vision(tmp_path, FakeProvider(CAPS, replies=['{"x": 9, "y": 9}']))
    layered = LayeredGrounder(AXGrounder(backend), VisionGrounder(vision))
    with pytest.raises(GroundingError, match="no accessibility element matches"):
        layered.resolve("the Print button", _state(backend))


# -- AXGrounder window context + specificity (Stage 3 resolution unification) -----


def _notes_backend() -> FakeAXBackend:
    """The smoke's notes world: window "Demo Notes", body, Save, status."""
    body = FakeAXNode(role="AXTextArea", title="Note body", value="")
    save = FakeAXNode(
        role="AXButton", title="Save", actions=("AXPress",), frame=(10.0, 40.0, 60.0, 24.0)
    )
    status = FakeAXNode(role="AXStaticText", title="Status", value="Not saved")
    window = FakeAXNode(role="AXWindow", title="Demo Notes", children=[body, save, status])
    return FakeAXBackend(window, app_name="DemoNotes", window_title="Demo Notes")


def test_ax_grounder_window_context_names_the_snapshot_not_an_element():
    backend = _notes_backend()
    state = _state(backend)
    grounder = AXGrounder(backend)
    # Generation 3 bound this description to the window element
    # itself and set the window's value four times.
    target = grounder.resolve("the TextArea in the Demo Notes window", state)
    assert target.ax_path == "w/0"
    assert target.resolution_path == "role"
    target = grounder.resolve("the Note body in the Demo Notes window", state)
    assert target.ax_path == "w/0"
    assert target.resolution_path == "title"


def test_ax_grounder_containment_never_lets_the_window_root_win():
    backend = _notes_backend()
    target = AXGrounder(backend).resolve("the Demo Notes note body", _state(backend))
    assert target.ax_path == "w/0"


def test_ax_grounder_carries_the_resolved_elements_offered_actions():
    backend = _notes_backend()
    state = _state(backend)
    grounder = AXGrounder(backend)
    assert grounder.resolve("the Save button", state).element_actions == ("AXPress",)
    # The status text offers no actions — the fact Fix B checks.
    assert grounder.resolve("the StaticText element", state).element_actions == ()
