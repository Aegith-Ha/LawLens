"""검색 API. 요청을 검증하고 service · repository 를 부르기만 한다."""

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from lawlens.core.database import get_session
from lawlens.features.search import repository
from lawlens.features.search.deps import get_search_service
from lawlens.features.search.hybrid import LAW_KINDS, SearchMode
from lawlens.features.search.query import parse_query
from lawlens.features.search.schemas import RelatedCountsRequest, SearchRequest
from lawlens.features.search.service import SearchService

router = APIRouter(prefix="/api", tags=["search"])


@router.get("/meta")
def meta() -> dict[str, object]:
    """화면 초기값: 법령 종류 목록, 검색 방식."""
    return {"kinds": list(LAW_KINDS), "modes": list(SearchMode)}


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
    resp = service.search(req.query.strip(), limit=req.limit, kinds=req.kinds, mode=req.mode)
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


@router.post("/related/counts")
def related_counts(
    req: RelatedCountsRequest,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, dict[str, int]]:
    """조문 키마다 연결 조문 수 (검색 결과 카드의 "연결 조문" 버튼)."""
    return repository.related_counts(session, req.keys)


@router.get("/related/{law_id}/{article_no}")
def related(
    law_id: str,
    article_no: str,
    session: Annotated[Session, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 30,
) -> dict[str, Any]:
    """조문 하나의 연결 조문: 인용하는 조문 · 정의 조항 · 인용받는 조문 (인용 지도)."""
    return repository.get_related(session, law_id, article_no, limit=limit)
