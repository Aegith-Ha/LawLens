from dataclasses import dataclass
from datetime import date
from typing import Any

from lawlens.retrieval.hybrid import SearchHit
from lawlens.retrieval.rerank import LLMReranker, parse_order
from lawlens.retrieval.service import SearchService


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
