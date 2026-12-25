"""Stage 3 verifier tests: the deterministic grammar and the model judge.

The state verifier's doctrine is under test as much as its parsing:
an uncheckable criterion fails, an empty criterion list fails, and
evidence is cited either way. The model verifier's doctrine: a reply
that is not a parseable verdict is a failed verdict, never a pass.
"""

import json

from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.types import ActionKind, PlanStep, StateView
from deskpilot.verifier import (
    CriterionForm,
    ModelVerifier,
    StateVerifier,
    classify_criterion,
    criteria_mix,
    is_durable_criterion,
    plan_criteria_relevance,
    validate_plan_criteria,
)
from evals.stage3_demo import NOTE_TEXT, SAVE_HANDLE, build_world

CAPS = ModelCapabilities(
    model_id="fake-judge",
    vision=True,
    grounding=True,
    tool_calling=False,
    context_window=32768,
)


def _backend() -> FakeAXBackend:
    body = FakeAXNode(role="AXTextArea", title="Note body", value="hello from stage 3")
    status = FakeAXNode(role="AXStaticText", title="Status", value="Saved")
    window = FakeAXNode(role="AXWindow", title="Demo Notes", children=[body, status])
    return FakeAXBackend(window, app_name="DemoNotes", window_title="Demo Notes")


def _state(backend: FakeAXBackend) -> StateView:
    return backend.capture_snapshot().state_view()


# -- StateVerifier ---------------------------------------------------------------


def test_state_verifier_passes_met_criteria_with_evidence():
    backend = _backend()
    verdict = StateVerifier(backend).verify(
        ["value of Note body is hello from stage 3", "element exists: Status"],
        _state(backend),
    )
    assert verdict.passed
    assert len(verdict.evidence) == 2


def test_state_verifier_fails_unmet_criteria_and_names_them():
    backend = _backend()
    verdict = StateVerifier(backend).verify(
        ["value of Status is Draft", "element exists: Status"], _state(backend)
    )
    assert not verdict.passed
    assert "1 of 2 criteria unmet" in verdict.reason


def test_state_verifier_supports_the_whole_grammar():
    backend = _backend()
    state = _state(backend)
    verifier = StateVerifier(backend)
    assert verifier.verify(["element absent: Delete confirmation"], state).passed
    assert verifier.verify(["value of Note body contains stage 3"], state).passed
    assert verifier.verify(["window title contains Demo"], state).passed
    assert verifier.verify(["frontmost app is DemoNotes"], state).passed
    assert not verifier.verify(["element absent: Status"], state).passed
    assert not verifier.verify(["value of Missing is x"], state).passed


def test_state_verifier_fails_what_it_cannot_check():
    backend = _backend()
    state = _state(backend)
    verdict = StateVerifier(backend).verify(["the note looks complete"], state)
    assert not verdict.passed
    assert "not in a checkable form" in verdict.evidence[0]
    # Element criteria without a backend are uncheckable, not passed.
    verdict = StateVerifier().verify(["element exists: Status"], state)
    assert not verdict.passed
    assert "no snapshot" in verdict.evidence[0]


def test_state_verifier_fails_an_empty_criterion_list():
    backend = _backend()
    verdict = StateVerifier(backend).verify([], _state(backend))
    assert not verdict.passed
    assert "no success criteria" in verdict.reason


# -- ModelVerifier -----------------------------------------------------------------


def test_model_verifier_parses_a_json_verdict():
    reply = json.dumps({"passed": True, "evidence": ["the state shows it"], "reason": "met"})
    verifier = ModelVerifier(FakeProvider(CAPS, replies=[reply]))
    verdict = verifier.verify(["some free-form criterion"], StateView(ax_revision=1))
    assert verdict.passed
    assert verdict.evidence == ("the state shows it",)
    assert verdict.reason == "met"


def test_model_verifier_can_fail_a_run():
    reply = json.dumps({"passed": False, "evidence": [], "reason": "not shown"})
    verifier = ModelVerifier(FakeProvider(CAPS, replies=[reply]))
    verdict = verifier.verify(["some free-form criterion"], StateView(ax_revision=1))
    assert not verdict.passed
    assert verdict.reason == "not shown"


def test_model_verifier_treats_garbage_as_a_failed_verdict():
    verifier = ModelVerifier(FakeProvider(CAPS, replies=["the criteria are totally met!"]))
    verdict = verifier.verify(["some free-form criterion"], StateView(ax_revision=1))
    assert not verdict.passed
    assert "no usable verdict" in verdict.reason


def test_model_verifier_treats_a_provider_failure_as_a_failed_verdict():
    def boom(messages):
        raise RuntimeError("judge is down")

    verifier = ModelVerifier(FakeProvider(CAPS, responder=boom))
    verdict = verifier.verify(["some free-form criterion"], StateView(ax_revision=1))
    assert not verdict.passed
    assert "judge is down" in verdict.reason


