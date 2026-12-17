"""답변: 근거 모으기(SQLite) · 인용 검증 · 서비스 흐름 · /api/answer · 대화(/api/chat)."""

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
    Turn,
    check_citations,
    clean_query,
    format_history,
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
    got = collect_sources(session, ["D:1", "L:4", "L:9", "bad-key"], today=TODAY)

    assert [(s.n, s.kind, s.key) for s in got] == [
        (1, SEARCH, "D:1"),
        (2, SEARCH, "L:4"),
        # L:9 는 현행 조문이 아니라, bad-key 는 형식이 틀려 빠진다
        (3, DEFINITION, "L:2"),
        (4, CITED, "L:3"),
    ]
    assert got[0].text.startswith("제1조(목적) 이 영은") and got[0].label == "제1조(목적)"
    assert got[2].law_name == "임대법" and got[2].valid_to is None


def test_collect_sources_truncates_and_marks(session: Session) -> None:  # noqa: F811
    limits = SourceLimits(search_chars=5, definitions=0, cited=0)
    got = collect_sources(session, ["L:4"], limits, today=TODAY)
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

    def sources(_: Session, keys: list[str]) -> list[Source]:
        return [_src(i, k) for i, k in enumerate(keys, 1)]

    return AnswerService(FakeSearch(hits), llm, n_search=6, sources=sources)  # type: ignore[arg-type]


def test_answer_cites_sources_and_drops_unknown_numbers() -> None:
    llm = FakeLLM("결론은 이렇다 [2]. 근거는 [1, 5].")
    out = _service(llm).answer(None, "보증금?")  # type: ignore[arg-type]

    assert out.answer == "결론은 이렇다 [2]. 근거는 [1]."
    assert out.found and out.invalid_citations == [5]
    assert [c.key for c in out.citations] == ["L:2", "L:1"]
    assert len(out.sources) == 2 and out.rewrites == ["바꾼 질의"] and out.model == "fake"
    assert out.search is not None and len(out.search.results) == 2
    system, user = llm.prompts[0]
    assert system.startswith("너는 한국 법령") and user.startswith("질문: 보증금?")
    assert "[2] 「임대법」 제2조 (검색 결과)" in user


def test_answer_with_keys_skips_search() -> None:
    """검색 화면은 이미 검색한 결과의 조문 키를 넘긴다 → 검색(재정렬 LLM)을 다시 하지 않는다."""
    svc = _service(FakeLLM("답 [2]."))
    keys = [f"L:{i}" for i in range(1, 9)]
    out = svc.answer(None, "q", keys=keys)  # type: ignore[arg-type]

    assert svc.search.calls == []  # type: ignore[attr-defined]
    assert [s.key for s in out.sources] == keys[:6]  # 상위 n_search 개만 근거로
    assert out.search is None and out.rewrites == [] and out.citations[0].key == "L:2"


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
        r = client.post("/api/answer", json={"question": "  보증금?  ", "limit": 20})
        assert r.status_code == 200
        body = r.json()
        assert body["question"] == "보증금?" and body["answer"] == "답 [1]."
        assert body["citations"][0]["key"] == "L:1" and body["notice"]
        # 화면이 검색을 다시 부르지 않도록 검색 결과 목록도 함께 (limit 개까지 검색)
        assert [a["article_no"] for a in body["search"]["results"]] == ["1", "2"]
        assert ok.search.calls[-1] == ("보증금?", 20)  # type: ignore[attr-defined]

        bad = client.post("/api/answer", json={"question": "q", "kinds": ["없는종류"]})
        assert bad.status_code == 422
        r = client.post("/api/answer", json={"question": "q", "keys": ["L:7", "L:3"]})
        assert r.json()["search"] is None and r.json()["sources"][0]["key"] == "L:7"
        too_many = client.post("/api/answer", json={"question": "q", "keys": ["L:1"] * 21})
        assert too_many.status_code == 422

        assert client.post("/api/answer", json={"question": ""}).status_code == 422

        app.dependency_overrides[get_answer_service] = lambda: fail
        r = client.post("/api/answer", json={"question": "q"})
        assert r.status_code == 503 and "request_id" in r.json()
    finally:
        app.dependency_overrides.clear()


@dataclass
class ScriptLLM:
    """부를 때마다 replies 를 차례로 돌려준다 (대화: 질의 바꿔 쓰기 → 답변)."""

    replies: list[str | Exception]
    model: str = "fake"
    prompts: list[tuple[str, str]] = field(default_factory=list)

    def complete(self, system: str, user: str, max_tokens: int = 2048, **_: Any) -> str:
        self.prompts.append((system, user))
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


