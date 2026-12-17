"""답변 API 요청 스키마. 답변은 항상 오늘 시행 중인 법령(현행)으로 한다."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from lawlens.features.search.hybrid import SearchMode


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    # 이미 검색한 결과의 조문 키 "{law_id}:{article_no}" (순위 순). 주면 검색하지 않고 이 조문들을 근거로 쓴다
    keys: list[str] | None = Field(None, max_length=20)
    # keys 가 없을 때의 검색 조건. 검색 결과 limit 개를 함께 돌려준다
    limit: int = Field(10, ge=1, le=50)
    kinds: list[str] | None = None  # 법령 종류 (검색의 LAW_KINDS 키)
    mode: SearchMode = SearchMode.HYBRID


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)
    keys: list[str] = Field(default_factory=list, max_length=20)  # 도우미 답변이 인용한 조문 키


class ChatRequest(BaseModel):
    """대화 기록(오래된 것부터). 마지막은 이번에 답할 사용자 질문이다. 서버는 기록을 저장하지 않는다."""

    messages: list[ChatMessage] = Field(min_length=1, max_length=40)

    @field_validator("messages")
    @classmethod
    def _last_is_question(cls, v: list[ChatMessage]) -> list[ChatMessage]:
        if v[-1].role != "user":
            raise ValueError("마지막 메시지는 사용자 질문이어야 합니다")
        if len(v[-1].content.strip()) > 1000:
            raise ValueError("질문은 1000자까지 쓸 수 있습니다")
        return v
