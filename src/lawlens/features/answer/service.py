"""질문 → 검색 → 근거 조문 → 인용 붙은 답변 (한 번 묻고 답하기).

1. 검색: 검색 기능(SearchService)을 그대로 쓴다. 바꿔 쓰기 · 재정렬은 검색 설정(.env)을 따른다.
2. 근거: 상위 조문 + 정의 조항 + 인용하는 조문 (sources.py).
3. 답변: prompts/answer.md. 문장마다 [n] 으로 근거 번호를 단다.
4. 인용 검증: 없는 번호는 지우고 invalid_citations 로 알린다. [1, 3] 은 [1][3] 으로 맞춘다.
   인용이 하나도 없으면 근거를 찾지 못한 답변(found=False)으로 본다.
"""

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from lawlens.core.llm import LLM
from lawlens.features.answer.prompts import load_prompt
from lawlens.features.answer.sources import Source, collect_sources, format_sources
from lawlens.features.search.service import ArticleResult, SearchService

log = logging.getLogger(__name__)

SYSTEM = load_prompt("answer")
NOTICE = "법률 자문이 아닌 법령 정보입니다. 중요한 판단은 조문 원문과 전문가 확인을 거치세요."
NOT_FOUND = "관련 조문을 찾지 못했습니다. 질문을 조금 더 구체적으로 써 보세요."

_CITE = re.compile(r"\[(\d+(?:\s*[,，]\s*\d+)*)\]")

SourceCollector = Callable[[Session, list[ArticleResult]], list[Source]]


class AnswerError(RuntimeError):
    """답변을 만들지 못함 (LLM 호출 실패 등)."""


@dataclass
class AnswerResult:
    question: str
    answer: str
    found: bool  # 근거 조문을 인용한 답변인지
    citations: list[Source] = field(default_factory=list)  # 답변이 인용한 근거 (처음 나온 순서)
    sources: list[Source] = field(default_factory=list)  # LLM 에 보낸 근거 전체
    invalid_citations: list[int] = field(default_factory=list)  # 없는 번호라 지운 인용
    rewrites: list[str] = field(default_factory=list)  # 검색에 함께 쓴 바꿔 쓴 질의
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

    def answer(self, session: Session, question: str) -> AnswerResult:
        started = time.perf_counter()
        resp = self.search.search(question, limit=self.n_search)
        search_ms = round((time.perf_counter() - started) * 1000)
        hits = [*resp.exact, *resp.results][: self.n_search]
        sources = self.sources(session, hits)
        out = AnswerResult(
            question=question,
            answer=NOT_FOUND,
            found=False,
            sources=sources,
            rewrites=resp.rewrites,
            model=self.llm.model,
            search_ms=search_ms,
        )
        if sources:
            t = time.perf_counter()
            try:
                text = self.llm.complete(
                    SYSTEM, format_sources(question, sources), max_tokens=self.max_tokens
                )
            except Exception as e:
                log.warning("답변 생성 실패: %r", question, exc_info=True)
                raise AnswerError("답변을 만들지 못했습니다. 잠시 뒤 다시 시도하세요.") from e
            out.llm_ms = round((time.perf_counter() - t) * 1000)
            out.answer, used, out.invalid_citations = check_citations(text, len(sources))
            out.citations = [sources[n - 1] for n in used]
            out.found = bool(used)
        out.took_ms = round((time.perf_counter() - started) * 1000)
        return out
