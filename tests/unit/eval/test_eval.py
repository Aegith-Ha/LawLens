"""평가 도구 테스트 (DB · Milvus · Claude 없이)."""

import json
from pathlib import Path
from typing import Any

import pytest

from eval.dataset import EvalItem, Gold, load_jsonl, resolve_law_ids, save_jsonl
from eval.golden.build_expc import build as build_expc
from eval.golden.build_expc import extract_refs, mask
from eval.golden.build_synth import Sample, _leaks
from eval.golden.catalog import LawCatalog, data_snapshot
from eval.scoring.metrics import hit_at_k, ndcg_at_k, percentile, recall_at_k, reciprocal_rank
from eval.scoring.runner import run, summarize, to_markdown
from lawlens.features.search.hybrid import SearchMode
from lawlens.features.search.service import ArticleResult, SearchResponse


def test_metrics() -> None:
    retrieved = ["a", "b", "c"]
    assert recall_at_k(retrieved, {"b", "z"}, k=2) == 0.5
    assert reciprocal_rank(retrieved, {"c"}) == 1 / 3
    assert reciprocal_rank(retrieved, {"c"}, k=2) == 0.0
    assert reciprocal_rank(retrieved, {"z"}) == 0.0
    assert hit_at_k(retrieved, {"a"}, 1) == 1.0
    assert ndcg_at_k(["x", "y"], {"x": 2, "y": 1}, 10) == pytest.approx(1.0)
    assert ndcg_at_k(["y", "x"], {"x": 2, "y": 1}, 10) < 1.0
    assert ndcg_at_k(["x", "x"], {"x": 2}, 10) == pytest.approx(1.0)  # 중복은 한 번만
    assert percentile([1, 2, 3, 4], 50) == 2 and percentile([1, 2, 3, 4], 95) == 4


def test_extract_refs_handles_expc_styles() -> None:
    t = (
        "「주택임대차보호법(이하 “법”이라 한다) 제3조의2」 및 제4조, 「동법 시행령 제10조제1항」, "
        "「민법」 제750조, 같은 법 제751조"
    )
    assert extract_refs(t) == [
        ("주택임대차보호법", "3의2"),
        ("주택임대차보호법", "4"),
        ("주택임대차보호법 시행령", "10"),
        ("민법", "750"),
        ("민법", "751"),
    ]
    assert extract_refs("같은 법 제3조") == []  # 앞에 나온 법령이 없으면 버린다


def test_mask_hides_law_names_and_articles() -> None:
    q = mask("「주택임대차보호법」 제3조의2 및 민법 제750조에 따라 임차인은 보증금을")
    assert "주택임대차보호법" not in q and "민법" not in q and "제750조" not in q
    assert q.endswith("임차인은 보증금을")


def _catalog() -> LawCatalog:
    cat = LawCatalog()
    cat.name_to_id = {"주택임대차보호법": "L1", "민법": "L2"}
    cat.current = {"L1:3의2", "L2:750"}
    return cat


def test_build_expc(tmp_path: Path) -> None:
    raw = {
        "ExpcService": {
            "법령해석례일련번호": "9",
            "해석일자": "20250101",
            "안건명": "주택임대차보호법 제3조의2 관련",
            "질의요지": "「주택임대차보호법」 제3조의2에 따라 임차인이 보증금을 돌려받을 수 있는지? 「민법」 제750조도",
            "회답": "「주택임대차보호법 제3조의2」에 따라 가능합니다.",
        }
    }
    (tmp_path / "9.json").write_text(json.dumps(raw, ensure_ascii=False), "utf-8")
    old = {"ExpcService": {**raw["ExpcService"], "해석일자": "20000101"}}
    (tmp_path / "1.json").write_text(json.dumps(old, ensure_ascii=False), "utf-8")

    items, stats = build_expc(tmp_path, _catalog(), min_date="20150101")

    assert stats["old"] == 1 and stats["items"] == 1
    assert [it.type for it in items] == ["expc_masked", "expc_raw"]
    gains = items[0].gains()
    assert gains == {"L1:3의2": 2, "L2:750": 1}  # 회답에 나온 조문 = 핵심, 질의요지에만 = 관련
    assert "주택임대차보호법" not in items[0].query and "주택임대차보호법" in items[1].query


def test_synth_leak_filter() -> None:
    s = Sample(
        "L1",
        "주택임대차보호법",
        "법률",
        "3의2",
        "제3조의2(보증금의 회수)",
        "임차인이 임차주택에 대하여 보증금반환청구소송의 확정판결에 따라 경매를 신청하는 경우",
    )
    assert _leaks("주택임대차보호법상 보증금은?", s)
    assert _leaks("제3조의2 내용이 궁금해요", s)
    assert _leaks("보증금반환청구소송의 확정판결에 따라 경매를 신청하는 경우 어떻게 되나요", s)
    assert not _leaks(
        "집주인이 전세금을 안 돌려줘서 소송에서 이겼는데 집을 경매에 넘길 수 있나요?", s
    )