HISTORY = [
    Turn("user", "음주운전으로 면허가 취소되면?"),
    Turn("assistant", "결격기간이 있습니다 [1][2].", keys=["T:82", "T:93", "T:44", "T:148"]),
]


def test_chat_without_history_searches_question_as_is() -> None:
    llm = ScriptLLM(["답 [1]."])
    svc = _service(llm)  # type: ignore[arg-type]
    out = svc.chat(None, "보증금?", [])  # type: ignore[arg-type]

    assert svc.search.calls == [("보증금?", 6)]  # type: ignore[attr-defined]
    assert len(llm.prompts) == 1  # 바꿔 쓰기 없이 답변만
    system, user = llm.prompts[0]
    assert "대화로 이어지는 질문" in system and user.startswith("질문: 보증금?")
    assert out.search_query == "보증금?" and out.found and out.search is None


def test_chat_condenses_follow_up_and_carries_previous_citations() -> None:
    llm = ScriptLLM(['검색 질의: "음주운전 면허 취소 후 재취득 결격기간 시행령"\n설명', "답 [3]."])
    svc = _service(llm)  # type: ignore[arg-type]
    out = svc.chat(None, "그럼 시행령에서는요?", HISTORY)  # type: ignore[arg-type]

    query = "음주운전 면허 취소 후 재취득 결격기간 시행령"
    assert out.search_query == query
    assert svc.search.calls == [(query, 6)]  # type: ignore[attr-defined]
    # 검색 결과 L:1, L:2 + 직전 답변 인용 앞 3개
    assert [s.key for s in out.sources] == ["L:1", "L:2", "T:82", "T:93", "T:44"]
    assert out.citations[0].key == "T:82"

    condense_user = llm.prompts[0][1]
    assert (
        "사용자: 음주운전으로" in condense_user and "새 질문: 그럼 시행령에서는요?" in condense_user
    )
    answer_user = llm.prompts[1][1]
    assert answer_user.startswith("이전 대화 (맥락 참고용, 근거 아님):")
    assert "도우미: 결격기간이 있습니다 ." in answer_user  # 이전 답변의 [n] 은 지운다
    assert "질문: 그럼 시행령에서는요?" in answer_user


def test_chat_falls_back_to_question_when_condense_fails() -> None:
    llm = ScriptLLM([RuntimeError("timeout"), "답 [1]."])
    svc = _service(llm)  # type: ignore[arg-type]
    out = svc.chat(None, "그럼요?", HISTORY)  # type: ignore[arg-type]
    assert out.search_query == "그럼요?" and out.found


def test_format_history_keeps_recent_and_trims() -> None:
    long = [Turn("user", f"질문{i}") for i in range(12)] + [Turn("assistant", "가" * 2000 + " [1]")]
    text = format_history(long)
    lines = text.splitlines()
    assert len(lines) == 8 and lines[0] == "사용자: 질문5"
    assert lines[-1].startswith("도우미: 가") and lines[-1].endswith(" …")


def test_clean_query() -> None:
    assert clean_query("\n 질의: ‘임대차 보증금 반환’ \n이유", "q") == "임대차 보증금 반환"
    assert clean_query("  ", "원래 질문") == "원래 질문"


def test_chat_api() -> None:
    svc = _service(ScriptLLM(["바꾼 질의", "답 [1]."]))  # type: ignore[arg-type]
    app.dependency_overrides[get_session] = lambda: None
    app.dependency_overrides[get_answer_service] = lambda: svc
    try:
        client = TestClient(app)
        msgs = [
            {"role": "user", "content": "보증금?"},
            {"role": "assistant", "content": "답 [1].", "keys": ["L:9"]},
            {"role": "user", "content": " 그럼 기간은? "},
        ]
        r = client.post("/api/chat", json={"messages": msgs})
        assert r.status_code == 200
        body = r.json()
        assert body["question"] == "그럼 기간은?" and body["search_query"] == "바꾼 질의"
        assert body["citations"][0]["key"] == "L:1"
        assert "text" not in body["sources"][0]  # 대화 기록을 가볍게: 본문은 조문 보기로

        bad = [
            [],
            [{"role": "assistant", "content": "답"}],  # 마지막이 질문이 아님
            [{"role": "system", "content": "q"}],
            [{"role": "user", "content": "가" * 1001}],
        ]
        for m in bad:
            assert client.post("/api/chat", json={"messages": m}).status_code == 422
    finally:
        app.dependency_overrides.clear()