def test_model_verifier_rejects_a_non_boolean_passed_field():
    reply = json.dumps({"passed": "yes", "evidence": [], "reason": ""})
    verifier = ModelVerifier(FakeProvider(CAPS, replies=[reply]))
    verdict = verifier.verify(["some free-form criterion"], StateView(ax_revision=1))
    assert not verdict.passed
    assert "not a boolean" in verdict.reason


def test_model_verifier_judges_from_element_evidence_not_the_summary():
    backend = _backend()
    state = _state(backend)
    reply = json.dumps({"passed": True, "evidence": ["the value is shown"], "reason": "met"})
    provider = FakeProvider(CAPS, replies=[reply])
    verdict = ModelVerifier(provider).verify(["value of Note body is hello from stage 3"], state)
    assert verdict.passed
    (_call,) = provider.calls
    _system, user = _call
    assert "Element evidence:" in user.content
    assert "title='Note body'" in user.content
    assert "value='hello from stage 3'" in user.content
    assert "title='Status'" in user.content
    assert "value='Saved'" in user.content


def test_model_verifier_fails_an_empty_criterion_list_without_calling():
    provider = FakeProvider(CAPS, replies=[])
    verdict = ModelVerifier(provider).verify([], StateView(ax_revision=1))
    assert not verdict.passed
    assert provider.calls == []


# -- StateVerifier criteria resolution (shared resolver, Stage 3) ------------------


def _two_button_backend() -> FakeAXBackend:
    body = FakeAXNode(role="AXTextArea", title="Note body", value="hello")
    save = FakeAXNode(role="AXButton", title="Save", actions=("AXPress",))
    delete = FakeAXNode(role="AXButton", title="Delete", actions=("AXPress",))
    window = FakeAXNode(role="AXWindow", title="Demo Notes", children=[body, save, delete])
    return FakeAXBackend(window, app_name="DemoNotes", window_title="Demo Notes")


def test_state_verifier_resolves_criteria_elements_by_role():
    # The generation-3 gate defect: the model's criteria name the
    # element by role ("the TextArea") and a title-only gate refused
    # work that was in fact done. The criterion now resolves through
    # the same resolver the grounder uses.
    backend = _backend()
    verdict = StateVerifier(backend).verify(
        ["value of the TextArea is hello from stage 3"], _state(backend)
    )
    assert verdict.passed
    assert "resolved via role" in verdict.evidence[0]
    assert "criteria resolution: role" in verdict.reason


def test_state_verifier_records_title_resolution_for_title_criteria():
    backend = _backend()
    verdict = StateVerifier(backend).verify(
        ["value of Note body is hello from stage 3"], _state(backend)
    )
    assert verdict.passed
    assert "criteria resolution: title" in verdict.reason


def test_state_verifier_fails_an_unresolvable_value_reference_with_its_reason():
    backend = _backend()
    verdict = StateVerifier(backend).verify(["value of the Email button is x"], _state(backend))
    assert not verdict.passed
    assert "did not resolve (refused-unresolved)" in verdict.evidence[0]


def test_state_verifier_fails_closed_on_an_ambiguous_reference():
    backend = _two_button_backend()
    state = _state(backend)
    verifier = StateVerifier(backend)
    for criterion in (
        "element exists: the button",
        "value of the button is x",
        # Absence cannot be verified against an ambiguous reference.
        "element absent: the button",
    ):
        verdict = verifier.verify([criterion], state)
        assert not verdict.passed, criterion
        assert "refused-ambiguous" in verdict.evidence[0]


def test_state_verifier_absent_passes_on_a_clean_non_resolution():
    backend = _two_button_backend()
    verdict = StateVerifier(backend).verify(["element absent: the Email button"], _state(backend))
    assert verdict.passed
    assert "no element resolves the reference" in verdict.evidence[0]


# -- Criterion classification ----------------------------------------------------


def test_classify_criterion_by_form():
    # The classification mirrors the state verifier's grammar branch
    # for branch: the form of a criterion is the branch the
    # deterministic verifier would judge it under.
    cases = [
        ("element exists: Save button", CriterionForm.POSITIVE),
        ("element exists: the TextArea", CriterionForm.POSITIVE),
        ("Element Exists: Save", CriterionForm.POSITIVE),
        ("element absent: Delete confirmation", CriterionForm.ABSENCE),
        ("value of Note body is hello from stage 3", CriterionForm.POSITIVE),
        ("value of the TextArea contains hello", CriterionForm.POSITIVE),
        ("window title contains Demo Notes", CriterionForm.POSITIVE),
        ("frontmost app is DemoNotes", CriterionForm.POSITIVE),
        # A value criterion with no is/contains tail is not in a
        # checkable form at all — uncheckable, not positive.
        ("value of Note body", CriterionForm.UNCHECKABLE),
        ("value of  is x", CriterionForm.UNCHECKABLE),
        # Free-form text is outside the grammar.
        ("the note is saved", CriterionForm.UNCHECKABLE),
        ("", CriterionForm.UNCHECKABLE),
    ]
    for criterion, expected in cases:
        assert classify_criterion(criterion) is expected, criterion


