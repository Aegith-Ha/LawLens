"""답변 근거 모으기: 검색 결과 상위 조문 + 정의 조항 + 인용하는 조문 (인용 지도).

번호는 LLM 에 보내는 순서이고, 답변의 [n] 인용이 이 번호를 가리킨다.
본문은 종류마다 앞부분만 보낸다 (긴 정의 조항 · 조문이 입력을 다 쓰지 않게).
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from lawlens.domain.references import article_key
from lawlens.features.search import repository
from lawlens.features.search.service import ArticleResult

SEARCH = "search"  # 검색 결과
DEFINITION = "definition"  # 검색 결과 조문이 속한 법령(시행령이면 상위 법률)의 정의 조항
CITED = "cited"  # 검색 결과 조문이 본문에서 인용하는 조문

KIND_LABEL = {SEARCH: "검색 결과", DEFINITION: "정의 조항", CITED: "인용된 조문"}


@dataclass(frozen=True)
class SourceLimits:
    search_chars: int = 6000  # 현행 조문 99%가 2,100자 이하지만, 긴 조문(결격사유 등)은 뒷부분이 핵심일 때가 많다
    expand_from: int = 3  # 검색 결과 상위 몇 개의 정의 조항 · 인용 조문을 붙일지
    definitions: int = 2
    definition_chars: int = 3000
    cited_per_article: int = 2
    cited: int = 4
    cited_chars: int = 800


DEFAULT_LIMITS = SourceLimits()


@dataclass
class Source:
    n: int
    kind: str
    key: str  # "{law_id}:{article_no}"
    article_id: str
    law_id: str
    law_name: str
    law_type: str
    article_no: str
    label: str  # "제3조의3(임차권등기명령)"
    valid_to: date | None  # 이날 시행예정 개정으로 바뀜. None = 예정된 개정 없음
    text: str
    truncated: bool = False


def _source(n: int, kind: str, a: dict[str, Any], chars: int) -> Source:
    text = a.get("text") or ""
    return Source(
        n=n,
        kind=kind,
        key=a["key"],
        article_id=a["article_id"],
        law_id=a["law_id"],
        law_name=a["law_name"],
        law_type=a["law_type"],
        article_no=a["article_no"],
        label=a["label"],
        valid_to=a.get("valid_to"),
        text=text,
        truncated=len(text) >= chars,
    )


def collect_sources(
    session: Session,
    results: list[ArticleResult],
    limits: SourceLimits = DEFAULT_LIMITS,
    today: date | None = None,
) -> list[Source]:
    """검색 결과(이미 상위 몇 개로 자른 것) → 번호 붙은 근거. 현행 조문이 아니면 빠진다."""
    keys = list(dict.fromkeys(article_key(a.law_id, a.article_no) for a in results))
    found = repository.articles_by_key(session, keys, limits.search_chars, today)
    out: list[Source] = []
    for k in keys:
        if k in found:
            out.append(_source(len(out) + 1, SEARCH, found[k], limits.search_chars))
    seen = {s.key for s in out}
    head = [s.key for s in out[: limits.expand_from]]

    defs: list[str] = []
    for ds in repository.definition_keys(session, head, today).values():
        defs += [d for d in ds if d not in seen and d not in defs]
    defs = defs[: limits.definitions]
    seen |= set(defs)

    cited: list[str] = []
    for src, ds in repository.cited_keys(session, head).items():
        # 같은 법령 안의 인용을 먼저 (다른 법령은 "외국인등록" 같은 곁가지 인용이 많다)
        own = sorted(ds, key=lambda d: d.partition(":")[0] != src.partition(":")[0])
        cited += [d for d in own if d not in seen and d not in cited][: limits.cited_per_article]
    cited = cited[: limits.cited]

    for kind, extra, chars in (
        (DEFINITION, defs, limits.definition_chars),
        (CITED, cited, limits.cited_chars),
    ):
        got = repository.articles_by_key(session, extra, chars, today)
        for k in extra:
            if k in got:
                out.append(_source(len(out) + 1, kind, got[k], chars))
    return out


def format_sources(question: str, sources: list[Source]) -> str:
    """LLM 에 보내는 질문 + 근거 조문."""
    parts = [f"질문: {question}", "근거 조문:"]
    for s in sources:
        head = f"[{s.n}] 「{s.law_name}」 {s.label} ({KIND_LABEL[s.kind]})"
        if s.valid_to:
            head += f" - {s.valid_to.isoformat()}부터 개정 시행 예정"
        body = s.text + (" …(이하 생략)" if s.truncated else "")
        parts.append(f"{head}\n{body}")
    return "\n\n".join(parts)
