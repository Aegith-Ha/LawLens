"""검색 기능의 의존성. 무거운 객체(Milvus 클라이언트, bge-m3)는 프로세스당 한 번만 만든다."""

from functools import lru_cache

from lawlens.core.config import get_settings
from lawlens.core.indexes.search import SPEC as SEARCH_INDEX
from lawlens.features.search.hybrid import HybridSearcher
from lawlens.features.search.service import SearchService


@lru_cache
def get_search_service() -> SearchService:
    from lawlens.core.milvus import get_milvus_client

    settings = get_settings()
    client = get_milvus_client(settings)

    def make_searcher() -> HybridSearcher:
        from lawlens.core.encoder import BGEM3Encoder

        return HybridSearcher(
            client, BGEM3Encoder(SEARCH_INDEX.embedding_model, max_length=SEARCH_INDEX.max_length)
        )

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
        client, searcher_factory=make_searcher, rewriter=rewriter, reranker=reranker
    )
