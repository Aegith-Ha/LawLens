"""답변 API 요청 스키마. 답변은 항상 오늘 시행 중인 법령(현행)으로 한다."""

from pydantic import BaseModel, Field


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
