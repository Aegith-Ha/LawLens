"""인용 지도: 현행 조문의 본문에서 다른 조문 인용을 뽑아 reference 테이블에 둔다.

    조문 키 = "{law_id}:{article_no}" (버전과 무관. 지도는 오늘의 현행 조문만 담는다)
    from_type = to_type = "article"
    to_id = 인용한 조문 키. 법령을 정하지 못했거나 그 조문이 현행 법령에 없으면 NULL (raw_text 로 남김)

현행 조문 전체(약 20만 개)를 몇 초 만에 다시 해석할 수 있으므로, 바뀐 것만 고치지 않고 매번
전체를 다시 만든다. 한 트랜잭션에서 지우고 다시 넣으므로, 다 만들기 전까지는 이전 지도가 보인다.
시행예정 버전이 시행되는 날에도 바뀌므로 일배치 뒤에 매일 돈다 (scripts.sync law daily).
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from functools import cache

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from lawlens.core.db_schema import ArticleRow, LawRow, LawVersionRow, ReferenceRow
from lawlens.domain.references import (
    LawFamily,
    extract_aliases,
    family_names,
    normalize_law_name,
    resolve_citations,
)

log = logging.getLogger(__name__)

REFERENCE_JOB = "reference"
ARTICLE = "article"
_BATCH = 5000


@dataclass
class ReferenceStats:
    articles: int = 0  # 읽은 현행 조문
    citations: int = 0  # 본문의 인용 표현 (중복 포함, 자기 자신 인용 제외)
    linked: int = 0  # 저장한 조문 → 조문 연결 (중복 제외)
    unknown_law: int = 0  # 어느 법령인지 정하지 못한 인용 (중복 제외)
    missing_article: int = 0  # 법령은 찾았지만 현행 법령에 없는 조문 (중복 제외)


def article_key(law_id: str, article_no: str) -> str:
    return f"{law_id}:{article_no}"


def _current_articles(session: Session, today: date) -> list[tuple[str, str, str]]:
    """오늘 현행인 조문 (law_id, article_no, 본문)."""
    q = (
        select(LawVersionRow.law_id, ArticleRow.article_no, ArticleRow.text)
        .join(ArticleRow, ArticleRow.version_key == LawVersionRow.version_key)
        .where(
            LawVersionRow.valid_from <= today,
            LawVersionRow.valid_to > today,
            ArticleRow.is_deleted.is_(False),
        )
    )
    return [(r[0], r[1], r[2]) for r in session.execute(q)]


_LAW_TYPES = ("법률", "헌법")  # "법 제N조" 가 가리킬 수 있는 법령 종류
_DECREE_TYPES = ("대통령령", "대통령긴급명령")


def _rows(
    articles: list[tuple[str, str, str]],
    laws: dict[str, tuple[str, str]],
    stats: ReferenceStats,
) -> Iterator[dict[str, str | None]]:
    """laws: law_id → (법령명, 법령 종류)."""
    by_name: dict[str, str] = {}
    for law_id, (name, _) in sorted(laws.items()):
        by_name.setdefault(normalize_law_name(name), law_id)
    existing = {article_key(law_id, no) for law_id, no, _ in articles}
    texts_by_law: dict[str, list[str]] = {}
    for law_id, _, text in articles:
        texts_by_law.setdefault(law_id, []).append(text)

    def find_law(name: str) -> str | None:
        return by_name.get(normalize_law_name(name))

    def exists(law_id: str, article_no: str) -> bool:
        return article_key(law_id, article_no) in existing

    @cache
    def family(law_id: str) -> LawFamily:
        name, law_type = laws.get(law_id, ("", ""))
        law, decree, rule = (find_law(n) for n in family_names(name))
        if law is not None and laws[law][1] not in _LAW_TYPES:
            law = None  # 「가사소송규칙」 → 이름으로는 상위법을 알 수 없음 (줄임말 정의로 찾음)
        if law_type in _DECREE_TYPES:
            decree = decree or law_id
        elif law_type not in _LAW_TYPES:
            rule = rule or law_id  # 부령 · 대법원규칙 등: "이 규칙" 은 자기 자신
        return LawFamily(law, decree, rule)

    @cache
    def aliases(law_id: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for text in texts_by_law.get(law_id, []):
            for abbr, name in extract_aliases(text).items():
                target = find_law(name)
                if target and abbr not in out:
                    out[abbr] = target
        return out

    for law_id, no, text in articles:
        stats.articles += 1
        src = article_key(law_id, no)
        seen: set[tuple[str | None, str]] = set()
        for c in resolve_citations(text, law_id, family, find_law, aliases(law_id), exists):
            dst = article_key(c.law_id, c.article_no) if c.law_id else None
            if dst == src:
                continue  # "제3조제1항에 따른" 처럼 자기 조문 안을 가리킴
            stats.citations += 1
            to_id = dst if dst in existing else None
            key = (to_id, c.raw if to_id is None else "")
            if key in seen:
                continue
            seen.add(key)
            if to_id:
                stats.linked += 1
            elif c.law_id:
                stats.missing_article += 1
            else:
                stats.unknown_law += 1
            yield {
                "from_type": ARTICLE,
                "from_id": src,
                "to_type": ARTICLE,
                "to_id": to_id,
                "raw_text": c.raw,
            }


def build_references(
    session: Session, today: date, stats: ReferenceStats | None = None
) -> ReferenceStats:
    """조문 → 조문 인용을 모두 지우고 오늘의 현행 조문으로 다시 만든다 (판례 등 다른 인용은 그대로)."""
    stats = stats if stats is not None else ReferenceStats()
    laws = {
        r[0]: (r[1], r[2])
        for r in session.execute(select(LawRow.law_id, LawRow.name, LawRow.law_type))
    }
    articles = _current_articles(session, today)
    session.execute(delete(ReferenceRow).where(ReferenceRow.from_type == ARTICLE))
    batch: list[dict[str, str | None]] = []
    for row in _rows(articles, laws, stats):
        batch.append(row)
        if len(batch) >= _BATCH:
            session.execute(insert(ReferenceRow), batch)
            batch = []
    if batch:
        session.execute(insert(ReferenceRow), batch)
    session.commit()
    log.info(
        "인용 지도: 조문 %d개, 연결 %d개, 법령 모름 %d개, 조문 없음 %d개",
        stats.articles,
        stats.linked,
        stats.unknown_law,
        stats.missing_article,
    )
    return stats