def test_criteria_mix_counts_by_form_zero_filled():
    mix = criteria_mix(
        [
            "value of Note body is hello",
            "element absent: Delete confirmation",
            "element absent: Draft banner",
            "the note got saved somehow",
        ]
    )
    assert mix == {"positive": 1, "absence": 2, "uncheckable": 1}
    assert criteria_mix(()) == {"positive": 0, "absence": 0, "uncheckable": 0}


# -- Saved-value criteria ---------------------------------------------------------


def _typed_world(*, broken_save: bool):
    """A notes world with the note typed and Save pressed.

    The live content is identical in the working and broken
    worlds — the note was typed in both. Only the working world's
    Save persisted anything.
    """
    world = build_world(broken_save=broken_save)
    world.capture_snapshot()
    world.set_value("w/0", NOTE_TEXT)
    world.perform_action(SAVE_HANDLE, "AXPress")
    return world


def test_saved_value_criterion_reads_the_saved_document():
    world = _typed_world(broken_save=False)
    state = world.capture_snapshot().state_view()
    verifier = StateVerifier(world)
    assert verifier.verify([f"saved value of Note body is {NOTE_TEXT}"], state).passed
    assert verifier.verify(["saved value of Note body contains stage 3"], state).passed


def test_saved_value_criterion_fails_in_a_broken_save_world():
    # The decisive contrast: the live-content criterion passes in
    # the broken world (the text is right there in the editor);
    # the saved-value criterion fails, because nothing was saved.
    # A gate judging savedness can no longer certify this world.
    world = _typed_world(broken_save=True)
    state = world.capture_snapshot().state_view()
    verifier = StateVerifier(world)
    assert verifier.verify([f"value of Note body is {NOTE_TEXT}"], state).passed
    verdict = verifier.verify([f"saved value of Note body is {NOTE_TEXT}"], state)
    assert not verdict.passed
    assert "has not been saved" in verdict.evidence[0]


def test_saved_value_criterion_fails_before_any_save():
    world = build_world(broken_save=False)
    state = world.capture_snapshot().state_view()
    verdict = StateVerifier(world).verify([f"saved value of Note body is {NOTE_TEXT}"], state)
    assert not verdict.passed


def test_saved_value_criterion_fails_closed_without_a_saved_document():
    backend = _backend()
    state = _state(backend)
    verdict = StateVerifier(backend).verify(["saved value of Note body is x"], state)
    assert not verdict.passed
    assert "no saved document" in verdict.evidence[0]
    # And with no backend at all: uncheckable, not passed.
    verdict = StateVerifier().verify(["saved value of Note body is x"], state)
    assert not verdict.passed


def test_saved_value_criterion_fails_closed_on_an_unresolvable_reference():
    world = _typed_world(broken_save=False)
    state = world.capture_snapshot().state_view()
    verdict = StateVerifier(world).verify(["saved value of Missing is x"], state)
    assert not verdict.passed
    assert "did not resolve" in verdict.evidence[0]


def test_saved_value_criterion_must_be_in_a_checkable_form():
    world = _typed_world(broken_save=False)
    state = world.capture_snapshot().state_view()
    verdict = StateVerifier(world).verify(["saved value of Note body"], state)
    assert not verdict.passed
    assert "not in a checkable form" in verdict.evidence[0]


def test_classify_saved_value_criteria_by_form():
    # Saved-value forms are positive state assertions when they
    # parse — the form the verifier would judge them under — and
    # uncheckable when they do not.
    assert classify_criterion(f"saved value of Note body is {NOTE_TEXT}") is CriterionForm.POSITIVE
    assert classify_criterion("saved value of Note body contains x") is CriterionForm.POSITIVE
    assert classify_criterion("saved value of Note body") is CriterionForm.UNCHECKABLE


def test_is_durable_criterion_names_only_saved_value_forms():
    assert is_durable_criterion(f"saved value of Note body is {NOTE_TEXT}")
    assert is_durable_criterion("saved value of Note body contains stage")
    assert not is_durable_criterion(f"value of Note body is {NOTE_TEXT}")
    assert not is_durable_criterion("element absent: Delete confirmation")
    # An unparseable saved-value attempt tests nothing.
    assert not is_durable_criterion("saved value of Note body")


