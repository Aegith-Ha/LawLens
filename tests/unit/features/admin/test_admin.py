"""관리자 기능: 로그 파일 집계와 API."""

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from lawlens.common.text import mask_secrets
from lawlens.common.timeutil import KST, today_kst
from lawlens.core.config import get_settings
from lawlens.core.database import get_session, get_sessionmaker, init_db
from lawlens.core.db_schema import BatchRunRow, SyncStateRow
from lawlens.features.admin import service
from lawlens.features.admin.repository import BatchFilter
from lawlens.main import app

DAY = date(2026, 12, 14)
client = TestClient(app)


def write(path: Path, rows: list[dict[str, Any]], tail: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + tail, encoding="utf-8")


def req(path: str, hour: int = 9, day: date = DAY, **kw: Any) -> dict[str, Any]:
    return {
        "ts": f"{day}T{hour:02d}:00:00.000+09:00",
        "method": "GET",
        "path": path,
        "status": 200,
        "duration_ms": 10.0,
        "client": "127.0.0.1",
        "request_id": "r0",
    } | kw


def test_access_by_hour_skips_automatic_and_admin_requests(tmp_path: Path) -> None:
    rows = [
        req("/api/search", 9, duration_ms=100),
        req("/api/search", 9, duration_ms=300, client="10.0.0.2"),
        req("/api/search", 10, duration_ms=200, status=500),
        req("/api/articles/291731_20261110:39", 10),
        req("/api/articles/283841_20260911:39의4", 10),
        *[req(p) for p in ("/health", "/api/meta", "/admin", "/api/admin/access", "/static/a.css")],
    ]
    write(tmp_path / "api" / f"access-{DAY}.log", rows, tail='{"ts": "쓰는 중')
    r = service.access_summary(tmp_path, DAY, 1)
    assert (r["total"], r["searches"], r["clients"], r["errors"]) == (5, 3, 2, 1)
    assert (r["search_p50_ms"], r["search_p95_ms"]) == (200, 300)
    assert len(r["buckets"]) == 24
    assert [b["requests"] for b in r["buckets"] if b["label"] in ("09", "10")] == [2, 3]
    assert [(p["path"], p["requests"], p["errors"]) for p in r["paths"]] == [
        ("/api/search", 3, 1),
        ("/api/articles/{id}", 2, 0),
    ]


def test_access_by_day_includes_days_without_log(tmp_path: Path) -> None:
    write(tmp_path / "api" / "access-2026-12-12.log", [req("/", day=date(2026, 12, 12))])
    write(tmp_path / "api" / "access-2026-12-11.log", [req("/", day=date(2026, 12, 11))])
    r = service.access_summary(tmp_path, DAY, 3)
    assert [(b["label"], b["requests"]) for b in r["buckets"]] == [
        ("2026-12-12", 1),
        ("2026-12-13", 0),
        ("2026-12-14", 0),
    ]
    assert r["search_p50_ms"] is None


def test_errors_join_request_and_include_batch(tmp_path: Path) -> None:
    def log(level: str, hour: int, **kw: Any) -> dict[str, Any]:
        ts = f"{DAY}T{hour:02d}:00:00.000+09:00"
        return {"ts": ts, "level": level, "logger": "x", "request_id": "-", "msg": level} | kw

    write(tmp_path / "api" / f"access-{DAY}.log", [req("/api/search", status=500, request_id="r1")])
    write(
        tmp_path / "api" / f"app-{DAY}.log",
        [log("INFO", 8), log("ERROR", 9, request_id="r1", exc="Traceback"), log("WARNING", 10)],
    )
    exc = "for url 'https://www.law.go.kr/DRF/lawService.do?OC=secret&MST=1'"
    write(tmp_path / "batch" / f"law_sync-{DAY}.log", [log("ERROR", 11, exc=exc)])

    r = service.error_list(tmp_path, DAY, 1)
    batch, api = r["items"]
    assert r["total"] == 2
    assert (api["request"], api["status"], api["request_id"]) == ("GET /api/search", 500, "r1")
    assert (batch["source"], batch["request"], batch["request_id"]) == ("law_sync", None, None)
    assert "secret" not in batch["exception"] and "MST=1" in batch["exception"]
    assert service.error_list(tmp_path, DAY, 1, warnings=True)["total"] == 3
    assert len(service.error_list(tmp_path, DAY, 1, warnings=True, limit=1)["items"]) == 1


def test_mask_hides_db_password() -> None:
    assert mask_secrets("postgresql+psycopg://u:pw@host/db") == "postgresql+psycopg://u:***@host/db"


def test_api_reads_configured_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    today = today_kst()
    write(tmp_path / "api" / f"access-{today}.log", [req("/api/search", day=today)])
    monkeypatch.setattr(get_settings(), "log_dir", tmp_path)
    assert client.get("/api/admin/access").json()["searches"] == 1
    assert client.get("/api/admin/errors").json() == {"total": 0, "items": []}
    assert client.get("/api/admin/access", params={"days": 0}).status_code == 422


