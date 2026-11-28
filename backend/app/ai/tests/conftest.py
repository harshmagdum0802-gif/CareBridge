"""Fixtures for the AI layer tests. Everything runs offline: the LLM is either absent or a
scripted fake object with the same interface as ``anthropic.Anthropic().messages``."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from app.ai import llm as llm_module
from app.ai.llm import LlmClient
from app.ai.tests import samples


@pytest.fixture(autouse=True)
def _offline_llm():
    """Every test starts with a client that has no key (offline), whatever the machine has."""
    llm_module.set_llm(LlmClient(api_key="", force_offline=False))
    yield
    llm_module.set_llm(None)


@pytest.fixture()
def critical():
    return samples.critical_heart_failure()


@pytest.fixture()
def copd():
    return samples.high_copd_discharged()


@pytest.fixture()
def low():
    return samples.low_risk_elective()


# --------------------------------------------------------------------------------------
# Fake Anthropic client
# --------------------------------------------------------------------------------------


def text_message(text: str, *, stop_reason: str = "end_turn", model: str = "fake-model") -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason,
                           stop_details=None, model=model,
                           usage=SimpleNamespace(input_tokens=100, output_tokens=40,
                                                 cache_creation_input_tokens=0, cache_read_input_tokens=0))


def tool_message(name: str, arguments: dict[str, Any], tool_id: str = "toolu_1") -> SimpleNamespace:
    message = text_message("")
    message.content = [SimpleNamespace(type="tool_use", id=tool_id, name=name, input=arguments)]
    message.stop_reason = "tool_use"
    return message


class _Stream:
    def __init__(self, message: SimpleNamespace) -> None:
        self._message = message

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    @property
    def text_stream(self):
        text = "".join(block.text for block in self._message.content if block.type == "text")
        for index in range(0, len(text), 24):
            yield text[index:index + 24]

    def get_final_message(self) -> SimpleNamespace:
        return self._message


class FakeMessages:
    def __init__(self, responder: Callable[[dict[str, Any]], Any]) -> None:
        self.responder = responder
        self.calls: list[dict[str, Any]] = []

    def _respond(self, kwargs: dict[str, Any]) -> SimpleNamespace:
        self.calls.append(kwargs)
        reply = self.responder(kwargs)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, SimpleNamespace):
            return reply
        if isinstance(reply, (dict, list)):
            reply = json.dumps(reply, ensure_ascii=False)
        return text_message(str(reply))

    def create(self, **kwargs: Any) -> SimpleNamespace:
        return self._respond(kwargs)

    def stream(self, **kwargs: Any) -> _Stream:
        return _Stream(self._respond(kwargs))


class FakeAnthropic:
    """Stands in for ``anthropic.Anthropic``. Has no ``beta`` attribute, so the wrapper uses
    ``messages.create`` / ``messages.stream`` directly."""

    def __init__(self, responder: Callable[[dict[str, Any]], Any]) -> None:
        self.messages = FakeMessages(responder)


def system_text(kwargs: dict[str, Any]) -> str:
    system = kwargs.get("system")
    return system[0]["text"] if isinstance(system, list) else str(system or "")


@pytest.fixture()
def make_live():
    """Install a live LlmClient backed by a scripted fake; returns the fake for assertions."""

    def factory(responder: Callable[[dict[str, Any]], Any]) -> FakeAnthropic:
        fake = FakeAnthropic(responder)
        llm_module.set_llm(LlmClient(client=fake, api_key="test-key", model="claude-test", fast_model="claude-test-fast",
                                     force_offline=False))
        return fake

    return factory
