"""답변 API. 요청을 검증하고 service 를 부르기만 한다."""

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lawlens.core.database import get_session
from lawlens.features.answer.deps import get_answer_service
from lawlens.features.answer.schemas import AnswerRequest, ChatRequest
from lawlens.features.answer.service import AnswerError, AnswerService, Turn
from lawlens.features.search.hybrid import LAW_KINDS

router = APIRouter(prefix="/api", tags=["answer"])


@router.post("/answer")
def answer(
    req: AnswerRequest,
    service: Annotated[AnswerService, Depends(get_answer_service)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    """질문 → 검색 → 근거 조문을 인용한 답변 (LLM 1회 + 검색 설정의 LLM 호출).

    keys(이미 검색한 결과의 조문 키)를 주면 검색하지 않고 답변 LLM 만 부른다 (검색 화면).
    keys 가 없으면 검색하고 검색 결과 목록(search)도 함께 돌려준다.
    """
    if req.kinds and (unknown := set(req.kinds) - LAW_KINDS.keys()):
        raise HTTPException(422, f"알 수 없는 법령 종류: {sorted(unknown)}")
    try:
        result = service.answer(
            session,
            req.question.strip(),
            limit=req.limit,
            kinds=req.kinds,
            mode=req.mode,
            keys=req.keys,
        )
    except AnswerError as e:
        raise HTTPException(503, str(e)) from e
    return asdict(result)


@router.post("/chat")
def chat(
    req: ChatRequest,
    service: Annotated[AnswerService, Depends(get_answer_service)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    """대화형 답변. 이전 대화가 있으면 질문을 바꿔 써서 검색한다 (LLM 2회 + 검색 설정의 LLM 호출).

    대화 기록은 화면이 갖고 있다가 매번 messages 로 보낸다. 마지막 메시지가 이번 질문이다.
    """
    *history, last = req.messages
    turns = [Turn(m.role, m.content, m.keys) for m in history]
    try:
        result = service.chat(session, last.content.strip(), turns)
    except AnswerError as e:
        raise HTTPException(503, str(e)) from e
    out = asdict(result)
    for s in out["sources"]:
        s.pop("text")  # 화면은 조문 전체를 /api/articles 로 다시 연다 (대화 기록을 가볍게)
    for s in out["citations"]:
        s.pop("text")
    return out
