"""검색 API 요청 스키마. 검색은 항상 오늘 시행 중인 법령(현행)으로 한다."""

from pydantic import BaseModel, Field

from lawlens.features.search.hybrid import SearchMode


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(10, ge=1, le=50)
    kinds: list[str] | None = None  # LAW_KINDS 의 키
    mode: SearchMode = SearchMode.HYBRID


class RelatedCountsRequest(BaseModel):
    keys: list[str] = Field(max_length=100)  # 조문 키 "{law_id}:{article_no}"
