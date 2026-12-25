"""Stage 0 scaffold tests: interfaces exist, wire up, and fail honestly.

Nothing in Stage 0 pretends to work: every not-yet-implemented
component raises NotImplementedError naming its stage, and these tests
pin that contract so a later stage cannot silently leave a stub behind
without updating the suite.
"""

import pytest

from deskpilot import __version__
from deskpilot.ledger import ConstraintLedger
from deskpilot.orchestrator import Orchestrator
from deskpilot.perception.ax import AXTreeProvider
from deskpilot.perception.fake import FakeAXBackend, FakeAXNode
from deskpilot.perception.service import PerceptionService
from deskpilot.perception.vision import VisionProvider
from deskpilot.providers.api import APIConfig, APIProvider
from deskpilot.providers.base import ModelCapabilities
from deskpilot.providers.ollama import OllamaConfig, OllamaProvider
from deskpilot.trace import RunFooter, RunHeader, StepRecord, record_hash
from deskpilot.types import (
    CostAccounting,
    FailureCategory,
    FailureLabel,
    Outcome,
    StateView,
    Task,
)

CAPS = ModelCapabilities(
    model_id="fixture-model",
    vision=True,
    grounding=True,
    tool_calling=False,
    context_window=32768,
)


class _Planner:
    def decompose(self, task, state):
        raise AssertionError("not used in scaffold tests")


class _Grounder:
    def resolve(self, target, state):
        raise AssertionError("not used in scaffold tests")


class _SafetyGate:
    def classify(self, action):
        raise AssertionError("not used in scaffold tests")

    def request_approval(self, action, *, reason):
        raise AssertionError("not used in scaffold tests")


class _Executor:
    def execute(self, action):
        raise AssertionError("not used in scaffold tests")


class _Verifier:
    def verify(self, criteria, state):
        raise AssertionError("not used in scaffold tests")


def _orchestrator() -> Orchestrator:
    return Orchestrator(
        planner=_Planner(),
        perception=PerceptionService(()),
        grounder=_Grounder(),
        safety_gate=_SafetyGate(),
        executor=_Executor(),
        verifier=_Verifier(),
        ledger=ConstraintLedger(),
    )


def test_version_is_set():
    assert __version__


def test_ledger_records_constraints_and_facts_in_order():
    ledger = ConstraintLedger()
    ledger.add_constraint("never delete the original")
    ledger.add_constraint("work only in the sandbox")
    ledger.record_fact("the export folder exists")
    assert ledger.constraints == ("never delete the original", "work only in the sandbox")
    assert ledger.facts == ("the export folder exists",)


def test_ledger_violations_waits_for_perception_stage():
    ledger = ConstraintLedger()
    with pytest.raises(NotImplementedError):
        ledger.violations(StateView(ax_revision=1))


def test_orchestrator_run_waits_for_agent_loop_stage():
    orchestrator = _orchestrator()
    with pytest.raises(NotImplementedError):
        orchestrator.run(Task(task_id="t-1", instruction="do a thing"))


def test_perception_providers_capture_in_stage_2(tmp_path):
    backend = FakeAXBackend(FakeAXNode(role="AXWindow", title="Demo"))
    view = AXTreeProvider(backend).capture()
    assert view.frontmost_app == "FakeApp"
    assert view.element_count == 1

    with pytest.raises(RuntimeError):
        PerceptionService(()).capture()

    class _StubScreenshot:
        def capture_png(self, path, *, region=None):
            path.write_bytes(b"\x89PNG\r\n\x1a\n")

    vision = VisionProvider(tmp_path, backend=_StubScreenshot())
    shot = vision.capture()
    assert shot.screenshot_ref is not None
    with pytest.raises(NotImplementedError):
        vision.ground(shot.screenshot_ref, "the OK button")


def test_ollama_provider_requires_declared_capabilities():
    provider = OllamaProvider(OllamaConfig(model="qwen3-vl"))
    with pytest.raises(RuntimeError):
        _ = provider.capabilities
    declared = OllamaProvider(OllamaConfig(model="qwen3-vl", capabilities=CAPS))
    assert declared.capabilities is CAPS
    with pytest.raises(NotImplementedError):
        declared.complete([])


def test_api_provider_reads_key_from_environment(monkeypatch):
    provider = APIProvider(
        APIConfig(model="m", base_url="https://example.invalid", api_key_env="DESKPILOT_TEST_KEY")
    )
    monkeypatch.delenv("DESKPILOT_TEST_KEY", raising=False)
    with pytest.raises(RuntimeError):
        _ = provider.api_key
    monkeypatch.setenv("DESKPILOT_TEST_KEY", "test-only-value")
    assert provider.api_key == "test-only-value"
    with pytest.raises(NotImplementedError):
        provider.complete([])


def test_trace_records_round_trip_through_dicts():
    header = RunHeader(
        task_id="t-1",
        instruction="write the summary",
        provider_id="fixture",
        model_id="scripted",
        host="fixture-host",
        started_at="2026-01-01T00:00:00Z",
        config={"arm": "fixture"},
    )
    assert RunHeader.from_dict(header.to_dict()) == header

    step = StepRecord(
        step_index=0,
        state_summary="empty folder",
        ax_revision=3,
        plan_instruction="write summary.txt",
        action_kind="shell",
        diff_changed=True,
        verdict_passed=True,
        cost=CostAccounting(model_calls=1, tokens_in=10, tokens_out=5),
    )
    assert StepRecord.from_dict(step.to_dict()) == step

    footer = RunFooter(
        outcome=Outcome.FAILURE,
        steps_taken=1,
        cost=CostAccounting(wall_clock_s=1.5),
        failure=FailureLabel(category=FailureCategory.EXECUTION_ERROR, step_index=0),
        finished_at="2026-01-01T00:00:01Z",
    )
    assert RunFooter.from_dict(footer.to_dict()) == footer


def test_record_hash_is_deterministic_and_sensitive():
    payload = {"a": 1, "b": "x"}
    first = record_hash(0, "header", "0" * 64, payload)
    assert first == record_hash(0, "header", "0" * 64, payload)
    assert first != record_hash(1, "header", "0" * 64, payload)
    assert first != record_hash(0, "header", "0" * 64, {"a": 2, "b": "x"})
    assert len(first) == 64
