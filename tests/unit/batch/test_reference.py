"""인용 지도 배치 (build_references): 현행 조문 → reference 테이블 (SQLite)."""

from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from lawlens.batch.reference.build import build_references
from lawlens.common.timeutil import MAX_DATE
from lawlens.core.database import get_sessionmaker, init_db
from lawlens.core.db_schema import (
    ArticleRow,
    LawRow,
    LawVersionRow,
    ReferenceRow,
)

TODAY = date(2026, 12, 15)


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    with get_sessionmaker(engine)() as s:
        yield s


def add_law(
    s: Session,
    law_id: str,
    name: str,
    law_type: str,
    articles: dict[str, str],
    valid: tuple[date, date] = (date(2020, 1, 1), MAX_DATE),
    version: str = "1",
) -> None:
    if s.get(LawRow, law_id) is None:
        s.add(LawRow(law_id=law_id, name=name, law_type=law_type, ministry=None))
    key = f"{law_id}{version}_20200101"
    s.add(
        LawVersionRow(
            version_key=key,
            mst=f"{law_id}{version}",
            law_id=law_id,
            effective_date=valid[0],
            promulgation_date=None,
            promulgation_no=None,
            revision_type=None,
            valid_from=valid[0],
            valid_to=valid[1],
            content_hash="h",
            fetched_at=datetime(2026, 1, 1),
        )
    )
    for i, (no, text) in enumerate(articles.items()):
        s.add(
            ArticleRow(
                article_id=f"{key}:{no}",
                version_key=key,
                seq=i,
                article_no=no,
                title=None,
                path=None,
                text=text,
            )
        )
    s.flush()


def links(s: Session) -> set[tuple[str, str | None, str]]:
    rows = s.execute(select(ReferenceRow).where(ReferenceRow.from_type == "article")).scalars()
    return {(r.from_id, r.to_id, r.raw_text) for r in rows}


def test_build_references(session: Session) -> None:
    s = session
    add_law(
        s,
        "L",
        "가사소송법",
        "법률",
        {"1": "제1조(목적) 이 법은 …", "2": "제2조 정의", "45": "제45조"},
    )
    add_law(
        s,
        "R",
        "가사소송규칙",
        "대법원규칙",
        {
            "1": '제1조(목적) 이 규칙은 「가사소송법」(이하 "법"이라 한다)의 시행에 필요한 사항을 정한다.',
            "2": "제2조 법 제45조 및 제2조에 따른 신청은 이 규칙 제1조에 따른다. 제2조제1항",
            "3": "제3조 「민법」 제750조와 법률 제1호 민법 일부개정법률 부칙 제2조, 「없는법」 제1조",
        },
    )
    add_law(s, "M", "민법", "법률", {"750": "제750조(불법행위)"})
    # 효력이 끝난 버전의 조문은 지도에 넣지 않는다
    add_law(
        s,
        "M",
        "민법",
        "법률",
        {"1": "제1조 제750조"},
        valid=(date(2010, 1, 1), date(2020, 1, 1)),
        version="0",
    )
    # 판례 인용은 건드리지 않는다
    s.add(
        ReferenceRow(
            from_type="precedent",
            from_id="P1",
            to_type="article",
            to_id="M:750",
            raw_text="민법 제750조",
        )
    )
    s.commit()

    stats = build_references(s, TODAY)

    assert links(s) == {
        ("R:2", "L:45", "법 제45조"),  # 줄임말 정의 (이하 "법") → 상위법
        ("R:2", "L:2", "제2조"),  # 이어진 인용은 앞 법령
        ("R:2", "R:1", "규칙 제1조"),
        ("R:3", "M:750", "「민법」 제750조"),
        ("R:3", None, "부칙 제2조"),  # 다른 법 개정법률의 부칙
        ("R:3", None, "「없는법」 제1조"),
    }
    assert (stats.articles, stats.linked, stats.unknown_law, stats.missing_article) == (7, 4, 2, 0)
    assert (
        s.scalar(select(ReferenceRow.to_id).where(ReferenceRow.from_type == "precedent")) == "M:750"
    )

    # 다시 만들어도 같은 결과 (지우고 다시 넣음)
    build_references(s, TODAY)
    assert len(links(s)) == 6


def test_law_without_alias_does_not_point_to_itself(session: Session) -> None:
    # 법률이 아닌 법령에서 "법" 이 무엇인지 모르면 자기 자신으로 잇지 않는다
    s = session
    add_law(s, "R", "어떤규칙", "대법원규칙", {"1": "제1조 법 제3조", "3": "제3조"})
    s.commit()
    build_references(s, TODAY)
    assert links(s) == {("R:1", None, "법 제3조")}


def test_decree_cites_parent_law_and_missing_article(session: Session) -> None:
    s = session
    add_law(s, "L", "건축법", "법률", {"11": "제11조"})
    add_law(
        s, "D", "건축법 시행령", "대통령령", {"5": "제5조 법 제11조 및 법 제99조에 따라 영 제5조"}
    )
    s.commit()
    stats = build_references(s, TODAY)
    assert links(s) == {("D:5", "L:11", "법 제11조"), ("D:5", None, "법 제99조")}
    assert stats.missing_article == 1  # 법령은 찾았지만 현행 법령에 없는 조문