def test_batch_history_orders_and_marks_interrupted(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    now = datetime(2026, 12, 14, 12, tzinfo=KST)

    def run(status: str, started: datetime, finished: datetime | None) -> BatchRunRow:
        return BatchRunRow(
            job="law_daily", status=status, started_at=started, finished_at=finished,
            host="pc", params={}, stats={"saved": 1},
        )  # fmt: skip

    with get_sessionmaker(engine)() as s:
        s.add(run("running", datetime(2026, 12, 12, 3, tzinfo=KST), None))
        s.add(
            run(
                "success",
                datetime(2026, 12, 13, 3, tzinfo=KST),
                datetime(2026, 12, 13, 3, 2, 5, tzinfo=KST),
            )
        )
        s.add(run("running", datetime(2026, 12, 14, 11, tzinfo=KST), None))
        s.add(SyncStateRow(job="law_daily", last_success_date=DAY, updated_at=now))
        s.commit()
        r = service.batch_history(s, now=now)
        assert [x["status"] for x in r["items"]] == ["running", "success", "interrupted"]
        assert r["items"][1]["duration_s"] == 125
        assert r["items"][1]["started_at"] == "2026-12-13T03:00:00+09:00"
        assert r["states"] == [{"job": "law_daily", "last_success_date": DAY}]
        one = service.batch_history(s, size=1, now=now)
        assert (len(one["items"]), one["total"], one["pages"]) == (1, 3, 3)


def test_batch_history_before_first_run(tmp_path: Path) -> None:
    """batch_run 테이블은 배치가 처음 돌 때 만들어진다. 그 전에도 화면은 열려야 한다."""
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    BatchRunRow.__table__.drop(engine)  # type: ignore[attr-defined]
    with get_sessionmaker(engine)() as s:
        r = service.batch_history(s)
        assert (r["items"], r["total"], r["pages"], r["jobs"]) == ([], 0, 1, [])


def _runs(tmp_path: Path) -> Any:
    """검색 · 페이지 시험용 기록 25개 (12/1 ~ 12/25 하루 하나씩, 12/25 가 최신)."""
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    maker = get_sessionmaker(engine)
    with maker() as s:
        for d in range(1, 26):
            failed = d % 5 == 0
            s.add(
                BatchRunRow(
                    job="index_search" if d % 2 else "law_daily",
                    status="failed" if failed else "running" if d in (3, 24) else "success",
                    started_at=datetime(2026, 12, d, 3, tzinfo=KST),
                    finished_at=None if d in (3, 24) else datetime(2026, 12, d, 4, tzinfo=KST),
                    host="ubuntu-ha" if d > 20 else "pc",
                    params={},
                    stats={},
                    error=f"TimeoutError: 100%_done day{d}" if failed else None,
                )
            )
        s.commit()
    return maker


def test_batch_history_filters(tmp_path: Path) -> None:
    maker = _runs(tmp_path)
    now = datetime(2026, 12, 24, 12, tzinfo=KST)

    def ids(**kw: Any) -> list[int]:
        with maker() as s:
            return [x["id"] for x in service.batch_history(s, BatchFilter(**kw), now=now)["items"]]

    assert ids(job="law_daily", since=date(2026, 12, 15)) == [24, 22, 20, 18, 16]
    assert ids(status="failed") == [25, 20, 15, 10, 5]
    assert ids(status="interrupted") == [3]  # 24시간 넘게 running → 중단됨
    assert ids(status="running") == [24]  # 시작한 지 9시간
    assert ids(q="UBUNTU", until=date(2026, 12, 22)) == [22, 21]  # 대소문자 무시, 종료일 포함
    assert ids(q="100%_") == [25, 20, 15, 10, 5]  # % · _ 는 글자 그대로 찾는다
    assert ids(q="0%d") == []  # 와일드카드였다면 "0%_d" 와 맞았을 것
    with maker() as s:
        r = service.batch_history(s, now=now)
        assert r["jobs"] == ["index_search", "law_daily"]


def test_batch_history_pages(tmp_path: Path) -> None:
    maker = _runs(tmp_path)
    with maker() as s:
        first = service.batch_history(s, page=1, size=10)
        last = service.batch_history(s, page=3, size=10)
        beyond = service.batch_history(s, page=4, size=10)
    assert (first["total"], first["pages"], len(first["items"])) == (25, 3, 10)
    assert first["items"][0]["id"] == 25
    assert [x["id"] for x in last["items"]] == [5, 4, 3, 2, 1]
    assert beyond["items"] == [] and beyond["total"] == 25


def test_batches_api_params(tmp_path: Path) -> None:
    maker = _runs(tmp_path)

    def session() -> Any:
        with maker() as s:
            yield s

    app.dependency_overrides[get_session] = session
    try:
        r = client.get("/api/admin/batches", params={"job": "law_daily", "q": " pc ", "size": 3})
        assert r.status_code == 200
        body = r.json()
        assert (body["total"], body["pages"], len(body["items"])) == (10, 4, 3)
        assert client.get("/api/admin/batches", params={"status": "oops"}).status_code == 422
        assert client.get("/api/admin/batches", params={"size": 101}).status_code == 422
        assert client.get("/api/admin/batches", params={"since": "2026-13-01"}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_session, None)