def _plan_step(index, action, criteria) -> PlanStep:
    return PlanStep(
        index=index,
        instruction=f"step {index}",
        success_criteria=criteria,
        target="",
        action=action,
        text=None,
    )


def test_plan_criteria_relevance_counts_durable_coverage():
    steps = (
        # State-changing, live-content criterion only: uncovered.
        _plan_step(0, ActionKind.TYPE_TEXT, (f"value of Note body is {NOTE_TEXT}",)),
        # State-changing, saved-value criterion: covered.
        _plan_step(1, ActionKind.AX_ACTION, (f"saved value of Note body is {NOTE_TEXT}",)),
        # A durable criterion on a non-state-changing step counts
        # toward the plan's durable total but covers nothing.
        _plan_step(2, ActionKind.WAIT, ("saved value of Note body contains stage",)),
        _plan_step(3, None, (f"saved value of Note body is {NOTE_TEXT}",)),
    )
    assert plan_criteria_relevance(steps) == {
        "durable_criteria": 3,
        "state_changing_steps": 2,
        "covered_steps": 1,
    }
    absence_only = (_plan_step(0, ActionKind.TYPE_TEXT, ("element absent: Delete confirmation",)),)
    assert plan_criteria_relevance(absence_only) == {
        "durable_criteria": 0,
        "state_changing_steps": 1,
        "covered_steps": 0,
    }


# -- plan-time criteria validation ------------------------------------------------


def test_validation_accepts_the_canonical_note_plan():
    # The two-step note plan as generation 6's steering produced
    # it: a live-content criterion on the typing step, a durable
    # (saved-value) criterion on the save step. Relevance is
    # partial — 1 of 2 steps covered — and the plan is valid: the
    # durable criterion sits on the step whose effect persists.
    steps = (
        _plan_step(0, ActionKind.TYPE_TEXT, (f"value of Note body is {NOTE_TEXT}",)),
        _plan_step(1, ActionKind.AX_ACTION, (f"saved value of Note body is {NOTE_TEXT}",)),
    )
    validation = validate_plan_criteria(steps)
    assert validation.valid
    assert validation.gaps == ()
    assert validation.relevance == {
        "durable_criteria": 1,
        "state_changing_steps": 2,
        "covered_steps": 1,
    }


def test_validation_accepts_a_live_content_plan_with_no_durable_effect():
    # Generation 6's type-only shape: the task is typing, not
    # persistence, so no saved-value criterion belongs in the
    # plan. Its one step carries a positive live-content
    # criterion; relevance is absent and recorded, not a defect.
    steps = (_plan_step(0, ActionKind.TYPE_TEXT, (f"value of Note body is {NOTE_TEXT}",)),)
    validation = validate_plan_criteria(steps)
    assert validation.valid
    assert validation.relevance["covered_steps"] == 0


def test_validation_rejects_an_absence_only_state_changing_step():
    # The save-only shape: a state-changing step whose only
    # criterion is an absence. Both gaps fire — the per-step gap
    # naming the step and its missing durable-effect criterion,
    # and the plan-level sufficiency gap.
    steps = (_plan_step(0, ActionKind.AX_ACTION, ("element absent: Delete confirmation",)),)
    validation = validate_plan_criteria(steps)
    assert not validation.valid
    assert len(validation.gaps) == 2
    assert "step 0" in validation.gaps[0]
    assert "no durable-effect criterion" in validation.gaps[0]
    assert "no positive state assertion" in validation.gaps[1]
    assert validation.mix == {"positive": 0, "absence": 1, "uncheckable": 0}


def test_validation_rejects_a_state_changing_step_with_no_criteria():
    steps = (_plan_step(0, ActionKind.TYPE_TEXT, ()),)
    validation = validate_plan_criteria(steps)
    assert not validation.valid
    assert any("step 0" in gap for gap in validation.gaps)


def test_validation_rejects_a_plan_with_no_positive_assertion_anywhere():
    # No state-changing steps at all, and no positive criterion:
    # the per-step rule has nothing to bind, so the plan-level
    # sufficiency gap is the one that fires.
    steps = (_plan_step(0, ActionKind.WAIT, ("element absent: Delete confirmation",)),)
    validation = validate_plan_criteria(steps)
    assert not validation.valid
    assert len(validation.gaps) == 1
    assert "plan as a whole" in validation.gaps[0]


def test_validation_accepts_the_documented_delete_task_shape():
    # A delete: the absence criterion rides with a positive
    # assertion about a task-referent state, per the documented
    # contract — the step carries a positive, so it validates.
    steps = (
        _plan_step(
            0,
            ActionKind.AX_ACTION,
            ("element absent: Note body", "element exists: Delete note"),
        ),
    )
    validation = validate_plan_criteria(steps)
    assert validation.valid
