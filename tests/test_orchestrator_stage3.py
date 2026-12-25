"""Stage 3 orchestrator tests: the loop, its gates, and its labels.

The loop is driven over the fake desktop with scripted and fake-model
components. The properties under test are the stage's claims: success
is only ever claimed through the finish gate, a stuck run escalates
instead of looping, a denied action never dispatches, a violated
constraint aborts before acting, and every failure carries its label.
"""

import json
from pathlib import Path

from deskpilot.executor import DesktopExecutor, GatedExecutor
from deskpilot.grounder import AXGrounder, LayeredGrounder
from deskpilot.ledger import ConstraintLedger
from deskpilot.orchestrator import Orchestrator
from deskpilot.perception.ax import AXTreeProvider
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.perception.service import PerceptionService
from deskpilot.planner import ModelPlanner, ScriptedPlanner
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.providers.metering import MeteredProvider
from deskpilot.safety import RuleBasedSafetyGate, ScriptedApprover
from deskpilot.trace import TraceRecorder, load_trace
from deskpilot.types import (
    ActionKind,
    Budget,
    FailureCategory,
    Outcome,
    Plan,
    PlanStep,
    Task,
    Verdict,
)
from deskpilot.verifier import ModelVerifier, StateVerifier
from evals.stage3_demo import NOTE_TEXT, build_world, note_plan

CAPS = ModelCapabilities(
    model_id="fake-model",
    vision=True,
    grounding=True,
    tool_calling=False,
    context_window=32768,
)


def _loop(world, out_dir: Path, *, planner, verifier=None, **kwargs):
    """Wire the full loop over ``world`` with test doubles."""
    service = PerceptionService((AXTreeProvider(world),))
    approver = ScriptedApprover(kwargs.pop("approve", True))
    gate = RuleBasedSafetyGate(approver)
    executor = GatedExecutor(DesktopExecutor(ax_backend=world), gate)
    recorder = TraceRecorder(out_dir / "trace.jsonl") if kwargs.pop("traced", True) else None
    orchestrator = Orchestrator(
        planner=planner,
        perception=service,
        grounder=LayeredGrounder(AXGrounder(world)),
        safety_gate=gate,
        executor=executor,
        verifier=verifier if verifier is not None else StateVerifier(world),
        ledger=ConstraintLedger(snapshot_source=world.last_snapshot),
        recorder=recorder,
        provider_id="test",
        model_id="test",
        host="test",
        **kwargs,
    )
    return orchestrator, approver


def _task(**kwargs) -> Task:
    return Task(task_id="t-loop", instruction="write the note and save it", **kwargs)


def test_loop_runs_a_task_to_verified_success(tmp_path):
    world = build_world(broken_save=False)
    orchestrator, _approver = _loop(world, tmp_path, planner=ScriptedPlanner(note_plan()))
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.SUCCESS
    assert result.failure is None
    assert result.steps_taken == 2
    assert world.value_sets[0][1] == NOTE_TEXT
    assert len(world.performed) == 1
    # The trace is sealed, says success, and replays through the loader.
    trace = load_trace(Path(result.trace_path))
    assert trace.sealed
    assert trace.footer is not None
    assert trace.footer.outcome is Outcome.SUCCESS
    verdicts = [step.verdict_passed for step in trace.steps]
    # The plan-validation record, the two steps, and the finish gate.
    assert verdicts == [True, True, True, True]
    assert trace.steps[0].plan_instruction == "plan validation"
    # The ledger artefact sits beside the trace, facts included.
    ledger = ConstraintLedger.load(tmp_path / "ledger.json")
    assert any("step 0 verified" in fact for fact in ledger.facts)
    assert any("step 1 verified" in fact for fact in ledger.facts)


