"""검색 기능의 의존성. 무거운 객체(Milvus 클라이언트, 임베딩 모델)는 프로세스당 한 번만 만든다."""

from functools import lru_cache
from types import ModuleType

from lawlens.core.config import get_settings
from lawlens.core.indexes import search, search_kure
from lawlens.features.search.hybrid import HybridSearcher
from lawlens.features.search.service import SearchService

# 설정 SEARCH_INDEX → 색인 정의 (SPEC · make_encoder)
INDEXES: dict[str, ModuleType] = {m.SPEC.name: m for m in (search, search_kure)}


def build_search_service(index: str | None = None) -> SearchService:
    """index 를 주지 않으면 설정(SEARCH_INDEX)의 색인을 읽는다. 모델은 처음 검색할 때 올린다."""
    from lawlens.core.milvus import get_milvus_client

    settings = get_settings()
    spec = INDEXES[index or settings.search_index]
    client = get_milvus_client(settings)

    def make_searcher() -> HybridSearcher:
        return HybridSearcher(client, spec.make_encoder(), collection=spec.SPEC.collection)

    rewriter = reranker = None
    if settings.search_rewrite:
        from lawlens.core.llm import get_llm
        from lawlens.features.search.rewrite import QueryRewriter

        rewriter = QueryRewriter(get_llm())
    if settings.search_rerank:
        from lawlens.core.llm import get_llm, make_llm
        from lawlens.features.search.rerank import LLMReranker

        model = settings.search_rerank_model
        reranker = LLMReranker(
            make_llm(model) if model else get_llm(), top=settings.search_rerank_top
        )
    return SearchService(
        client,
        searcher_factory=make_searcher,
        collection=spec.SPEC.collection,
        rewriter=rewriter,
        reranker=reranker,
    )


@lru_cache
def get_search_service() -> SearchService:
    return build_search_service()
