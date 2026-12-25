"""Shared element-resolution tests: the service both layers call.

The resolver is under test directly here — title and role paths,
window-context stripping, containment specificity, and the refusal
shapes — because the grounder and the finish gate now share its
answers: a divergence between them was a measured failure (Stage 3
live-model smoke, generation 3).
"""

import pytest

from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.perception.resolution import (
    RESOLUTION_REFUSED_AMBIGUOUS,
    RESOLUTION_REFUSED_UNRESOLVED,
    RESOLUTION_ROLE,
    RESOLUTION_TITLE,
    ResolutionRefused,
    resolve_element,
)


def _notes_backend() -> FakeAXBackend:
    """The smoke's notes world: a window, a text area, Save, a status."""
    body = FakeAXNode(role="AXTextArea", title="Note body", value="")
    save = FakeAXNode(role="AXButton", title="Save", actions=("AXPress",))
    status = FakeAXNode(role="AXStaticText", title="Status", value="Not saved")
    window = FakeAXNode(role="AXWindow", title="Demo Notes", children=[body, save, status])
    return FakeAXBackend(window, app_name="DemoNotes", window_title="Demo Notes")


def test_resolver_matches_an_exact_title():
    backend = _notes_backend()
    resolved = resolve_element(backend.capture_snapshot(), "the Save button")
    assert resolved.element.handle == "w/1"
    assert resolved.resolution_path == RESOLUTION_TITLE


def test_resolver_matches_a_role_reference():
    backend = _notes_backend()
    resolved = resolve_element(backend.capture_snapshot(), "the TextArea")
    assert resolved.element.handle == "w/0"
    assert resolved.resolution_path == RESOLUTION_ROLE


def test_resolver_strips_window_context_before_matching():
    backend = _notes_backend()
    snapshot = backend.capture_snapshot()
    # The generation-3 defect: this description used to bind to the
    # window element itself, whose title is a fragment of it.
    resolved = resolve_element(snapshot, "the TextArea in the Demo Notes window")
    assert resolved.element.handle == "w/0"
    assert resolved.element.role == "AXTextArea"
    resolved = resolve_element(snapshot, "the Note body in the Demo Notes window")
    assert resolved.element.handle == "w/0"
    assert resolved.resolution_path == RESOLUTION_TITLE


def test_resolver_still_resolves_the_window_itself():
    backend = _notes_backend()
    resolved = resolve_element(backend.capture_snapshot(), "the Demo Notes window")
    assert resolved.element.handle == "w"
    assert resolved.element.role == "AXWindow"


def test_resolver_containment_prefers_a_child_over_the_window_root():
    backend = _notes_backend()
    snapshot = backend.capture_snapshot()
    # No "in the … window" segment to strip: both the window's title
    # and the text area's title are fragments of the description, and
    # the deeper, more specific element must win.
    resolved = resolve_element(snapshot, "the Demo Notes note body")
    assert resolved.element.handle == "w/0"


def test_resolver_containment_prefers_a_fuller_title_over_a_fragment():
    inner = FakeAXNode(role="AXButton", title="Save", actions=("AXPress",))
    group = FakeAXNode(role="AXGroup", title="Deep", children=[inner])
    fuller = FakeAXNode(role="AXButton", title="Save note", actions=("AXPress",))
    window = FakeAXNode(role="AXWindow", title="Demo", children=[fuller, group])
    backend = FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")
    resolved = resolve_element(backend.capture_snapshot(), "the save not")
    # "Save" (deeper, a mere fragment of the key) loses to "Save note"
    # (shallower, but its title contains the key).
    assert resolved.element.title == "Save note"


def test_resolver_refuses_an_ambiguous_role_reference():
    save = FakeAXNode(role="AXButton", title="Save", actions=("AXPress",))
    delete = FakeAXNode(role="AXButton", title="Delete", actions=("AXPress",))
    window = FakeAXNode(role="AXWindow", title="Demo", children=[save, delete])
    backend = FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")
    with pytest.raises(ResolutionRefused) as excinfo:
        resolve_element(backend.capture_snapshot(), "the button")
    assert excinfo.value.resolution_path == RESOLUTION_REFUSED_AMBIGUOUS
    assert "ambiguous" in str(excinfo.value)


def test_resolver_refuses_an_unresolvable_description():
    backend = _notes_backend()
    with pytest.raises(ResolutionRefused) as excinfo:
        resolve_element(backend.capture_snapshot(), "the Print button")
    assert excinfo.value.resolution_path == RESOLUTION_REFUSED_UNRESOLVED
    assert "no accessibility element matches" in str(excinfo.value)


def test_resolver_refuses_an_empty_description():
    backend = _notes_backend()
    with pytest.raises(ResolutionRefused, match="empty target description"):
        resolve_element(backend.capture_snapshot(), "")