def test_loop_escalates_a_stuck_task_instead_of_looping(tmp_path):
    world = build_world(broken_save=True)
    orchestrator, _approver = _loop(
        world,
        tmp_path,
        planner=ScriptedPlanner(note_plan()),
        budget=Budget(max_steps=50, no_progress_window=4),
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.NEEDS_HUMAN
    assert result.failure is not None
    # Earliest-failure rule: the press executed, its verdict failed,
    # and only then did the detector escalate — verification primary,
    # no_progress secondary.
    assert result.failure.category is FailureCategory.VERIFICATION_FAILURE
    assert result.failure.secondary_categories == (FailureCategory.NO_PROGRESS,)
    assert result.steps_taken < 10  # the budget was 50; the detector stopped it
    trace = load_trace(Path(result.trace_path))
    assert trace.footer is not None
    assert trace.footer.outcome is Outcome.NEEDS_HUMAN


def test_step_verdict_failure_after_successful_execution_is_verification_failure(tmp_path):
    world = build_world(broken_save=False)
    plan = Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="type the note text into the note body",
                success_criteria=("value of Note body is a text that was never typed",),
                target="the Note body text area",
                action=ActionKind.TYPE_TEXT,
                text=NOTE_TEXT,
            ),
        )
    )
    orchestrator, _approver = _loop(world, tmp_path, planner=ScriptedPlanner(plan))
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.VERIFICATION_FAILURE
    assert result.failure.secondary_categories == ()
    assert world.value_sets[0][1] == NOTE_TEXT  # the action itself succeeded


def test_no_progress_escalation_keeps_an_execution_first_failure_primary(tmp_path):
    world = build_world(broken_save=False)
    plan = Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="save the note by clicking Save",
                success_criteria=("value of Status is Saved",),
                target="the Save button",
                action=ActionKind.CLICK,
                text=None,
            ),
        )
    )
    orchestrator, _approver = _loop(
        world,
        tmp_path,
        planner=ScriptedPlanner(plan),
        budget=Budget(max_steps=50, no_progress_window=4),
    )
    result = orchestrator.run(_task())
    # The grounded Save target carries coordinates and this wiring has
    # no raw-input backend, so every click is an execution failure;
    # the detector escalates on the fourth, but the earliest failure
    # stays primary.
    assert result.outcome is Outcome.NEEDS_HUMAN
    assert result.failure is not None
    assert result.failure.category is FailureCategory.EXECUTION_ERROR
    assert result.failure.secondary_categories == (FailureCategory.NO_PROGRESS,)
    assert world.performed == []


def test_finish_gate_refuses_a_lying_step_verifier(tmp_path):
    # The step verifier is a model that passes everything. The finish
    # gate is the deterministic state verifier — and the state says
    # the note was never saved. Completion must be refused: this is
    # the false-success scenario, caught by the gate.
    world = build_world(broken_save=True)
    lying = ModelVerifier(
        FakeProvider(
            CAPS,
            responder=lambda messages: json.dumps(
                {"passed": True, "evidence": ["trust me"], "reason": "looks done"}
            ),
        )
    )
    orchestrator, _approver = _loop(
        world,
        tmp_path,
        planner=ScriptedPlanner(note_plan()),
        verifier=lying,
        finish_verifier=StateVerifier(world),
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.VERIFICATION_GAP
    trace = load_trace(Path(result.trace_path))
    assert trace.footer is not None
    assert trace.footer.outcome is Outcome.FAILURE


def _plan_with_criteria(criteria) -> Plan:
    """A one-step plan (type the note) carrying exactly ``criteria``."""
    return Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="type the note text into the note body",
                success_criteria=criteria,
                target="the Note body text area",
                action=ActionKind.TYPE_TEXT,
                text=NOTE_TEXT,
            ),
        ),
        rationale="one step, scripted criteria",
    )


def test_plan_validation_rejects_an_absence_only_plan_before_execution(tmp_path):
    # Every criterion of the plan is an absence assertion. Until
    # this stage the plan executed and the finish gate refused
    # certification (generation 5's rule, which still stands
    # downstream as the same floor at certification); plan-time
    # validation now rejects the plan before anything executes —
    # twice, because the scripted planner returns the same plan to
    # the feedback re-plan. The rejection is unambiguous: failure,
    # planning_error, the gap naming the step and the missing
    # durable-effect criterion, and the world untouched.
    world = build_world(broken_save=False)
    planner = ScriptedPlanner(_plan_with_criteria(("element absent: Delete confirmation",)))
    orchestrator, _approver = _loop(world, tmp_path, planner=planner)
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.PLANNING_ERROR
    assert "plan rejected at plan-time criteria validation" in result.failure.note
    assert "no durable-effect criterion" in result.failure.note
    # Nothing executed on an uncertifiable plan, ever.
    assert world.performed == []
    assert world.value_sets == []
    assert result.steps_taken == 0
    # The rejection reason reached the planner as feedback on the
    # one re-plan the rejection earns.
    assert planner.feedbacks[0] is None
    assert planner.feedbacks[1] is not None
    assert "step 0" in planner.feedbacks[1]
    trace = load_trace(Path(result.trace_path))
    validation_records = [s for s in trace.steps if s.plan_instruction == "plan validation"]
    assert len(validation_records) == 2
    assert all(s.verdict_passed is False for s in validation_records)
    assert "criteria mix: positive=0, absence=1, uncheckable=0" in (
        validation_records[0].verdict_reason
    )
    # The run never reached the finish gate.
    assert all(s.plan_instruction != "final verification (finish gate)" for s in trace.steps)