def test_dataset_roundtrip_and_resolve(tmp_path: Path) -> None:
    it = EvalItem("q1", "질문", [Gold("750", law_name="민 법", grade=2)])
    p = tmp_path / "d.jsonl"
    assert save_jsonl([it], p) == 1
    [back] = load_jsonl(p)
    assert back.gold[0].law_id is None
    assert resolve_law_ids([back], _catalog().law_id) == []  # 공백 무시하고 "민법" 으로 찾음
    assert back.gains() == {"L2:750": 2}


class FakeService:
    def search(
        self,
        query: str,
        limit: int = 10,
        kinds: Any = None,
        mode: SearchMode = SearchMode.HYBRID,
    ) -> SearchResponse:
        def art(law_id: str, no: str) -> ArticleResult:
            return ArticleResult(
                f"{law_id}:{no}", "v", law_id, "법", "법률", no, "", [], "", None, None
            )

        order = (
            [art("L2", "750"), art("L1", "3의2")]
            if mode is SearchMode.DENSE
            else [art("L1", "3의2")]
        )
        return SearchResponse(query, mode, results=order, took_ms=12)


def test_runner_summarizes_by_type_and_mode() -> None:
    items = [
        EvalItem("a", "q", [Gold("3의2", law_id="L1", grade=2)], type="situation"),
        EvalItem("b", "q", [Gold("750", law_id="L2")], type="term"),
        EvalItem("c", "q", [Gold("1", law_name="없는법")]),  # 정답을 못 바꾼 문항은 건너뜀
    ]
    results = run({"ds": items}, FakeService(), [SearchMode.HYBRID, SearchMode.DENSE])
    assert len(results) == 4
    summ = {(s.type, s.mode): s for s in summarize(results)}
    assert summ[("전체", "hybrid")].metrics["recall@5"] == 0.5
    assert summ[("situation", "dense")].metrics["mrr@10"] == 0.5
    assert summ[("term", "dense")].metrics["hit@1"] == 1.0
    assert "| ds | 전체 | hybrid | 2 |" in to_markdown(summarize(results))


def test_embedding_cache_reuses_across_runs(tmp_path: Path) -> None:
    from eval.scoring.embed_cache import EmbeddingCache
    from lawlens.core.encoder import Encoded

    calls: list[list[str]] = []

    class Inner:
        dim = 2

        def encode_documents(self, texts: list[str]) -> Encoded:
            raise AssertionError

        def encode_queries(self, texts: list[str]) -> Encoded:
            calls.append(texts)
            return Encoded(dense=[[0.25, -1.5]], sparse=[{7: 0.5}])

    db = tmp_path / "c.sqlite"
    enc = EmbeddingCache(Inner(), "m1", db)
    first = enc.encode_queries(["q1"])
    assert not enc.hit
    enc.encode_queries(["q1"])  # 같은 실행 안에서 다른 방식
    assert enc.hit and len(calls) == 1
    enc.close()

    again = EmbeddingCache(Inner(), "m1", db)  # 다음 평가
    got = again.encode_queries(["q1"])
    assert again.hit and len(calls) == 1
    assert got.dense == first.dense and got.sparse == first.sparse
    again.close()

    other = EmbeddingCache(Inner(), "m2", db)  # 모델이 바뀌면 새로 임베딩
    other.encode_queries(["q1"])
    assert not other.hit and len(calls) == 2
    other.close()

    fresh = EmbeddingCache(Inner(), "m1", db, refresh=True)  # --refresh-cache
    fresh.encode_queries(["q1"])
    assert not fresh.hit and len(calls) == 3
    fresh.encode_queries(["q1"])  # 같은 실행 안에서는 다시 씀
    assert fresh.hit and len(calls) == 3
    fresh.close()

    mem = EmbeddingCache(Inner(), "m1", None)  # --no-cache
    mem.encode_queries(["q1"])
    assert not mem.hit and len(calls) == 4


def test_synth_build_keep_and_types() -> None:
    from eval.golden.build_synth import build

    samples = [Sample(f"L{i}", f"가{i}법", "법률", "1", "제1조", "본문") for i in range(5)]

    def gen(s: Sample) -> dict[str, object] | None:
        if s.law_id == "L0":
            return {"usable": False, "situation": "", "term": ""}
        return {"usable": True, "situation": f"{s.law_id} 상황 질문", "term": f"{s.law_id} 용어"}

    items, stats = build(samples, gen, workers=2, keep=3)
    assert stats["unusable"] == 1 and stats["kept_articles"] == 3 and stats["items"] == 6
    assert {it.type for it in items} == {"synth_situation", "synth_term"}
    assert all(it.gold[0].grade == 2 and it.source == "synth" for it in items)
    assert "L0" not in {it.gold[0].law_id for it in items}


def test_load_ignores_legacy_as_of(tmp_path: Path) -> None:
    """예전 평가셋의 as_of(기준일) 키는 무시한다. 검색은 항상 현행."""
    p = tmp_path / "d.jsonl"
    line = '{"id": "a", "query": "질문", "as_of": "2020-01-01", "gold": [{"article_no": "1"}]}'
    p.write_text(line + "\n", encoding="utf-8")
    [it] = load_jsonl(p)
    assert it.id == "a" and not hasattr(it, "as_of")


