import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from eval.scoring.llm_cache import CachedLLM
from eval.scoring.rerank_cache import CachedScorer
from lawlens.core.llm import LLMError
from lawlens.features.search.hybrid import SearchHit
from lawlens.features.search.rerank import CrossEncoderReranker, LLMReranker, parse_order
from lawlens.features.search.service import SearchService


class FakeLLM:
    model = "fake"

    def __init__(self, reply: str = "", fail: bool = False) -> None:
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


@dataclass
class Art:
    law_name: str
    label: str
    text: str


def arts(n: int) -> list[Art]:
    return [Art(f"법{i}", f"제{i}조", "가" * 1000) for i in range(1, n + 1)]


def test_parse_order_drops_bad_numbers_and_appends_missing() -> None:
    assert parse_order("3, 1, 2", 3) == ([2, 0, 1], True)
    # 범위 밖(9) · 중복(3) 은 버리고, 빠진 2 · 4 는 원래 순서로 뒤에
    assert parse_order("3,9,3,1", 4) == ([2, 0, 1, 3], False)
    assert parse_order("모르겠습니다", 2) == ([0, 1], False)


def test_reranker_reorders_top_only_and_truncates_text() -> None:
    llm = FakeLLM("2,1")
    rr = LLMReranker(llm, top=2, max_chars=10, reasoning_effort="none")
    items = arts(3)
    out = rr.rerank("질문", items)
    assert [a.law_name for a in out] == ["법2", "법1", "법3"]
    system, user, _, effort = llm.calls[0]
    assert "후보 2개" in system and effort == "none"
    assert "[1] 「법1」 제1조\n" + "가" * 10 + "\n" in user
    assert "법3" not in user
    assert rr.incomplete == 0


def test_reranker_keeps_order_on_failure_and_counts_incomplete() -> None:
    items = arts(3)
    rr = LLMReranker(FakeLLM(fail=True))
    assert rr.rerank("질문", items) == items
    assert rr.failures == 1

    rr = LLMReranker(FakeLLM("3"))
    assert [a.law_name for a in rr.rerank("질문", items)] == ["법3", "법1", "법2"]
    assert rr.incomplete == 1

    llm = FakeLLM("1")
    assert LLMReranker(llm).rerank("질문", arts(1)) == arts(1)  # 후보 하나면 부르지 않는다
    assert llm.calls == []


def _fields(i: int) -> dict[str, Any]:
    return {
        "article_id": f"a{i}",
        "version_key": f"v{i}",
        "law_id": "000001",
        "law_name": "민법",
        "law_type": "법률",
        "article_no": str(i),
        "text": f"「민법」 > 제{i}조(제목)\n본문{i}",
    }


class FakeSearcher:
    def __init__(self, n: int) -> None:
        self.n = n
        self.kw: dict[str, Any] = {}

    def search(self, query: str, **kw: Any) -> list[SearchHit]:
        self.kw = kw
        return [SearchHit(f"c{i}", 1.0 / i, _fields(i)) for i in range(1, self.n + 1)]


class NoMilvus:
    def query(self, *a: Any, **kw: Any) -> list[Any]:
        return []


def test_service_reranks_top_then_cuts_to_limit() -> None:
    searcher = FakeSearcher(25)
    svc = SearchService(
        NoMilvus(),  # type: ignore[arg-type]
        searcher,  # type: ignore[arg-type]
        reranker=LLMReranker(FakeLLM("20,19"), top=20),
    )
    resp = svc.search("질문", limit=3, as_of=date(2026, 1, 1))
    # limit 3 이어도 상위 20개를 받아 재정렬한 뒤 3개만 돌려준다
    assert [a.article_no for a in resp.results] == ["20", "19", "1"]
    assert searcher.kw["limit"] == 20 * 3


class FakeScorer:
    name = "fake|max_length=512"

    def __init__(self, scores: dict[str, float]) -> None:
        self.scores = scores
        self.calls: list[list[str]] = []

    def score(self, query: str, passages: list[str]) -> list[float]:
        self.calls.append(passages)
        return [self.scores[p.split(" ")[0]] for p in passages]


