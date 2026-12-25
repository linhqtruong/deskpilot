"""Interface tests: components exist, wire up, and fail honestly.

Born as the Stage 0 scaffold tests — every not-yet-implemented
component raised NotImplementedError naming its stage — and updated
stage by stage as the implementations landed, most recently in
Stage 3 (the agent loop, the provider transports, vision grounding,
ledger violation checks). The contract that survives every stage: a
component that cannot do its job says so, in the open, and never
pretends.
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
    def decompose(self, task, state, *, feedback=None):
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


def test_ledger_violations_on_an_empty_ledger_is_empty():
    ledger = ConstraintLedger()
    assert ledger.violations(StateView(ax_revision=1)) == ()


def test_orchestrator_run_fails_closed_when_perception_is_unavailable():
    # The scaffold orchestrator's perception service has no providers:
    # the Stage 3 loop records that as a labelled failure rather than
    # raising out of run() or inventing a state to plan against.
    orchestrator = _orchestrator()
    result = orchestrator.run(Task(task_id="t-1", instruction="do a thing"))
    assert result.outcome is Outcome.FAILURE
    assert result.failure is not None
    assert result.failure.category is FailureCategory.EXECUTION_ERROR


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
    # Grounding is implemented in Stage 3 — as a model task. With no
    # model attached the provider refuses rather than guessing a point.
    with pytest.raises(RuntimeError):
        vision.ground(shot.screenshot_ref, "the OK button")


def test_ollama_provider_requires_declared_capabilities():
    provider = OllamaProvider(OllamaConfig(model="qwen3-vl"))
    with pytest.raises(RuntimeError):
        _ = provider.capabilities

    def stub_transport(url, payload, headers):
        return {
            "model": "qwen3-vl",
            "message": {"role": "assistant", "content": "hello"},
            "prompt_eval_count": 11,
            "eval_count": 7,
        }

    declared = OllamaProvider(
        OllamaConfig(model="qwen3-vl", capabilities=CAPS), transport=stub_transport
    )
    assert declared.capabilities is CAPS
    # Stage 3: complete() is implemented, exercised here through the
    # stub transport — no Ollama server exists in this test.
    completion = declared.complete([])
    assert completion.text == "hello"
    assert completion.tokens_in == 11
    assert completion.tokens_out == 7


def test_api_provider_reads_key_from_environment(monkeypatch):
    def stub_transport(url, payload, headers):
        assert headers["Authorization"] == "Bearer test-only-value"
        return {
            "model": "m",
            "choices": [{"message": {"role": "assistant", "content": "hi"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        }

    provider = APIProvider(
        APIConfig(
            model="m",
            base_url="https://example.invalid",
            api_key_env="DESKPILOT_TEST_KEY",
            capabilities=CAPS,
        ),
        transport=stub_transport,
    )
    monkeypatch.delenv("DESKPILOT_TEST_KEY", raising=False)
    with pytest.raises(RuntimeError):
        _ = provider.api_key
    monkeypatch.setenv("DESKPILOT_TEST_KEY", "test-only-value")
    assert provider.api_key == "test-only-value"
    completion = provider.complete([])
    assert completion.text == "hi"
    assert completion.tokens_in == 5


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


def test_failure_label_secondary_categories_round_trip_and_default():
    label = FailureLabel(
        category=FailureCategory.EXECUTION_ERROR,
        step_index=0,
        note="click had no raw input backend",
        secondary_categories=(FailureCategory.NO_PROGRESS,),
    )
    assert FailureLabel.from_dict(label.to_dict()) == label
    legacy = {"category": "execution_error", "step_index": 0, "note": "old trace"}
    assert FailureLabel.from_dict(legacy).secondary_categories == ()


def test_record_hash_is_deterministic_and_sensitive():
    payload = {"a": 1, "b": "x"}
    first = record_hash(0, "header", "0" * 64, payload)
    assert first == record_hash(0, "header", "0" * 64, payload)
    assert first != record_hash(1, "header", "0" * 64, payload)
    assert first != record_hash(0, "header", "0" * 64, {"a": 2, "b": "x"})
    assert len(first) == 64