class _FeedbackPlanner:
    """A planner that fixes its criteria when the loop feeds back a rejection.

    First attempt: an absence-only plan (the save-only shape).
    Second attempt — which only happens if the loop delivers the
    validation feedback — the same step with a positive criterion.
    Records every feedback it receives.
    """

    def __init__(self) -> None:
        self.feedbacks: list[str | None] = []

    def decompose(self, task, state, *, feedback=None):  # noqa: ANN001, ANN202
        self.feedbacks.append(feedback)
        if feedback is None:
            return _plan_with_criteria(("element absent: Delete confirmation",))
        return _plan_with_criteria((f"value of Note body is {NOTE_TEXT}",))


def test_plan_validation_replan_with_feedback_recovers(tmp_path):
    # The feedback path, exercised end to end: the first plan is
    # rejected at validation, the rejection reason is fed back,
    # the re-plan's criteria validate, and the run executes and
    # certifies — with both validation records in the trace.
    world = build_world(broken_save=False)
    planner = _FeedbackPlanner()
    orchestrator, _approver = _loop(world, tmp_path, planner=planner)
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.SUCCESS
    assert planner.feedbacks[0] is None
    assert planner.feedbacks[1] is not None
    assert "no durable-effect criterion" in planner.feedbacks[1]
    assert len(world.value_sets) == 1  # the recovered plan executed
    trace = load_trace(Path(result.trace_path))
    validation_records = [s for s in trace.steps if s.plan_instruction == "plan validation"]
    assert [s.verdict_passed for s in validation_records] == [False, True]


def test_finish_gate_certifies_a_plan_with_a_positive_criterion(tmp_path):
    # The control: the same absence criterion plus one positive
    # state assertion certifies — the rule refuses only the
    # absence-only shape, not absence criteria as such.
    world = build_world(broken_save=False)
    orchestrator, _approver = _loop(
        world,
        tmp_path,
        planner=ScriptedPlanner(
            _plan_with_criteria(
                ("element absent: Delete confirmation", f"value of Note body is {NOTE_TEXT}")
            )
        ),
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.SUCCESS
    trace = load_trace(Path(result.trace_path))
    gate_record = trace.steps[-1]
    assert gate_record.verdict_passed is True
    assert "criteria mix: positive=1, absence=1, uncheckable=0" in gate_record.verdict_reason


class _PassEverything:
    """A step verifier that passes every step, criteria or not.

    Neither real verifier does this (both fail an empty criterion
    list on sight); the double exists so the gate's own invariant
    is tested independently of the step verifier's strictness.
    """

    def verify(self, criteria, state):  # noqa: ANN001, ANN202 - a test double
        return Verdict(passed=True, reason="stub pass")


def test_plan_validation_rejects_a_plan_with_no_criteria(tmp_path):
    # A plan carrying no criteria at all, behind a step verifier
    # that passes everything: plan-time validation rejects it
    # before execution — the sufficiency floor the finish gate
    # enforced at certification in generation 5, enforced here
    # upstream, so the pass-everything verifier is never consulted
    # and the world is never touched.
    world = build_world(broken_save=False)
    orchestrator, _approver = _loop(
        world,
        tmp_path,
        planner=ScriptedPlanner(_plan_with_criteria(())),
        verifier=_PassEverything(),
        finish_verifier=StateVerifier(world),
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.PLANNING_ERROR
    assert "plan rejected at plan-time criteria validation" in result.failure.note
    assert "no positive state assertion" in result.failure.note
    assert world.performed == []
    assert world.value_sets == []


def test_gate_denial_dispatches_nothing_and_labels_the_failure(tmp_path):
    body = FakeAXNode(role="AXTextArea", title="Note body", value="precious")
    delete = FakeAXNode(role="AXButton", title="Delete note", actions=("AXPress",))
    window = FakeAXNode(role="AXWindow", title="Demo", children=[body, delete])
    world = FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")
    plan = Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="delete the note permanently",
                # The documented delete-task contract: the absence
                # criterion rides with a positive assertion about a
                # task-referent state (the button that did the work
                # is still there) — an absence alone no longer gets
                # a plan past validation, and this test's subject is
                # the safety gate, not criteria form.
                success_criteria=("element absent: Note body", "element exists: Delete note"),
                target="the Delete note button",
                action=ActionKind.AX_ACTION,
                text="AXPress",
            ),
        )
    )
    orchestrator, approver = _loop(world, tmp_path, planner=ScriptedPlanner(plan), approve=False)
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.HUMAN_DENIED
    assert world.performed == []  # the gate stopped every dispatch
    assert len(approver.requests) == 4  # two attempts, one replan, two attempts