def test_cross_encoder_sorts_top_by_score_and_keeps_ties_in_order() -> None:
    items = arts(4)
    scorer = FakeScorer({"「법1」": 0.1, "「법2」": 0.9, "「법3」": 0.1, "「법4」": 5.0})
    out = CrossEncoderReranker(scorer, top=3).rerank("질문", items)
    assert [a.law_name for a in out] == ["법2", "법1", "법3", "법4"]  # 4번은 top 밖이라 그대로
    assert scorer.calls[0][0] == "「법1」 제1조\n" + "가" * 1000  # 본문 전체를 넘긴다


@dataclass
class ScoredArt(Art):
    score: float = 0.0


def test_cross_encoder_mix_blends_first_stage_score() -> None:
    # 리랭커는 2 > 1 > 3, 1차는 1 > 3 > 2. 리랭커 비중 0.6 이면 1차 차이가 커서 1 이 앞선다
    items = [ScoredArt("법1", "제1조", "", 1.0), ScoredArt("법2", "제2조", "", 0.0),
             ScoredArt("법3", "제3조", "", 0.9)]  # fmt: skip
    scorer = FakeScorer({"「법1」": 0.5, "「법2」": 0.6, "「법3」": 0.0})
    assert [a.law_name for a in CrossEncoderReranker(scorer, top=3).rerank("q", items)] == [
        "법2", "법1", "법3"]  # fmt: skip
    mixed = CrossEncoderReranker(scorer, top=3, mix=0.6).rerank("q", items)
    assert [a.law_name for a in mixed] == ["법1", "법2", "법3"]
    assert [a.law_name for a in CrossEncoderReranker(scorer, top=3, mix=1.0).rerank("q", items)] == [
        "법2", "법1", "법3"]  # fmt: skip


def test_cached_scorer_resumes_from_file_and_reports_saved_time(tmp_path: Path) -> None:
    path = tmp_path / "scores.sqlite"
    passages = ["「법1」 a", "「법2」 b"]
    inner = FakeScorer({"「법1」": 1.0, "「법2」": 2.0})
    first = CachedScorer(inner, path)
    assert first.score("q", passages) == [1.0, 2.0]
    assert first.new_pairs == 2
    first.close()

    inner2 = FakeScorer({"「법1」": 9.0, "「법2」": 9.0, "「법3」": 3.0})
    again = CachedScorer(inner2, path)
    assert again.score("q", [*passages, "「법3」 c"]) == [1.0, 2.0, 3.0]
    assert inner2.calls == [["「법3」 c"]]  # 저장된 쌍은 다시 계산하지 않는다
    assert (again.hit_pairs, again.new_pairs) == (2, 1)
    assert again.saved_ms >= 0
    again.close()


def test_cached_llm_offline_never_calls_and_has_checks_store(tmp_path: Path) -> None:
    path = tmp_path / "llm.jsonl"
    online = CachedLLM(FakeLLM("응답"), path)
    online.complete("sys", "질문", max_tokens=10, reasoning_effort="low")
    online.close()

    inner = FakeLLM("새 응답")
    off = CachedLLM(inner, path, offline=True)
    assert off.has("sys", "질문", 10, "low") and not off.has("sys", "다른 질문", 10, "low")
    assert off.complete("sys", "질문", max_tokens=10, reasoning_effort="low") == "응답"
    with pytest.raises(LLMError):
        off.complete("sys", "다른 질문", max_tokens=10, reasoning_effort="low")
    assert inner.calls == []


def test_cached_llm_stores_only_prompt_preview(tmp_path: Path) -> None:
    from eval.scoring.llm_cache import USER_PREVIEW

    path = tmp_path / "llm.jsonl"
    long_user = "질문: q\n" + "가" * (USER_PREVIEW * 3)
    c = CachedLLM(FakeLLM("3,1,2"), path)
    c.complete("sys", long_user, max_tokens=10)
    c.close()
    row = json.loads(path.read_text("utf-8"))
    assert row["user"].startswith("질문: q") and row["user"].endswith("…(생략)")
    assert len(row["user"]) < USER_PREVIEW + 10 and row["user_chars"] == len(long_user)
    again = CachedLLM(FakeLLM("다른 응답"), path, offline=True)  # 키로만 찾으므로 그대로 쓴다
    assert again.complete("sys", long_user, max_tokens=10) == "3,1,2"
