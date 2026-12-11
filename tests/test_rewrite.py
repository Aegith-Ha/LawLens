import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from eval.scoring.llm_cache import CachedLLM
from lawlens.core.encoder import Encoded
from lawlens.features.search.hybrid import HybridSearcher, SearchHit, SearchMode
from lawlens.features.search.rewrite import QueryRewriter, parse_lines
from lawlens.features.search.service import SearchService


class FakeLLM:
    model = "fake"

    def __init__(self, reply: str = "임대인의 임대차보증금 반환 의무", fail: bool = False) -> None:
        self.reply = reply
        self.fail = fail
        self.calls: list[tuple[str, str, int, str | None]] = []

    def complete(
        self, system: str, user: str, max_tokens: int = 2048, reasoning_effort: str | None = None
    ) -> str:
        self.calls.append((system, user, max_tokens, reasoning_effort))
        if self.fail:
            raise RuntimeError("network down")
        return self.reply


def test_parse_lines_strips_bullets_quotes_dupes_and_original() -> None:
    text = '1. "임대인 보증금 반환"\n\n- 임대인 보증금 반환\n• 원래 질문\n2) 임차권등기명령'
    assert parse_lines(text, 3, "원래 질문") == ["임대인 보증금 반환", "임차권등기명령"]
    assert parse_lines(text, 1, "원래 질문") == ["임대인 보증금 반환"]


def test_rewriter_passes_effort_and_falls_back_on_error() -> None:
    llm = FakeLLM()
    rw = QueryRewriter(llm, n=1, reasoning_effort="low")
    assert rw.rewrite("집주인이 보증금을 안 줘요") == ["임대인의 임대차보증금 반환 의무"]
    _, user, _, effort = llm.calls[0]
    assert user == "집주인이 보증금을 안 줘요" and effort == "low"

    broken = QueryRewriter(FakeLLM(fail=True))
    assert broken.rewrite("질문") == [] and broken.failures == 1


class FakeEncoder:
    dim = 2

    def __init__(self) -> None:
        self.seen: list[list[str]] = []

    def encode_queries(self, texts: list[str]) -> Encoded:
        self.seen.append(texts)
        return Encoded(dense=[[1.0, 0.0]], sparse=[{1: 1.0}])

    def encode_documents(self, texts: list[str]) -> Encoded:
        raise NotImplementedError


class FakeMilvus:
    """질의 순서대로 dense · sparse 결과를 돌려준다: 원문은 a 가 1위, 바꿔 쓴 질의는 b 가 1위."""

    def __init__(self) -> None:
        self.n = 0

    def search(self, **kw: Any) -> list[list[dict[str, Any]]]:
        order = ["a", "b"] if self.n < 2 else ["b", "c"]
        self.n += 1
        return [[{"chunk_id": c, "distance": 1.0, "entity": {"k": c}} for c in order]]


def test_hybrid_fuses_original_and_extra_queries() -> None:
    enc = FakeEncoder()
    s = HybridSearcher(FakeMilvus(), enc, dense_weight=0.5, extra_weight=0.5)
    hits = s.search("원문", limit=3, extra_queries=["바꿔 쓴 질의"], as_of=date(2026, 1, 1))
    assert enc.seen == [["원문"], ["바꿔 쓴 질의"]]  # 질의 하나씩 인코딩 (캐시 단위)
    # b 는 원문 2위 + 바꿔 쓴 질의 1위로 가장 높고, c 는 바꿔 쓴 질의에만 나온다
    assert [h.chunk_id for h in hits] == ["b", "a", "c"]


def test_single_mode_without_extras_keeps_raw_scores() -> None:
    s = HybridSearcher(FakeMilvus(), FakeEncoder())
    hits = s.search("원문", limit=2, mode=SearchMode.DENSE)
    assert [h.score for h in hits] == [1.0, 1.0]


class RecordingSearcher:
    def __init__(self) -> None:
        self.kw: dict[str, Any] = {}

    def search(self, query: str, **kw: Any) -> list[SearchHit]:
        self.kw = kw
        return []


def test_service_sends_rewrites_and_reports_them() -> None:
    searcher = RecordingSearcher()
    svc = SearchService(
        FakeMilvus(),
        searcher,  # type: ignore[arg-type]
        rewriter=QueryRewriter(FakeLLM("임차인 보호")),
    )
    resp = svc.search("세입자가 쫓겨나요", as_of=date(2026, 1, 1))
    assert resp.rewrites == ["임차인 보호"]
    assert searcher.kw["extra_queries"] == ["임차인 보호"]

    plain = SearchService(FakeMilvus(), RecordingSearcher())  # type: ignore[arg-type]
    assert plain.search("질문", as_of=date(2026, 1, 1)).rewrites == []


def test_cached_llm_reuses_responses_across_runs(tmp_path: Path) -> None:
    path = tmp_path / "llm_responses.jsonl"
    inner = FakeLLM("답")
    c = CachedLLM(inner, path)
    assert c.complete("s", "u", 100, "low") == "답"
    assert c.complete("s", "u", 100, "low") == "답"
    assert len(inner.calls) == 1 and (c.hits, c.misses) == (1, 1)
    c.complete("s", "u", 100, "medium")  # 설정이 다르면 다른 키
    assert len(inner.calls) == 2
    c.close()
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    assert [(r["user"], r["reasoning_effort"], r["response"]) for r in rows] == [
        ("u", "low", "답"),
        ("u", "medium", "답"),
    ]

    again = CachedLLM(inner, path)  # 다음 실행: 파일에서 읽어 LLM 을 부르지 않는다
    assert again.complete("s", "u", 100, "low") == "답" and len(inner.calls) == 2
    again.close()


def test_cached_llm_refresh_appends_and_newest_wins(tmp_path: Path) -> None:
    path = tmp_path / "llm_responses.jsonl"
    old = CachedLLM(FakeLLM("예전 답"), path)
    old.complete("s", "u")
    old.close()

    fresh = CachedLLM(FakeLLM("새 답"), path, refresh=True)
    assert fresh.complete("s", "u") == "새 답"
    fresh.close()
    assert len(path.read_text("utf-8").splitlines()) == 2  # 지우지 않고 덧붙인다

    inner = FakeLLM("부르면 안 됨")
    later = CachedLLM(inner, path)
    assert later.complete("s", "u") == "새 답" and inner.calls == []
    later.close()


def test_cached_llm_does_not_store_failures(tmp_path: Path) -> None:
    path = tmp_path / "llm_responses.jsonl"
    inner = FakeLLM(fail=True)
    c = CachedLLM(inner, path)
    for _ in range(2):
        with pytest.raises(RuntimeError):
            c.complete("s", "u")
    assert len(inner.calls) == 2 and c.misses == 0 and not path.exists()
    c.close()
