"""설정(.env) → 검색 서비스의 재정렬 모델 · 후보 수."""

import pytest

from lawlens.core.config import Settings
from lawlens.features.search import deps
from lawlens.features.search.rerank import LLMReranker


def test_rerank_model_and_top_come_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Settings(
        _env_file=None,  # type: ignore[call-arg]
        search_rewrite=False,  # pymilvus 가 .env 를 환경 변수로 올리므로 직접 정한다
        search_rerank=True,
        search_rerank_model="claude-code:sonnet",
        search_rerank_top=40,
    )
    monkeypatch.setattr(deps, "get_settings", lambda: s)
    monkeypatch.setattr("lawlens.core.milvus.get_milvus_client", lambda _: object())
    service = deps.get_search_service.__wrapped__()
    assert isinstance(service.reranker, LLMReranker)
    assert service.reranker.llm.model == "claude-code:sonnet" and service.reranker.top == 40
    assert service.rewriter is None