def test_data_snapshot_records_sync_and_index_dates() -> None:
    from datetime import date, datetime

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from lawlens.common.timeutil import MAX_DATE
    from lawlens.core.database import init_db
    from lawlens.core.db_schema import IndexStateRow, LawRow, LawVersionRow, SyncStateRow

    engine = create_engine("sqlite://")
    init_db(engine)
    with Session(engine) as s:
        assert data_snapshot(s) == {
            "law_daily": None,
            "search_indexed_at": None,
            "current_versions": 0,
        }
        s.add(LawRow(law_id="1", name="테스트법", law_type="법률"))
        for key, vf, vt in [
            ("a", date(2020, 1, 1), MAX_DATE),
            ("b", date(2010, 1, 1), date(2020, 1, 1)),
        ]:
            s.add(
                LawVersionRow(
                    version_key=key,
                    mst=key,
                    law_id="1",
                    effective_date=vf,
                    valid_from=vf,
                    valid_to=vt,
                    content_hash="h",
                    fetched_at=datetime(2026, 12, 1),
                )
            )
        s.add(
            SyncStateRow(
                job="law_daily",
                last_success_date=date(2026, 12, 14),
                updated_at=datetime(2026, 12, 14),
            )
        )
        s.add(
            IndexStateRow(
                index_name="search",
                version_key="a",
                content_hash="h",
                valid_from=None,
                valid_to=None,
                indexed_at=datetime(2026, 12, 14, 19, 54, 4),
            )
        )
        s.commit()
        assert data_snapshot(s) == {
            "law_daily": "2026-12-14",
            "search_indexed_at": "2026-12-14T19:54:04",
            "current_versions": 1,
        }


class DeepService:
    """limit 을 기록하고, 정답을 25위에 둔다."""

    def __init__(self) -> None:
        self.limits: list[int] = []

    def search(
        self,
        query: str,
        limit: int = 10,
        kinds: Any = None,
        mode: SearchMode = SearchMode.HYBRID,
    ) -> SearchResponse:
        self.limits.append(limit)
        arts = [
            ArticleResult(f"L:{i}", "v", "L", "법", "법률", str(i), "", [], "", None, None)
            for i in range(1, limit + 1)
        ]
        return SearchResponse(query, mode, results=arts, took_ms=1)


def test_runner_depth_adds_recall_at_depth() -> None:
    items = [EvalItem("a", "q", [Gold("25", law_id="L")])]
    svc = DeepService()
    shallow = run({"ds": items}, svc, [SearchMode.HYBRID])
    deep = run({"ds": items}, svc, [SearchMode.HYBRID], depth=40)
    assert svc.limits == [20, 40]
    assert "recall@40" not in shallow[0].metrics
    assert (deep[0].metrics["recall@20"], deep[0].metrics["recall@40"]) == (0.0, 1.0)
    md = to_markdown(summarize(deep)).splitlines()[0]
    assert md.index("recall@20") < md.index("recall@40") < md.index("hit@10")


def test_embedding_cache_for_kure_index_caches_sparse_separately(tmp_path: Path) -> None:
    """색인 search_kure (KURE dense + bge-m3 sparse): sparse 는 bge-m3 캐시를 따로 거치고, 끝나면 되돌린다."""
    from types import SimpleNamespace

    from lawlens.core.encoder import DenseSparseEncoder, Encoded
    from lawlens.features.search.hybrid import HybridSearcher
    from scripts.eval import _embedding_cache

    class Dense:
        dim = 2

        def encode_documents(self, texts: list[str]) -> list[list[float]]:
            raise AssertionError

        def encode_queries(self, texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

    class Bge:
        dim, max_length = 2, 1024

        def encode_documents(self, texts: list[str]) -> Encoded:
            raise AssertionError

        def encode_queries(self, texts: list[str]) -> Encoded:
            return Encoded(dense=[[0.0, 1.0] for _ in texts], sparse=[{3: 0.5} for _ in texts])

    bge = Bge()
    original = DenseSparseEncoder(Dense(), bge)
    searcher = HybridSearcher(None, original, collection="law_chunks_kure3")  # type: ignore[arg-type]
    service = SimpleNamespace(searcher=searcher)
    with _embedding_cache(service, tmp_path / "c.sqlite", False) as (cache, sparse_cache):
        assert searcher.encoder is cache and sparse_cache is not None
        assert cache.namespace.startswith("nlpai-lab/KURE-v3|")
        assert (
            sparse_cache.namespace == "BAAI/bge-m3|max_length=1024"
        )  # 색인 search 평가와 같은 캐시
        got = cache.encode_queries(["q"])
        assert got.dense == [[1.0, 0.0]] and got.sparse == [{3: 0.5}]
    assert searcher.encoder is original and original.sparse is bge
