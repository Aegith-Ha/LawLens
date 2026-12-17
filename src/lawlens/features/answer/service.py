"""질문 → 검색 → 근거 조문 → 인용 붙은 답변 (한 번 묻고 답하기).

1. 검색: 검색 기능(SearchService)을 그대로 쓴다. 바꿔 쓰기 · 재정렬은 검색 설정(.env)을 따른다.
   화면처럼 이미 검색한 결과의 조문 키(keys)를 주면 검색을 다시 하지 않는다 (재정렬 LLM 을 두 번 부르지 않게).
2. 근거: 상위 조문 + 정의 조항 + 인용하는 조문 (sources.py).
3. 답변: prompts/answer.md. 문장마다 [n] 으로 근거 번호를 단다.
4. 인용 검증: 없는 번호는 지우고 invalid_citations 로 알린다. [1, 3] 은 [1][3] 으로 맞춘다.
   인용이 하나도 없으면 근거를 찾지 못한 답변(found=False)으로 본다.

대화(chat): 대화 기록은 화면(브라우저)이 갖고 있다가 매번 함께 보낸다. 서버는 기록을 저장하지 않는다.
- 이전 대화가 있으면 새 질문을 대화 없이도 통하는 검색 질의로 바꿔 쓴다 (prompts/condense.md, LLM 1회).
  "그럼 시행령에서는요?" 같은 후속 질문을 그대로 검색하면 엉뚱한 조문이 나오기 때문.
- 근거: 바꿔 쓴 질의의 검색 결과 + 직전 답변이 인용한 조문 (그 조문을 되묻는 질문에 대비).
- 답변 프롬프트에 최근 대화를 맥락으로 넣는다. 이전 답변의 [n] 은 번호가 달라 지운다.
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from lawlens.core.llm import LLM
from lawlens.domain.references import article_key
from lawlens.features.answer.prompts import load_prompt
from lawlens.features.answer.sources import Source, collect_sources, format_sources
from lawlens.features.search.hybrid import SearchMode
from lawlens.features.search.service import SearchResponse, SearchService

log = logging.getLogger(__name__)

SYSTEM = load_prompt("answer")
CHAT_SYSTEM = SYSTEM + "\n" + load_prompt("chat")
CONDENSE = load_prompt("condense")
HISTORY_MESSAGES = 8  # 프롬프트에 넣는 최근 대화 메시지 수 (질문 · 답변 4쌍)
HISTORY_CHARS = 1500  # 메시지 하나당 프롬프트에 넣는 글자 수
CARRY_KEYS = 3  # 근거에 이어 붙이는 직전 답변의 인용 조문 수
QUERY_CHARS = 300  # 바꿔 쓴 검색 질의 최대 길이
NOTICE = "법률 자문이 아닌 법령 정보입니다. 중요한 판단은 조문 원문과 전문가 확인을 거치세요."
NOT_FOUND = "관련 조문을 찾지 못했습니다. 질문을 조금 더 구체적으로 써 보세요."

_CITE = re.compile(r"\[(\d+(?:\s*[,，]\s*\d+)*)\]")

SourceCollector = Callable[[Session, list[str]], list[Source]]


class AnswerError(RuntimeError):
    """답변을 만들지 못함 (LLM 호출 실패 등)."""


@dataclass
class Turn:
    """대화의 이전 메시지. keys 는 도우미 답변이 인용한 조문 키 (순서대로)."""

    role: str  # "user" | "assistant"
    content: str
    keys: list[str] = field(default_factory=list)


@dataclass
class AnswerResult:
    question: str
    answer: str
    found: bool  # 근거 조문을 인용한 답변인지
    citations: list[Source] = field(default_factory=list)  # 답변이 인용한 근거 (처음 나온 순서)
    sources: list[Source] = field(default_factory=list)  # LLM 에 보낸 근거 전체
    invalid_citations: list[int] = field(default_factory=list)  # 없는 번호라 지운 인용
    rewrites: list[str] = field(default_factory=list)  # 검색에 함께 쓴 바꿔 쓴 질의
    search: SearchResponse | None = (
        None  # 검색 결과 목록 (keys 를 받아 검색하지 않았거나 대화면 None)
    )
    search_query: str = ""  # 대화: 이전 대화로 완성해 검색에 쓴 질의
    model: str = ""
    search_ms: int = 0
    llm_ms: int = 0
    took_ms: int = 0
    notice: str = NOTICE


def check_citations(text: str, n_sources: int) -> tuple[str, list[int], list[int]]:
    """답변의 [n] 인용을 검사한다 → (고친 답변, 쓴 번호(처음 나온 순서), 없는 번호)."""
    used: list[int] = []
    invalid: list[int] = []

    def fix(m: re.Match[str]) -> str:
        nums = [int(x) for x in re.split(r"\s*[,，]\s*", m.group(1))]
        ok = []
        for x in nums:
            if 1 <= x <= n_sources:
                ok.append(x)
                if x not in used:
                    used.append(x)
            elif x not in invalid:
                invalid.append(x)
        return "".join(f"[{x}]" for x in ok)

    return _CITE.sub(fix, text).strip(), used, invalid


def format_history(history: list[Turn]) -> str:
    """답변 프롬프트에 넣는 최근 대화. 이전 답변의 [n] 은 이번 근거 번호와 달라 지운다."""
    lines = []
    for t in history[-HISTORY_MESSAGES:]:
        text = _CITE.sub("", t.content) if t.role == "assistant" else t.content
        text = re.sub(r"[ \t]+", " ", text).strip()
        if len(text) > HISTORY_CHARS:
            text = text[:HISTORY_CHARS] + " …"
        lines.append(f"{'사용자' if t.role == 'user' else '도우미'}: {text}")
    return "\n".join(lines)


def clean_query(text: str, fallback: str) -> str:
    """바꿔 쓴 질의의 첫 줄만, 따옴표 · 머리말을 떼고 쓴다. 비면 원래 질문."""
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    line = re.sub(r"^(검색\s*질의|질의|질문)\s*[:：]\s*", "", line).strip(" \"'“”‘’`")
    return line[:QUERY_CHARS] or fallback


class AnswerService:
    def __init__(
        self,
        search: SearchService,
        llm: LLM,
        n_search: int = 6,
        sources: SourceCollector = collect_sources,
        max_tokens: int = 2048,
    ) -> None:
        self.search = search
        self.llm = llm
        self.n_search = n_search
        self.sources = sources
        self.max_tokens = max_tokens

    def answer(
        self,
        session: Session,
        question: str,
        limit: int | None = None,
        kinds: list[str] | None = None,
        mode: SearchMode = SearchMode.HYBRID,
        keys: list[str] | None = None,
    ) -> AnswerResult:
        """keys(검색 결과 조문 키, 순위 순)를 주면 검색하지 않고 그 상위 n_search 개를 근거로 쓴다.

        없으면 검색하고, 검색 결과 limit 개도 함께 돌려준다 (근거는 그중 상위 n_search 개).
        """
        started = time.perf_counter()
        resp = None
        if keys is None:
            resp = self.search.search(
                question, limit=max(limit or 0, self.n_search), kinds=kinds, mode=mode
            )
            keys = _keys(resp)
        search_ms = round((time.perf_counter() - started) * 1000)
        out = self._generate(session, question, keys[: self.n_search], SYSTEM, "")
        out.search = resp
        out.rewrites = resp.rewrites if resp else []
        out.search_ms = search_ms
        out.took_ms = round((time.perf_counter() - started) * 1000)
        return out

    def chat(self, session: Session, question: str, history: list[Turn]) -> AnswerResult:
        """이전 대화(history, 오래된 것부터)를 이어 받은 질문에 답한다."""
        started = time.perf_counter()
        query = self.condense(question, history) if history else question
        resp = self.search.search(query, limit=self.n_search)
        last = next((t for t in reversed(history) if t.role == "assistant"), None)
        carry = last.keys[:CARRY_KEYS] if last else []
        keys = list(dict.fromkeys([*_keys(resp)[: self.n_search], *carry]))
        search_ms = round((time.perf_counter() - started) * 1000)
        out = self._generate(session, question, keys, CHAT_SYSTEM, format_history(history))
        out.search_query = query
        out.rewrites = resp.rewrites
        out.search_ms = search_ms
        out.took_ms = round((time.perf_counter() - started) * 1000)
        return out

    def condense(self, question: str, history: list[Turn]) -> str:
        """후속 질문 → 이전 대화 없이도 통하는 검색 질의. 실패하면 원래 질문으로 검색한다."""
        user = f"이전 대화:\n{format_history(history)}\n\n새 질문: {question}"
        try:
            return clean_query(self.llm.complete(CONDENSE, user, max_tokens=300), question)
        except Exception:
            log.warning("대화 질문 바꿔 쓰기 실패, 원래 질문으로 검색: %r", question, exc_info=True)
            return question

    def _generate(
        self, session: Session, question: str, keys: list[str], system: str, history: str
    ) -> AnswerResult:
        """근거 모으기 → LLM → 인용 검증. 근거가 없으면 LLM 을 부르지 않는다."""
        sources = self.sources(session, keys)
        out = AnswerResult(
            question=question, answer=NOT_FOUND, found=False, sources=sources, model=self.llm.model
        )
        if not sources:
            return out
        user = format_sources(question, sources)
        if history:
            user = f"이전 대화 (맥락 참고용, 근거 아님):\n{history}\n\n{user}"
        t = time.perf_counter()
        try:
            text = self.llm.complete(system, user, max_tokens=self.max_tokens)
        except Exception as e:
            log.warning("답변 생성 실패: %r", question, exc_info=True)
            raise AnswerError("답변을 만들지 못했습니다. 잠시 뒤 다시 시도하세요.") from e
        out.llm_ms = round((time.perf_counter() - t) * 1000)
        out.answer, used, out.invalid_citations = check_citations(text, len(sources))
        out.citations = [sources[n - 1] for n in used]
        out.found = bool(used)
        return out


def _keys(resp: SearchResponse) -> list[str]:
    return [article_key(a.law_id, a.article_no) for a in [*resp.exact, *resp.results]]
