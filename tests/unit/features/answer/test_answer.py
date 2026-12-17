"""답변: 근거 모으기(SQLite) · 인용 검증 · 서비스 흐름 · /api/answer."""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from lawlens.core.database import get_session
from lawlens.features.answer.deps import get_answer_service
from lawlens.features.answer.service import (
    NOT_FOUND,
    AnswerError,
    AnswerService,
    check_citations,
)
from lawlens.features.answer.sources import (
    CITED,
    DEFINITION,
    SEARCH,
    Source,
    SourceLimits,
    collect_sources,
    format_sources,
)
from lawlens.features.search.hybrid import SearchMode
from lawlens.features.search.service import ArticleResult, SearchResponse
from lawlens.main import app
from tests.unit.features.search.test_related import TODAY, session  # noqa: F401 (fixture)


def _article(law_id: str, no: str, law_name: str = "임대법") -> ArticleResult:
    return ArticleResult(
        article_id=f"{law_id}1_20200101:{no}",
        version_key=f"{law_id}1_20200101",
        law_id=law_id,
        law_name=law_name,
        law_type="법률",
        article_no=no,
        label=f"제{no}조",
        path=[],
        text="검색 청크",
        valid_from=None,
        valid_to=None,
    )


def test_collect_sources_adds_definitions_and_cited_articles(session: Session) -> None:  # noqa: F811
    # 시행령 제1조 → 상위 법률(임대법)의 정의 조항, 본문이 인용하는 임대법 제3조
    hits = [_article("D", "1", "임대법 시행령"), _article("L", "4"), _article("L", "9")]
    got = collect_sources(session, hits, today=TODAY)

    assert [(s.n, s.kind, s.key) for s in got] == [
        (1, SEARCH, "D:1"),
        (2, SEARCH, "L:4"),
        # L:9 는 현행 조문이 아니라 빠진다
        (3, DEFINITION, "L:2"),
        (4, CITED, "L:3"),
    ]
    assert got[0].text.startswith("제1조(목적) 이 영은") and got[0].label == "제1조(목적)"
    assert got[2].law_name == "임대법" and got[2].valid_to is None


def test_collect_sources_truncates_and_marks(session: Session) -> None:  # noqa: F811
    limits = SourceLimits(search_chars=5, definitions=0, cited=0)
    got = collect_sources(session, [_article("L", "4")], limits, today=TODAY)
    assert [(s.text, s.truncated) for s in got] == [("제4조(보", True)]
    prompt = format_sources("질문?", got)
    assert "[1] 「임대법」 제4조(보증금) (검색 결과)\n제4조(보 …(이하 생략)" in prompt


def test_format_sources_marks_scheduled_amendment() -> None:
    src = Source(
        1, SEARCH, "L:1", "a", "L", "임대법", "법률", "1", "제1조", date(2027, 1, 1), "본문"
    )
    assert "- 2027-01-01부터 개정 시행 예정" in format_sources("q", [src])


def test_check_citations() -> None:
    text, used, invalid = check_citations("요건은 A다 [2]. 효과는 B다 [1, 3][9]. 다시 [2]", 3)
    assert text == "요건은 A다 [2]. 효과는 B다 [1][3]. 다시 [2]"
    assert used == [2, 1, 3] and invalid == [9]
    assert check_citations("제공된 조문에서 근거를 찾지 못했습니다.", 3)[1] == []


# ── 서비스 흐름 (가짜 검색 · LLM · 근거) ─────────────────────────────


@dataclass
class FakeSearch:
    results: list[ArticleResult]
    calls: list[tuple[str, int]] = field(default_factory=list)

    def search(self, query: str, limit: int = 10, **_: Any) -> SearchResponse:
        self.calls.append((query, limit))
        return SearchResponse(
            query=query, mode=SearchMode.HYBRID, results=self.results, rewrites=["바꾼 질의"]
        )


@dataclass
class FakeLLM:
    reply: str | Exception
    model: str = "fake"
    prompts: list[tuple[str, str]] = field(default_factory=list)

    def complete(self, system: str, user: str, max_tokens: int = 2048, **_: Any) -> str:
        self.prompts.append((system, user))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _src(n: int, key: str) -> Source:
    return Source(n, SEARCH, key, f"id{n}", "L", "임대법", "법률", str(n), f"제{n}조", None, "본문")


def _service(llm: FakeLLM, results: list[ArticleResult] | None = None) -> AnswerService:
    hits = [_article("L", "1"), _article("L", "2")] if results is None else results

    def sources(_: Session, arts: list[ArticleResult]) -> list[Source]:
        return [_src(i, f"{a.law_id}:{a.article_no}") for i, a in enumerate(arts, 1)]

    return AnswerService(FakeSearch(hits), llm, n_search=6, sources=sources)  # type: ignore[arg-type]


def test_answer_cites_sources_and_drops_unknown_numbers() -> None:
    llm = FakeLLM("결론은 이렇다 [2]. 근거는 [1, 5].")
    out = _service(llm).answer(None, "보증금?")  # type: ignore[arg-type]

    assert out.answer == "결론은 이렇다 [2]. 근거는 [1]."
    assert out.found and out.invalid_citations == [5]
    assert [c.key for c in out.citations] == ["L:2", "L:1"]
    assert len(out.sources) == 2 and out.rewrites == ["바꾼 질의"] and out.model == "fake"
    system, user = llm.prompts[0]
    assert system.startswith("너는 한국 법령") and user.startswith("질문: 보증금?")
    assert "[2] 「임대법」 제2조 (검색 결과)" in user


def test_answer_without_citations_is_not_found() -> None:
    out = _service(FakeLLM("제공된 조문에서 근거를 찾지 못했습니다.")).answer(None, "q")  # type: ignore[arg-type]
    assert not out.found and out.citations == []


def test_answer_without_search_results_skips_llm() -> None:
    llm = FakeLLM("안 불림")
    out = _service(llm, results=[]).answer(None, "q")  # type: ignore[arg-type]
    assert out.answer == NOT_FOUND and not out.found and llm.prompts == []


def test_answer_llm_failure_raises() -> None:
    with pytest.raises(AnswerError):
        _service(FakeLLM(RuntimeError("timeout"))).answer(None, "q")  # type: ignore[arg-type]


# ── API ──────────────────────────────────────────────────────────


def test_answer_api() -> None:
    ok = _service(FakeLLM("답 [1]."))
    fail = _service(FakeLLM(RuntimeError("x")))
    app.dependency_overrides[get_session] = lambda: None
    try:
        client = TestClient(app)
        app.dependency_overrides[get_answer_service] = lambda: ok
        r = client.post("/api/answer", json={"question": "  보증금?  "})
        assert r.status_code == 200
        body = r.json()
        assert body["question"] == "보증금?" and body["answer"] == "답 [1]."
        assert body["citations"][0]["key"] == "L:1" and body["notice"]

        assert client.post("/api/answer", json={"question": ""}).status_code == 422

        app.dependency_overrides[get_answer_service] = lambda: fail
        r = client.post("/api/answer", json={"question": "q"})
        assert r.status_code == 503 and "request_id" in r.json()
    finally:
        app.dependency_overrides.clear()
