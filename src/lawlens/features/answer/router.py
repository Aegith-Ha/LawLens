"""답변 API. 요청을 검증하고 service 를 부르기만 한다."""

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lawlens.core.database import get_session
from lawlens.features.answer.deps import get_answer_service
from lawlens.features.answer.schemas import AnswerRequest
from lawlens.features.answer.service import AnswerError, AnswerService

router = APIRouter(prefix="/api", tags=["answer"])


@router.post("/answer")
def answer(
    req: AnswerRequest,
    service: Annotated[AnswerService, Depends(get_answer_service)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    """질문 → 검색 → 근거 조문을 인용한 답변 (LLM 1회 + 검색 설정의 LLM 호출)."""
    try:
        result = service.answer(session, req.question.strip())
    except AnswerError as e:
        raise HTTPException(503, str(e)) from e
    return asdict(result)
