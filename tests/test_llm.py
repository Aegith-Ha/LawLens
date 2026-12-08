from types import SimpleNamespace
from typing import Any

import pytest

from lawlens.generation.llm import LLMError, OpenAILLM


class FakeResponses:
    def __init__(self, resp: Any) -> None:
        self.resp = resp
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.resp


def _llm(resp: Any, **kw: Any) -> tuple[OpenAILLM, FakeResponses]:
    fake = FakeResponses(resp)
    return OpenAILLM("gpt-5.4-mini", client=SimpleNamespace(responses=fake), **kw), fake


def _resp(text: str = "답변", status: str = "completed", reason: str | None = None) -> Any:
    details = SimpleNamespace(reason=reason) if reason else None
    return SimpleNamespace(output_text=text, status=status, incomplete_details=details)


def test_complete_sends_request_and_returns_text() -> None:
    llm, fake = _llm(_resp("민법 제1조 [1]"))
    assert llm.complete("시스템", "질문", max_tokens=500) == "민법 제1조 [1]"
    assert fake.kwargs == {
        "model": "gpt-5.4-mini",
        "instructions": "시스템",
        "input": "질문",
        "max_output_tokens": 500,
        "store": False,
    }


def test_reasoning_effort_is_passed_when_set() -> None:
    llm, fake = _llm(_resp(), reasoning_effort="low")
    llm.complete("s", "u")
    assert fake.kwargs["reasoning"] == {"effort": "low"}


def test_incomplete_response_raises() -> None:
    llm, _ = _llm(_resp("", status="incomplete", reason="max_output_tokens"))
    with pytest.raises(LLMError, match="max_output_tokens"):
        llm.complete("s", "u")


def test_empty_response_raises() -> None:
    llm, _ = _llm(_resp("  "))
    with pytest.raises(LLMError, match="빈 응답"):
        llm.complete("s", "u")


def test_missing_api_key_raises() -> None:
    with pytest.raises(LLMError, match="OPENAI_API_KEY"):
        OpenAILLM("gpt-5.4-mini", api_key=None)
