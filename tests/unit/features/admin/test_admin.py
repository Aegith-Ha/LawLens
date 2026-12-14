"""관리자 기능: 로그 파일 집계와 API."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lawlens.common.timeutil import today_kst
from lawlens.core.config import get_settings
from lawlens.features.admin import service
from lawlens.features.admin.log_reader import mask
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
    assert mask("postgresql+psycopg://u:pw@host/db") == "postgresql+psycopg://u:***@host/db"


def test_api_reads_configured_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    today = today_kst()
    write(tmp_path / "api" / f"access-{today}.log", [req("/api/search", day=today)])
    monkeypatch.setattr(get_settings(), "log_dir", tmp_path)
    assert client.get("/api/admin/access").json()["searches"] == 1
    assert client.get("/api/admin/errors").json() == {"total": 0, "items": []}
    assert client.get("/api/admin/access", params={"days": 0}).status_code == 422
