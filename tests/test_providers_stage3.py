"""Stage 3 provider tests: the fake, the meter, and the transports.

Every test runs against stub transports and scripted replies — no
Ollama server, no API, no network. That is the point of the transport
seam: the providers' request shapes and reply parsing are proven
here, and a live server becomes a wiring decision, not a code path.
"""

import pytest

from deskpilot.providers.api import APIConfig, APIProvider
from deskpilot.providers.base import ChatMessage, ModelCapabilities
from deskpilot.providers.fake import FakeProvider
from deskpilot.providers.metering import MeteredProvider
from deskpilot.providers.ollama import OllamaConfig, OllamaProvider

CAPS = ModelCapabilities(
    model_id="fake-model",
    vision=True,
    grounding=True,
    tool_calling=False,
    context_window=32768,
)

MESSAGES = [ChatMessage(role="user", content="say hello please")]


# -- FakeProvider -----------------------------------------------------------


def test_fake_provider_consumes_its_script_in_order():
    provider = FakeProvider(CAPS, replies=["first", "second"])
    assert provider.complete(MESSAGES).text == "first"
    assert provider.complete(MESSAGES).text == "second"
    assert len(provider.calls) == 2


def test_fake_provider_responder_sees_the_messages():
    def responder(messages):
        return f"saw {len(messages)} messages"

    provider = FakeProvider(CAPS, responder=responder)
    completion = provider.complete(MESSAGES)
    assert completion.text == "saw 1 messages"
    assert completion.model == "fake-model"
    assert completion.tokens_in == 3  # whitespace-split stand-in accounting
    assert completion.tokens_out == 3


def test_fake_provider_exhausted_script_raises():
    provider = FakeProvider(CAPS, replies=["only"])
    provider.complete(MESSAGES)
    with pytest.raises(RuntimeError, match="exhausted"):
        provider.complete(MESSAGES)


def test_fake_provider_rejects_two_reply_sources():
    with pytest.raises(ValueError, match="not both"):
        FakeProvider(CAPS, replies=["x"], responder=lambda messages: "y")


# -- MeteredProvider ----------------------------------------------------------


def test_metered_provider_accumulates_calls_and_tokens():
    meter = MeteredProvider(FakeProvider(CAPS, replies=["one two", "three"]))
    assert meter.capabilities is CAPS
    meter.complete(MESSAGES)
    meter.complete(MESSAGES)
    snapshot = meter.snapshot()
    assert snapshot.model_calls == 2
    assert snapshot.tokens_in == 6
    assert snapshot.tokens_out == 3
    meter.reset()
    assert meter.snapshot().model_calls == 0


def test_metered_provider_counts_failed_calls():
    def boom(messages):
        raise RuntimeError("model is down")

    meter = MeteredProvider(FakeProvider(CAPS, responder=boom))
    with pytest.raises(RuntimeError, match="model is down"):
        meter.complete(MESSAGES)
    snapshot = meter.snapshot()
    assert snapshot.model_calls == 1
    assert snapshot.tokens_in == 0


# -- OllamaProvider over a stub transport -------------------------------------


def _ollama_stub(captured):
    def transport(url, payload, headers):
        captured.append((url, payload, headers))
        return {
            "model": "qwen3-vl:8b",
            "message": {"role": "assistant", "content": "local hello"},
            "prompt_eval_count": 42,
            "eval_count": 9,
        }

    return transport


def test_ollama_provider_posts_chat_shape_and_parses_reply():
    captured = []
    provider = OllamaProvider(
        OllamaConfig(model="qwen3-vl:8b", capabilities=CAPS),
        transport=_ollama_stub(captured),
    )
    completion = provider.complete(MESSAGES, max_tokens=64)
    assert completion.text == "local hello"
    assert completion.tokens_in == 42
    assert completion.tokens_out == 9
    url, payload, _headers = captured[0]
    assert url == "http://localhost:11434/api/chat"
    assert payload["model"] == "qwen3-vl:8b"
    assert payload["stream"] is False
    assert payload["messages"] == [{"role": "user", "content": "say hello please"}]
    assert payload["options"] == {"num_predict": 64}