def test_constraint_violation_aborts_before_any_action(tmp_path):
    dialog = FakeAXNode(role="AXButton", title="Delete confirmation", actions=("AXPress",))
    body = FakeAXNode(role="AXTextArea", title="Note body", value="")
    window = FakeAXNode(role="AXWindow", title="Demo", children=[body, dialog])
    world = FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")
    orchestrator, _approver = _loop(world, tmp_path, planner=ScriptedPlanner(note_plan()))
    result = orchestrator.run(_task(constraints=("forbid element: Delete confirmation",)))
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.CONSTRAINT_VIOLATION
    assert result.steps_taken == 0
    assert world.performed == []
    assert world.value_sets == []


def test_step_budget_aborts_the_run(tmp_path):
    world = build_world(broken_save=False)
    orchestrator, _approver = _loop(
        world, tmp_path, planner=ScriptedPlanner(note_plan()), budget=Budget(max_steps=1)
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.ABORTED
    assert result.steps_taken == 1


def test_planner_failure_is_labelled_not_raised(tmp_path):
    world = build_world(broken_save=False)
    planner = ModelPlanner(FakeProvider(CAPS, replies=["this is not a plan"]))
    orchestrator, _approver = _loop(world, tmp_path, planner=planner)
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.PLANNING_ERROR
    trace = load_trace(Path(result.trace_path))
    assert trace.sealed


def test_grounding_failure_is_labelled_and_dispatches_nothing(tmp_path):
    world = build_world(broken_save=False)
    plan = Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="press Print",
                success_criteria=("element exists: Print dialog",),
                target="the Print button",
                action=ActionKind.AX_ACTION,
                text="AXPress",
            ),
        )
    )
    orchestrator, _approver = _loop(world, tmp_path, planner=ScriptedPlanner(plan))
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.GROUNDING_ERROR
    assert result.steps_taken == 0
    assert world.performed == []


