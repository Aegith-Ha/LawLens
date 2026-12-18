"""에이전트 기능의 의존성. 검색 모델(bge-m3)은 검색 기능의 것을 같이 쓴다."""

from functools import lru_cache

from lawlens.core.config import get_settings
from lawlens.features.agent.loop import AgentService
from lawlens.features.search.deps import get_search_service
from lawlens.features.search.service import SearchService


@lru_cache
def get_agent_search() -> SearchService:
    """에이전트 도구용 검색: 검색 서비스의 인코더 · 재정렬은 같이 쓰고, 질의 바꿔 쓰기는 뺀다.

    에이전트가 검색어를 직접 고르므로 바꿔 쓰기(LLM 1회)는 필요 없다.
    """
    base = get_search_service()
    return SearchService(
        base.client,
        searcher_factory=lambda: base.searcher,
        collection=base.collection,
        reranker=base.reranker,
    )


@lru_cache
def get_agent_service() -> AgentService:
    s = get_settings()
    return AgentService(
        model=s.agent_model,
        effort=s.agent_effort,
        max_calls=s.agent_max_tools,
        timeout=s.agent_timeout,
        mcp_url=s.agent_mcp_url,
    )
