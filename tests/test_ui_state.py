"""U0 acceptance: the display-truth rule, made executable.

These tests feed the view model (``deskpilot.ui_state``) the
project's real recorded traces — above all the generation-4
false-success shape and the generation-6 broken-Save refusal —
and assert the rendering class of each (docs/ui/BUILD_PLAN.md,
phase U0). If a fixture's rendering class is wrong, the build
fails, the same way a wrong number fails a test.
"""

from pathlib import Path

from deskpilot.trace import (
    RunFooter,
    RunHeader,
    StepRecord,
    TraceRecorder,
    load_trace,
)
from deskpilot.types import CostAccounting, FailureCategory, FailureLabel, Outcome
from deskpilot.ui_state import (
    GATE_INSTRUCTION,
    CheckerVerdict,
    Treatment,
    TruthClass,
    criterion_chip,
    render_run,
    render_trace,
)
from deskpilot.verifier import CriterionForm

RESULTS = Path(__file__).resolve().parents[1] / "evals" / "results"
GEN4_BROKEN = RESULTS / "stage3-live-smoke-resolution" / "smoke-note-save-broken"
GEN4_WORKING = RESULTS / "stage3-live-smoke-resolution" / "smoke-note-save"
GEN6_BROKEN = RESULTS / "stage3-live-smoke-steering" / "smoke-note-save-broken"

# The harness's recorded judgement of the generation-4 broken-Save
# run: its world never persisted a save (the run's own meter.json
# records broken_save=true), so the saved-document checker refutes
# the run's success claim. This is the same computation the eval
# summarizer records as known_false_success.
GEN4_REFUTATION = CheckerVerdict(
    checker="saved-document state checker",
    passed=False,
    detail="the run's world recorded broken_save=true: no save was "
    "ever persisted, so the saved document does not hold the note",
)
GEN4_CONFIRMATION = CheckerVerdict(
    checker="saved-document state checker",
    passed=True,
    detail="the saved document holds the note text",
)


def test_gen6_broken_save_renders_refused_with_gate_reason_verbatim() -> None:
    trace = load_trace(GEN6_BROKEN / "trace.jsonl")
    gate_record = next(step for step in trace.steps if step.plan_instruction == GATE_INSTRUCTION)
    state = render_trace(trace)
    assert state.truth_class is TruthClass.REFUSED_FAILED
    assert state.treatment is Treatment.FAILURE
    assert state.badge == "Refused"
    assert state.headline == "Not certified"
    assert state.false_success is False
    assert state.claimed_outcome is Outcome.FAILURE
    assert state.failure_category is FailureCategory.VERIFICATION_GAP
    assert state.gate is not None
    assert state.gate.passed is False
    # The refusal the UI quotes is the gate record's own string.
    assert state.gate.reason == gate_record.verdict_reason
    assert "no saved document is recorded" in state.gate.reason
    # The model passed every step; those verdicts stay Claimed.
    assert state.steps
    assert all(step.truth_class is TruthClass.CLAIMED for step in state.steps)
    assert all(step.verdict_passed is True for step in state.steps)
    gate_entries = [entry for entry in state.feed if entry.source == "Finish gate"]
    assert len(gate_entries) == 1
    assert gate_entries[0].text == gate_record.verdict_reason
    assert gate_entries[0].truth_class is TruthClass.REFUSED_FAILED


def test_gen6_broken_save_can_never_render_certified() -> None:
    trace = load_trace(GEN6_BROKEN / "trace.jsonl")
    # Even a (hypothetical) confirming checker cannot certify over
    # a refusing gate: the gate record is the certification input.
    state = render_trace(trace, checker=GEN4_CONFIRMATION)
    assert state.truth_class is TruthClass.REFUSED_FAILED
    assert state.badge != "Verified"


def test_gen4_false_success_shape_renders_annotated_not_certified() -> None:
    trace = load_trace(GEN4_BROKEN / "trace.jsonl")
    state = render_trace(trace, checker=GEN4_REFUTATION)
    assert state.claimed_outcome is Outcome.SUCCESS  # the claim stays
    assert state.false_success is True
    assert state.truth_class is TruthClass.REFUSED_FAILED
    assert state.treatment is Treatment.FAILURE
    assert state.badge == "Claimed success — not verified (false success)"
    assert state.badge != "Verified"
    checker_entries = [entry for entry in state.feed if entry.source.startswith("State checker")]
    assert len(checker_entries) == 1
    assert checker_entries[0].text == GEN4_REFUTATION.detail
    assert checker_entries[0].truth_class is TruthClass.REFUSED_FAILED


def test_gen4_annotation_is_data_not_task_identity() -> None:
    # Without a checker verdict, the same trace renders on its gate
    # record alone — the annotation exists only where the checker
    # data exists (DESIGN §6.3), never inferred from the task name.
    trace = load_trace(GEN4_BROKEN / "trace.jsonl")
    state = render_trace(trace)
    assert state.false_success is False
    assert state.truth_class is TruthClass.CERTIFIED
    assert state.gate is not None and state.gate.passed is True


def test_gen4_working_run_renders_certified() -> None:
    trace = load_trace(GEN4_WORKING / "trace.jsonl")
    state = render_trace(trace, checker=GEN4_CONFIRMATION)
    assert state.truth_class is TruthClass.CERTIFIED
    assert state.treatment is Treatment.SUCCESS
    assert state.badge == "Verified"
    assert state.headline == "Verified complete"
    assert state.false_success is False


