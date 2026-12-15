"""연결 조문 (인용 지도 조회): repository.related_counts · get_related, /api/related (SQLite)."""

from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from lawlens.batch.reference.build import build_references
from lawlens.common.timeutil import MAX_DATE
from lawlens.core.database import get_session, get_sessionmaker, init_db
from lawlens.core.db_schema import ArticleRow, LawRow, LawVersionRow
from lawlens.features.search import repository
from lawlens.main import app

TODAY = date(2026, 12, 15)


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    with get_sessionmaker(engine)() as s:
        _laws(s)
        build_references(s, TODAY)
        yield s


def add_law(
    s: Session,
    law_id: str,
    name: str,
    law_type: str,
    articles: list[tuple[str, str | None, str]],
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
    for i, (no, title, text) in enumerate(articles):
        s.add(
            ArticleRow(
                article_id=f"{key}:{no}",
                version_key=key,
                seq=i,
                article_no=no,
                title=title,
                path=None,
                text=text,
            )
        )
    s.flush()


def _laws(s: Session) -> None:
    add_law(
        s,
        "L",
        "임대법",
        "법률",
        [
            ("1", "목적", "제1조(목적) 이 법은 임대를 정한다."),
            ("2", "정의", "제2조(정의) 이 법에서 사용하는 용어의 뜻은 다음과 같다."),
            ("3", "대항력", "제3조(대항력) 제2조에 따른 임차인은 「민법」 제536조를 준용한다."),
            ("4", "보증금", "제4조(보증금) 제3조에 따른 대항력을 갖춘 임차인은"),
            ("5", "물건의 정의", "제5조(물건의 정의) 물건은"),
        ],
    )
    # 과거 버전 조문은 현행이 아니므로 보이지 않는다
    add_law(
        s,
        "L",
        "임대법",
        "법률",
        [("9", None, "제9조 제3조를 준용한다.")],
        valid=(date(2010, 1, 1), date(2020, 1, 1)),
        version="0",
    )
    add_law(
        s,
        "D",
        "임대법 시행령",
        "대통령령",
        [("1", "목적", "제1조(목적) 이 영은 「임대법」 제3조에서 위임한 사항을 정한다.")],
    )
    add_law(
        s,
        "M",
        "민법",
        "법률",
        [("536", "동시이행의 항변권", "제536조(동시이행의 항변권) 쌍무계약")],
    )
    add_law(s, "X", "다른법", "법률", [("7", None, "제7조 「임대법」 제3조에 따른 임차인")])
    s.commit()


def test_related_counts(session: Session) -> None:
    counts = repository.related_counts(session, ["L:3", "L:2", "D:1", "M:536", "nokey"], TODAY)
    assert counts == {
        "L:3": {"cites": 2, "definitions": 1, "cited_by": 3},
        "L:2": {"cites": 0, "definitions": 0, "cited_by": 1},
        # 시행령은 상위 법률의 정의 조항을 본다
        "D:1": {"cites": 1, "definitions": 1, "cited_by": 0},
        "M:536": {"cites": 0, "definitions": 0, "cited_by": 1},
    }


def test_get_related(session: Session) -> None:
    r = repository.get_related(session, "L", "3", today=TODAY)
    assert r["key"] == "L:3"
    assert [(a["key"], a["raw"]) for a in r["cites"]] == [
        ("L:2", "제2조"),
        ("M:536", "「민법」 제536조"),
    ]
    assert r["cites"][1]["label"] == "제536조(동시이행의 항변권)"
    assert r["cites"][1]["article_id"] == "M1_20200101:536"
    assert r["cites"][1]["text"].startswith("제536조")
    assert "seq" not in r["cites"][0]
    # "물건의 정의" 같은 개별 정의는 빼고 "정의" 조항만
    assert [a["key"] for a in r["definitions"]] == ["L:2"]
    # 같은 법령 → 시행령 → 다른 법령 순
    assert [a["key"] for a in r["cited_by"]] == ["L:4", "D:1", "X:7"]
    assert r["cited_by_total"] == 3


def test_get_related_limit_and_unknown(session: Session) -> None:
    r = repository.get_related(session, "L", "3", limit=1, today=TODAY)
    assert ([a["key"] for a in r["cited_by"]], r["cited_by_total"]) == (["L:4"], 3)
    empty = repository.get_related(session, "Z", "1", today=TODAY)
    assert (empty["cites"], empty["definitions"], empty["cited_by"], empty["cited_by_total"]) == (
        [],
        [],
        [],
        0,
    )


def test_related_api(session: Session) -> None:
    def override() -> Any:
        yield session

    app.dependency_overrides[get_session] = override
    try:
        client = TestClient(app)
        r = client.get("/api/related/L/3", params={"limit": 2})
        assert r.status_code == 200
        assert [a["key"] for a in r.json()["cited_by"]] == ["L:4", "D:1"]
        r = client.post("/api/related/counts", json={"keys": ["L:3"]})
        assert r.status_code == 200
        assert r.json()["L:3"]["cited_by"] == 3
        assert client.post("/api/related/counts", json={"keys": ["k"] * 101}).status_code == 422
        assert client.get("/api/related/L/3", params={"limit": 0}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_session, None)
