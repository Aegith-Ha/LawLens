"""검색 API 요청 스키마."""

from datetime import date

from pydantic import BaseModel, Field

from lawlens.features.search.hybrid import SearchMode


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(10, ge=1, le=50)
    as_of: date | None = None  # 기준일. 없으면 오늘(현행)
    kinds: list[str] | None = None  # LAW_KINDS 의 키
    mode: SearchMode = SearchMode.HYBRID
