import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from lawlens.core.logging_setup import setup_logging
from lawlens.main import app

client = TestClient(app)


@pytest.fixture
def log_dir(tmp_path: Path) -> Path:
    setup_logging("api", log_dir=tmp_path)
    return tmp_path / "api"


def lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def today(prefix: str) -> str:
    return f"{prefix}-{date.today().isoformat()}.log"


def test_access_log_and_request_id_header(log_dir: Path) -> None:
    r = client.get("/health")
    rid = r.headers["X-Request-ID"]
    access = lines(log_dir / today("access"))[-1]
    assert access["path"] == "/health"
    assert access["status"] == 200
    assert access["request_id"] == rid
    assert access["duration_ms"] >= 0


def test_incoming_request_id_is_reused_only_if_valid(log_dir: Path) -> None:
    ok = client.get("/health", headers={"X-Request-ID": "my-req-1"})
    assert ok.headers["X-Request-ID"] == "my-req-1"
    bad = client.get("/health", headers={"X-Request-ID": "bad id INJECT"})
    assert bad.headers["X-Request-ID"] != "bad id INJECT"


def test_request_body_is_not_logged(log_dir: Path) -> None:
    client.post("/api/parse", json={"query": "본문은 기록 안 함"})
    assert "본문은 기록 안 함" not in (log_dir / today("access")).read_text(encoding="utf-8")
