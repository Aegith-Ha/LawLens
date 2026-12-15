"""평가셋 작성에 쓰는 법령 목록 (PostgreSQL)."""

import re
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from lawlens.common.timeutil import KST, today_kst
from lawlens.core.db_schema import IndexStateRow, LawVersionRow, SyncStateRow

_SPACES = re.compile(r"\s+")


def norm_name(name: str) -> str:
    """법령명 비교용: 공백 제거 ("관한특별법" 과 "관한 특별법" 을 같게)."""
    return _SPACES.sub("", name)


def data_snapshot(session: Session) -> dict[str, Any]:
    """평가할 때의 법령 데이터 상태. 평가는 실행한 날의 현행 법령으로 하므로 결과에 같이 남긴다.

    law_daily: 일배치가 반영한 마지막 날 (그 뒤의 개정은 DB 에 없음)
    search_indexed_at: 검색 색인을 마지막으로 반영한 시각
    current_versions: 오늘 시행 중인 법령 버전 수
    """
    d = today_kst()
    daily = session.scalar(
        select(SyncStateRow.last_success_date).where(SyncStateRow.job == "law_daily")
    )
    indexed = session.scalar(
        select(func.max(IndexStateRow.indexed_at)).where(IndexStateRow.index_name == "search")
    )
    current = session.scalar(
        select(func.count())
        .select_from(LawVersionRow)
        .where(LawVersionRow.valid_from <= d, LawVersionRow.valid_to > d)
    )
    if (
        indexed is not None
        and indexed.tzinfo is None
        and session.get_bind().dialect.name == "postgresql"
    ):
        # 시간대 없는 컬럼은 DB 세션 시간대(원격 서버는 UTC)로 저장돼 있다
        indexed = indexed.replace(tzinfo=ZoneInfo(str(session.scalar(text("show timezone")))))
    if indexed is not None and indexed.tzinfo is not None:
        indexed = indexed.astimezone(KST)
    return {
        "law_daily": daily.isoformat() if daily else None,
        "search_indexed_at": indexed.isoformat(timespec="seconds") if indexed else None,
        "current_versions": current,
    }


@dataclass
class LawCatalog:
    name_to_id: dict[str, str] = field(default_factory=dict)  # 정규화한 이름 → law_id
    current: set[str] = field(default_factory=set)  # 현행 조문 키 "{law_id}:{article_no}"

    def law_id(self, name: str) -> str | None:
        return self.name_to_id.get(norm_name(name))

    def has_article(self, law_id: str, article_no: str) -> bool:
        return f"{law_id}:{article_no}" in self.current

    @classmethod
    def load(cls, session: Session) -> LawCatalog:
        cat = cls()
        for law_id, name in session.execute(text("select law_id, name from law")):
            cat.name_to_id.setdefault(norm_name(name), law_id)
        rows = session.execute(
            text(
                "select v.law_id, a.article_no from article a"
                " join law_version v using (version_key)"
                " where v.valid_from <= :d and v.valid_to > :d and not a.is_deleted"
            ),
            {"d": today_kst()},
        )
        cat.current = {f"{law_id}:{no}" for law_id, no in rows}
        return cat


def article_label(article_no: str) -> str:
    """ "3의2" → "제3조의2"."""
    main, _, branch = article_no.partition("의")
    return f"제{main}조의{branch}" if branch else f"제{main}조"


def article_text(session: Session, law_id: str, article_no: str) -> str | None:
    """현행 조문을 "[법령명 제N조(제목)]\n본문" 으로. 없으면 None."""
    row = session.execute(
        text(
            "select l.name, coalesce(a.title, ''), a.text"
            " from article a join law_version v using (version_key) join law l using (law_id)"
            " where v.law_id = :lid and a.article_no = :no"
            " and v.valid_from <= :d and v.valid_to > :d and not a.is_deleted limit 1"
        ),
        {"lid": law_id, "no": article_no, "d": today_kst()},
    ).first()
    if row is None:
        return None
    name, title, body = row
    return f"[{name} {article_label(article_no)}{f'({title})' if title else ''}]\n{body}"
