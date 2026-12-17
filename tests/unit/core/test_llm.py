from types import SimpleNamespace
from typing import Any

import pytest

from lawlens.core.claude_code import ClaudeCodeLLM
from lawlens.core.llm import AnthropicLLM, LLMError, OpenAILLM, get_llm, make_llm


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


class FakeMessages:
    def __init__(self, resp: Any) -> None:
        self.resp = resp
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return self.resp


def _claude(stop: str = "end_turn", text: str = "3,1,2") -> tuple[AnthropicLLM, FakeMessages]:
    resp = SimpleNamespace(
        stop_reason=stop,
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=100, output_tokens=5),
    )
    fake = FakeMessages(resp)
    return AnthropicLLM("claude-haiku-5-5", client=SimpleNamespace(messages=fake)), fake


def test_anthropic_none_effort_disables_thinking_and_counts_tokens() -> None:
    llm, fake = _claude()
    assert llm.complete("sys", "질문", max_tokens=64, reasoning_effort="none") == "3,1,2"
    assert fake.kwargs["thinking"] == {"type": "disabled"}
    assert fake.kwargs["output_config"] == {"effort": "low"}
    assert fake.kwargs["system"] == "sys" and fake.kwargs["max_tokens"] == 64
    assert (llm.calls, llm.input_tokens, llm.output_tokens) == (1, 100, 5)

    llm.complete("sys", "질문", reasoning_effort="medium")
    assert "thinking" not in fake.kwargs and fake.kwargs["output_config"] == {"effort": "medium"}


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_anthropic_refusal_and_truncation_raise(stop: str) -> None:
    llm, _ = _claude(stop=stop)
    with pytest.raises(LLMError):
        llm.complete("sys", "질문")


def test_sonnet_5_5_none_effort_does_not_send_disabled_thinking() -> None:
    # Sonnet 5.5 는 thinking disabled 를 400 으로 거절한다
    _, fake = _claude()
    llm = AnthropicLLM("claude-sonnet-5-5", client=SimpleNamespace(messages=fake))
    llm.complete("sys", "질문", reasoning_effort="none")
    assert "thinking" not in fake.kwargs and fake.kwargs["output_config"] == {"effort": "low"}


def test_make_llm_claude_code_prefix_uses_cli() -> None:
    llm = make_llm("claude-code:sonnet")
    assert isinstance(llm, ClaudeCodeLLM) and llm.model == "claude-code:sonnet"


def test_get_llm_claude_code_provider_uses_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """LLM_PROVIDER=claude-code: 바꿔 쓰기 등 기본 LLM 도 API 키 없이 Claude Code CLI 로."""
    from lawlens.core import llm as llm_mod

    settings = SimpleNamespace(llm_provider="claude-code", llm_model="sonnet")
    monkeypatch.setattr(llm_mod, "get_settings", lambda: settings)
    get_llm.cache_clear()
    try:
        got = get_llm()
        assert isinstance(got, ClaudeCodeLLM) and got.model == "claude-code:sonnet"
    finally:
        get_llm.cache_clear()
