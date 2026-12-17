"""LLM 클라이언트 추상화. 제공사를 바꿔도 검색 · 답변 · agent 코드는 그대로 둔다.

    from lawlens.core.llm import get_llm
    text = get_llm().complete(system="...", user="...")

제공사와 모델은 .env 의 LLM_PROVIDER · LLM_MODEL 로 고른다. 현재 구현: openai, anthropic (API 키),
claude-code (Claude Code CLI, 구독 로그인. API 키를 쓰지 않는다. LLM_MODEL=sonnet 처럼 CLI 모델 이름).
"""

from functools import lru_cache
from typing import Any, Protocol

from lawlens.core.config import get_settings


class LLM(Protocol):
    model: str

    def complete(
        self,
        system: str,
        user: str,
        max_tokens: int = 2048,
        reasoning_effort: str | None = None,
    ) -> str:
        """reasoning_effort 를 주면 이 호출에만 설정값 대신 쓴다."""
        ...


class LLMError(RuntimeError):
    """설정 누락, 잘린 응답, 빈 응답처럼 호출한 쪽이 처리해야 하는 실패."""


class OpenAILLM:
    """OpenAI Responses API 구현체.

    - store=False: 요청 · 응답을 OpenAI 쪽에 보관하지 않는다.
    - gpt-5 계열은 추론 토큰도 max_tokens(max_output_tokens) 안에서 쓴다.
      한도에 걸려 잘리면 빈 문자열 대신 LLMError 를 낸다.
    """

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        reasoning_effort: str | None = None,
        client: Any = None,
    ) -> None:
        if client is None:
            if not api_key:
                raise LLMError("OPENAI_API_KEY 가 설정되지 않았습니다 (.env 확인)")
            from openai import OpenAI

            client = OpenAI(api_key=api_key)
        self._client = client
        self.model = model
        self.reasoning_effort = reasoning_effort
        # 누적 사용량 (비용 측정용). output 에는 추론 토큰이 포함된다.
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    def complete(
        self,
        system: str,
        user: str,
        max_tokens: int = 2048,
        reasoning_effort: str | None = None,
    ) -> str:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "instructions": system,
            "input": user,
            "max_output_tokens": max_tokens,
            "store": False,
        }
        effort = reasoning_effort or self.reasoning_effort
        if effort:
            kwargs["reasoning"] = {"effort": effort}

        resp = self._client.responses.create(**kwargs)
        self.calls += 1
        usage = getattr(resp, "usage", None)
        if usage is not None:
            self.input_tokens += usage.input_tokens
            self.output_tokens += usage.output_tokens

        if resp.status == "incomplete":
            reason = resp.incomplete_details.reason if resp.incomplete_details else "unknown"
            raise LLMError(
                f"응답이 중간에 끊겼습니다 ({reason}). "
                "max_tokens 를 늘리거나 LLM_REASONING_EFFORT 를 낮춰 보세요."
            )
        text: str = resp.output_text
        if not text.strip():
            raise LLMError(f"빈 응답 (status={resp.status})")
        return text


# thinking={"type": "disabled"} 를 400 으로 거절하는 모델. 생각하기를 끄는 대신 effort 만 낮춘다.
_NO_DISABLED_THINKING = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5")

# Claude Code CLI 호출 제한 시간(초). 평가에서 재정렬 한 번은 중앙값 약 5초였다.
_CLAUDE_CODE_TIMEOUT = 60


class AnthropicLLM:
    """Anthropic Messages API 구현체 (예: claude-haiku-5-5).

    reasoning_effort 는 OpenAI 와 같은 이름을 받는다. "none" 이면 생각하기(thinking)를 끄고
    effort 를 low 로 둔다 (끌 수 없는 모델은 effort 만 low). low · medium · high 는 output_config.effort 로 그대로 넘긴다.
    안전 분류기 거절(stop_reason=refusal)과 max_tokens 잘림은 LLMError 로 알린다.
    """

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        reasoning_effort: str | None = None,
        client: Any = None,
    ) -> None:
        if client is None:
            if not api_key:
                raise LLMError("ANTHROPIC_API_KEY 가 설정되지 않았습니다 (.env 확인)")
            import anthropic

            client = anthropic.Anthropic(api_key=api_key)
        self._client = client
        self.model = model
        self.reasoning_effort = reasoning_effort
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    def complete(
        self,
        system: str,
        user: str,
        max_tokens: int = 2048,
        reasoning_effort: str | None = None,
    ) -> str:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        effort = reasoning_effort or self.reasoning_effort
        if effort == "none":
            if not self.model.startswith(_NO_DISABLED_THINKING):
                kwargs["thinking"] = {"type": "disabled"}
            kwargs["output_config"] = {"effort": "low"}
        elif effort:
            kwargs["output_config"] = {"effort": effort}

        resp = self._client.messages.create(**kwargs)
        self.calls += 1
        usage = getattr(resp, "usage", None)
        if usage is not None:
            self.input_tokens += usage.input_tokens
            self.output_tokens += usage.output_tokens

        if resp.stop_reason == "refusal":
            raise LLMError("안전 분류기가 응답을 거절했습니다 (stop_reason=refusal)")
        if resp.stop_reason == "max_tokens":
            raise LLMError("응답이 중간에 끊겼습니다 (max_tokens). max_tokens 를 늘려 보세요.")
        text = "".join(b.text for b in resp.content if b.type == "text")
        if not text.strip():
            raise LLMError(f"빈 응답 (stop_reason={resp.stop_reason})")
        return text


def make_llm(
    model: str, reasoning_effort: str | None = None, timeout: int = _CLAUDE_CODE_TIMEOUT
) -> LLM:
    """모델 이름으로 제공사를 정해 만든다.

    claude-code:<모델> 은 Claude Code CLI (구독, API 키 안 씀), claude-* 는 anthropic, 나머지는 openai.
    timeout 은 claude-code 일 때 CLI 제한 시간(초).
    """
    if model.startswith("claude-code:"):
        from lawlens.core.claude_code import ClaudeCodeLLM

        return ClaudeCodeLLM(model.split(":", 1)[1], timeout=timeout)
    s = get_settings()
    if model.startswith("claude"):
        key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None
        return AnthropicLLM(model, api_key=key, reasoning_effort=reasoning_effort)
    key = s.openai_api_key.get_secret_value() if s.openai_api_key else None
    return OpenAILLM(model, api_key=key, reasoning_effort=reasoning_effort)


@lru_cache
def get_llm() -> LLM:
    """설정(.env)에 맞는 LLM 을 만든다. 프로세스당 하나를 재사용한다."""
    s = get_settings()
    if s.llm_provider == "openai":
        key = s.openai_api_key.get_secret_value() if s.openai_api_key else None
        return OpenAILLM(s.llm_model, api_key=key, reasoning_effort=s.llm_reasoning_effort)
    if s.llm_provider == "anthropic":
        key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else None
        return AnthropicLLM(s.llm_model, api_key=key, reasoning_effort=s.llm_reasoning_effort)
    if s.llm_provider == "claude-code":
        return make_llm(f"claude-code:{s.llm_model}")
    raise LLMError(
        f"지원하지 않는 LLM_PROVIDER: {s.llm_provider!r} (현재: openai, anthropic, claude-code)"
    )