def test_ollama_provider_sends_temperature_only_when_configured():
    captured = []
    provider = OllamaProvider(
        OllamaConfig(model="qwen3-vl:8b", capabilities=CAPS, temperature=0.0),
        transport=_ollama_stub(captured),
    )
    provider.complete(MESSAGES)
    _url, payload, _headers = captured[0]
    assert payload["options"] == {"temperature": 0.0}

    captured.clear()
    unconfigured = OllamaProvider(
        OllamaConfig(model="qwen3-vl:8b", capabilities=CAPS),
        transport=_ollama_stub(captured),
    )
    unconfigured.complete(MESSAGES)
    _url, payload, _headers = captured[0]
    assert "options" not in payload


def test_ollama_provider_rejects_a_reply_without_a_message():
    provider = OllamaProvider(
        OllamaConfig(model="m", capabilities=CAPS),
        transport=lambda url, payload, headers: {"model": "m"},
    )
    with pytest.raises(RuntimeError, match="no message"):
        provider.complete(MESSAGES)


def test_ollama_provider_requires_capabilities_before_calling():
    calls = []

    def transport(url, payload, headers):
        calls.append(url)
        return {}

    provider = OllamaProvider(OllamaConfig(model="m"), transport=transport)
    with pytest.raises(RuntimeError, match="capability manifest"):
        provider.complete(MESSAGES)
    assert calls == []


# -- APIProvider over a stub transport ----------------------------------------


def _api_stub(captured, reply):
    def transport(url, payload, headers):
        captured.append((url, payload, headers))
        return reply

    return transport


def test_api_provider_sends_bearer_key_and_parses_choices(monkeypatch):
    monkeypatch.setenv("DESKPILOT_STAGE3_KEY", "test-only")
    captured = []
    reply = {
        "model": "hosted-1",
        "choices": [{"message": {"role": "assistant", "content": "hosted hello"}}],
        "usage": {"prompt_tokens": 13, "completion_tokens": 4},
    }
    provider = APIProvider(
        APIConfig(
            model="hosted-1",
            base_url="https://api.example.invalid/v1",
            api_key_env="DESKPILOT_STAGE3_KEY",
            capabilities=CAPS,
        ),
        transport=_api_stub(captured, reply),
    )
    completion = provider.complete(MESSAGES, max_tokens=32)
    assert completion.text == "hosted hello"
    assert completion.tokens_in == 13
    assert completion.tokens_out == 4
    url, payload, headers = captured[0]
    assert url == "https://api.example.invalid/v1/chat/completions"
    assert headers["Authorization"] == "Bearer test-only"
    assert payload["max_tokens"] == 32


def test_api_provider_without_key_never_calls_the_transport(monkeypatch):
    monkeypatch.delenv("DESKPILOT_STAGE3_KEY", raising=False)
    captured = []
    provider = APIProvider(
        APIConfig(
            model="hosted-1",
            base_url="https://api.example.invalid/v1",
            api_key_env="DESKPILOT_STAGE3_KEY",
            capabilities=CAPS,
        ),
        transport=_api_stub(captured, {}),
    )
    with pytest.raises(RuntimeError, match="DESKPILOT_STAGE3_KEY"):
        provider.complete(MESSAGES)
    assert captured == []


def test_api_provider_rejects_an_empty_choices_reply(monkeypatch):
    monkeypatch.setenv("DESKPILOT_STAGE3_KEY", "test-only")
    provider = APIProvider(
        APIConfig(
            model="hosted-1",
            base_url="https://api.example.invalid/v1",
            api_key_env="DESKPILOT_STAGE3_KEY",
            capabilities=CAPS,
        ),
        transport=_api_stub([], {"choices": []}),
    )
    with pytest.raises(RuntimeError, match="no choices"):
        provider.complete(MESSAGES)