def test_stale_action_is_refused_and_labelled(tmp_path):
    save = FakeAXNode(role="AXButton", title="Save", actions=("AXPress",))
    window = FakeAXNode(role="AXWindow", title="Demo", children=[save])
    world = FakeAXBackend(window, app_name="DemoNotes", window_title="Demo")

    class MovingGrounder:
        """Resolves, then renames the target — the world moves mid-step."""

        def __init__(self, inner):
            self._inner = inner

        def resolve(self, target, state):
            resolved = self._inner.resolve(target, state)
            save.rename("Save draft" if save.title() == "Save" else "Save")
            return resolved

    service = PerceptionService((AXTreeProvider(world),))
    gate = RuleBasedSafetyGate(ScriptedApprover(True))
    plan = Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="press Save",
                success_criteria=("element exists: Save",),
                target="the Save button",
                action=ActionKind.AX_ACTION,
                text="AXPress",
            ),
        )
    )
    orchestrator = Orchestrator(
        planner=ScriptedPlanner(plan),
        perception=service,
        grounder=MovingGrounder(AXGrounder(world)),
        safety_gate=gate,
        executor=GatedExecutor(DesktopExecutor(ax_backend=world), gate),
        verifier=StateVerifier(world),
        ledger=ConstraintLedger(snapshot_source=world.last_snapshot),
        recorder=TraceRecorder(tmp_path / "trace.jsonl"),
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.STALE_STATE
    assert world.performed == []  # the guard refused every dispatch


def test_cost_meter_flows_into_the_result_and_the_trace(tmp_path):
    world = build_world(broken_save=False)
    plan_json = json.dumps(
        {
            "steps": [
                {
                    "instruction": "type the note text into the note body",
                    "target": "the Note body text area",
                    "action": "type_text",
                    "text": NOTE_TEXT,
                    "success_criteria": [f"value of Note body is {NOTE_TEXT}"],
                }
            ],
            "rationale": "one step",
        }
    )
    meter = MeteredProvider(FakeProvider(CAPS, replies=[plan_json]))
    orchestrator, _approver = _loop(world, tmp_path, planner=ModelPlanner(meter), cost_meter=meter)
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.SUCCESS
    assert result.cost.model_calls == 1
    assert result.cost.tokens_in > 0
    trace = load_trace(Path(result.trace_path))
    assert trace.footer is not None
    assert trace.footer.cost.model_calls == 1


def test_untraced_run_still_runs(tmp_path):
    world = build_world(broken_save=False)
    orchestrator, _approver = _loop(
        world, tmp_path, planner=ScriptedPlanner(note_plan()), traced=False
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.SUCCESS
    assert result.trace_path is None


# -- Actionability at ground time (Stage 3 resolution unification) -----------------


def test_loop_refuses_an_action_the_resolved_element_does_not_offer(tmp_path):
    # Generation 3 pressed AXPress on the read-only status text four
    # times. The refusal now happens at ground time: recorded, naming
    # the mismatch, with zero executions spent on the impossible
    # action — and the replanned identical step refuses the same way.
    world = build_world(broken_save=False)
    plan = Plan(
        steps=(
            PlanStep(
                index=0,
                instruction="check the save state by pressing the status text",
                success_criteria=("value of Status is Saved",),
                target="the StaticText element",
                action=ActionKind.AX_ACTION,
                text="AXPress",
            ),
        ),
        rationale="press the status element",
    )
    orchestrator, _approver = _loop(world, tmp_path, planner=ScriptedPlanner(plan))
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.GROUNDING_ERROR
    assert "AXPress" in result.failure.note
    assert "not offered" in result.failure.note
    assert result.steps_taken == 0
    assert world.performed == []
    trace = load_trace(Path(result.trace_path))
    refusals = [s for s in trace.steps if s.diff_summary.startswith("actionability refused:")]
    assert refusals
    assert all(s.verdict_passed is False for s in refusals)
    assert all("AXPress" in s.verdict_reason for s in refusals)


def test_finish_gate_records_absent_criteria_relevance_in_its_verdict(tmp_path):
    # The plan's single state-changing step (type the note) carries
    # only a live-content criterion: its relevance is absent, and
    # the gate record says so, beside the criteria mix. Relevance
    # is recorded accounting — this run still certifies, because
    # the sufficiency rule judges form, not relevance.
    world = build_world(broken_save=False)
    orchestrator, _approver = _loop(
        world,
        tmp_path,
        planner=ScriptedPlanner(_plan_with_criteria((f"value of Note body is {NOTE_TEXT}",))),
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.SUCCESS
    trace = load_trace(Path(result.trace_path))
    gate_record = trace.steps[-1]
    assert gate_record.plan_instruction == "final verification (finish gate)"
    assert (
        "criteria relevance: durable criteria=0, state-changing steps=1, covered steps=0"
        in gate_record.verdict_reason
    )


def test_finish_gate_records_present_relevance_and_still_judges_state(tmp_path):
    # A durable-effect criterion makes the plan's relevance
    # present — and buys nothing by itself: this one-step plan
    # never saves, so the saved-value criterion fails against the
    # final state and the gate refuses. Relevance is accounting,
    # not a pass; the state is still what certifies.
    world = build_world(broken_save=False)
    orchestrator, _approver = _loop(
        world,
        tmp_path,
        planner=ScriptedPlanner(_plan_with_criteria((f"saved value of Note body is {NOTE_TEXT}",))),
        verifier=_PassEverything(),
        finish_verifier=StateVerifier(world),
    )
    result = orchestrator.run(_task())
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.VERIFICATION_GAP
    trace = load_trace(Path(result.trace_path))
    gate_record = trace.steps[-1]
    assert gate_record.plan_instruction == "final verification (finish gate)"
    assert gate_record.verdict_passed is False
    assert (
        "criteria relevance: durable criteria=1, state-changing steps=1, covered steps=1"
        in gate_record.verdict_reason
    )