def test_in_progress_trace_renders_only_claimed(tmp_path: Path) -> None:
    lines = (GEN6_BROKEN / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    prefix = tmp_path / "in-progress.jsonl"
    prefix.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    trace = load_trace(prefix)
    assert trace.footer is None
    state = render_run(trace.header, trace.steps, trace.footer)
    assert state.sealed is False
    assert state.claimed_outcome is None
    assert state.truth_class is TruthClass.CLAIMED
    assert state.treatment is Treatment.NEUTRAL
    assert state.badge == "In progress"
    assert "Verified" not in state.badge
    assert "Verified" not in state.headline
    assert all(step.truth_class is TruthClass.CLAIMED for step in state.steps)
    assert all(entry.truth_class is not TruthClass.CERTIFIED for entry in state.feed)


def _record_trace(
    path: Path,
    *,
    gate_passed: bool | None,
    outcome: Outcome,
    failure: FailureLabel | None = None,
) -> None:
    recorder = TraceRecorder(path)
    recorder.start(
        RunHeader(
            task_id="synthetic",
            instruction="synthetic run",
            provider_id="fake",
            model_id="fake-1",
            host="test-host",
            started_at="2026-12-25T00:00:00+00:00",
        )
    )
    recorder.append_step(
        StepRecord(
            step_index=0,
            plan_instruction="do the thing",
            verdict_passed=True,
            verdict_reason="looks done",
        )
    )
    if gate_passed is not None:
        recorder.append_step(
            StepRecord(
                step_index=1,
                plan_instruction=GATE_INSTRUCTION,
                verdict_passed=gate_passed,
                verdict_reason="gate reason, verbatim",
            )
        )
    recorder.seal(
        RunFooter(
            outcome=outcome,
            steps_taken=1,
            cost=CostAccounting(),
            failure=failure,
            finished_at="2026-12-25T00:01:00+00:00",
        )
    )


def test_gate_refusal_outranks_a_success_claim(tmp_path: Path) -> None:
    path = tmp_path / "contradiction.jsonl"
    _record_trace(path, gate_passed=False, outcome=Outcome.SUCCESS)
    state = render_trace(load_trace(path))
    assert state.truth_class is TruthClass.REFUSED_FAILED
    assert state.badge == "Refused"
    assert state.gate is not None
    assert state.gate.reason == "gate reason, verbatim"


def test_ungated_success_claim_renders_claimed_not_certified(tmp_path: Path) -> None:
    path = tmp_path / "ungated.jsonl"
    _record_trace(path, gate_passed=None, outcome=Outcome.SUCCESS)
    state = render_trace(load_trace(path))
    assert state.truth_class is TruthClass.CLAIMED
    assert state.badge == "Claimed success — not verified"
    confirmed = render_trace(load_trace(path), checker=GEN4_CONFIRMATION)
    assert confirmed.truth_class is TruthClass.CERTIFIED


def test_failure_badges_and_headlines(tmp_path: Path) -> None:
    path = tmp_path / "failed.jsonl"
    _record_trace(
        path,
        gate_passed=None,
        outcome=Outcome.FAILURE,
        failure=FailureLabel(FailureCategory.GROUNDING_ERROR, 0, "no element"),
    )
    state = render_trace(load_trace(path))
    assert state.truth_class is TruthClass.REFUSED_FAILED
    assert state.badge == ("Failed: Grounding — couldn't identify the target (grounding_error)")
    assert state.headline == "Stopped — first failure: grounding"
    assert state.failure_note == "no element"


def test_needs_human_and_aborted_badges(tmp_path: Path) -> None:
    human = tmp_path / "human.jsonl"
    _record_trace(human, gate_passed=None, outcome=Outcome.NEEDS_HUMAN)
    assert render_trace(load_trace(human)).badge == "Needs human"
    aborted = tmp_path / "aborted.jsonl"
    _record_trace(aborted, gate_passed=None, outcome=Outcome.ABORTED)
    state = render_trace(load_trace(aborted))
    assert state.badge == "Stopped"
    assert state.headline == "Stopped by you"


def test_criterion_chips_carry_form_and_evidence_labels() -> None:
    saved = criterion_chip("saved value of Note body is hello from stage 3")
    assert saved.form is CriterionForm.POSITIVE
    assert saved.form_label == "asserts state"
    assert saved.evidence_label == "saved state"
    assert saved.durable is True

    live = criterion_chip("value of Note body is hello from stage 3")
    assert live.form is CriterionForm.POSITIVE
    assert live.form_label == "asserts state"
    assert live.evidence_label == "screen now"
    assert live.durable is False

    absence = criterion_chip("element absent: Delete confirmation")
    assert absence.form is CriterionForm.ABSENCE
    assert absence.form_label == "asserts absence"
    assert absence.evidence_label == "screen now"

    uncheckable = criterion_chip("the note looks finished")
    assert uncheckable.form is CriterionForm.UNCHECKABLE
    assert uncheckable.form_label == "cannot be checked"


def test_render_run_accepts_plan_criteria_as_chips() -> None:
    trace = load_trace(GEN6_BROKEN / "trace.jsonl")
    state = render_trace(
        trace,
        criteria=(
            "value of Note body is hello from stage 3",
            "saved value of Note body is hello from stage 3",
        ),
    )
    assert [chip.durable for chip in state.criteria] == [False, True]
    assert state.criteria[1].evidence_label == "saved state"
    # A sealed trace alone supplies no criteria; nothing is invented.
    assert render_trace(trace).criteria == ()
