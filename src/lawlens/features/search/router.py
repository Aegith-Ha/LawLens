"""검색 API. 요청을 검증하고 service · repository 를 부르기만 한다."""

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lawlens.common.timeutil import today_kst
from lawlens.core.database import get_session
from lawlens.features.search import repository
from lawlens.features.search.deps import get_search_service
from lawlens.features.search.hybrid import LAW_KINDS, SearchMode
from lawlens.features.search.query import parse_query
from lawlens.features.search.schemas import SearchRequest
from lawlens.features.search.service import SearchService

router = APIRouter(prefix="/api", tags=["search"])


@router.get("/meta")
def meta() -> dict[str, object]:
    """화면 초기값: 법령 종류 목록, 오늘 날짜."""
    return {"kinds": list(LAW_KINDS), "today": today_kst(), "modes": list(SearchMode)}


@router.post("/parse")
def parse(req: SearchRequest) -> dict[str, object]:
    """쿼리 분석 결과 확인용 (디버그)."""
    pq = parse_query(req.query)
    return {
        "structured": pq.is_structured,
        "case_numbers": pq.case_numbers,
        "article_refs": [r.__dict__ for r in pq.article_refs],
    }


@router.post("/search")
def search(
    req: SearchRequest,
    service: Annotated[SearchService, Depends(get_search_service)],
) -> dict[str, Any]:
    if req.kinds and (unknown := set(req.kinds) - LAW_KINDS.keys()):
        raise HTTPException(422, f"알 수 없는 법령 종류: {sorted(unknown)}")
    resp = service.search(
        req.query.strip(), limit=req.limit, as_of=req.as_of, kinds=req.kinds, mode=req.mode
    )
    return asdict(resp)


@router.get("/articles/{article_id}")
def article(
    article_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    """조문 전체 본문과 버전 정보 (PostgreSQL)."""
    found = repository.get_article(session, article_id)
    if found is None:
        raise HTTPException(404, "조문을 찾을 수 없습니다")
    return found
