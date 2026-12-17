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


@pytest.mark.parametrize(
    ("index", "collection"), [("search_kure", "law_chunks_kure3"), ("search", "law_chunks")]
)
def test_search_index_comes_from_settings(
    monkeypatch: pytest.MonkeyPatch, index: str, collection: str
) -> None:
    s = Settings(_env_file=None, search_rewrite=False, search_rerank=False, search_index=index)  # type: ignore[call-arg]
    monkeypatch.setattr(deps, "get_settings", lambda: s)
    monkeypatch.setattr("lawlens.core.milvus.get_milvus_client", lambda _: object())
    made: list[str] = []
    for name, mod in deps.INDEXES.items():
        monkeypatch.setattr(mod, "make_encoder", lambda name=name: made.append(name) or object())

    service = deps.get_search_service.__wrapped__()
    assert service.collection == collection and made == []  # 모델은 처음 검색할 때 올린다
    searcher = service.searcher
    assert searcher.collection == collection and made == [index]  # type: ignore[attr-defined]


def test_search_index_defaults_to_bge_m3(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SEARCH_INDEX", raising=False)
    assert Settings(_env_file=None).search_index == "search"  # type: ignore[call-arg]
