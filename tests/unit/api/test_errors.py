import json
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response

from lawlens.core.logging_setup import setup_logging
from lawlens.main import app, create_app

client = TestClient(app)  # lifespan(모델 로딩)을 돌리지 않도록 with 없이 쓴다


def assert_common(r: Response, status: int) -> dict[str, Any]:
    assert r.status_code == status
    body: dict[str, Any] = r.json()
    assert body["detail"]
    assert body["request_id"] == r.headers["X-Request-ID"]
    return body


def test_not_found_is_common_json() -> None:
    assert_common(client.get("/no-such-path"), 404)


def test_method_not_allowed_is_common_json() -> None:
    assert_common(client.get("/api/parse"), 405)


def test_validation_error_lists_fields_without_echoing_input() -> None:
    r = client.post("/api/parse", json={"wrong": "민감한 입력"})
    body = assert_common(r, 422)
    assert body["errors"][0]["loc"] == ["body", "query"]
    assert "민감한 입력" not in r.text


def test_unexpected_error_is_500_with_request_id_and_logged(tmp_path: Path) -> None:
    boom_app = create_app()

    @boom_app.get("/boom")
    def boom() -> None:
        raise RuntimeError("내부 비밀 메시지")

    setup_logging("api", log_dir=tmp_path)
    r = TestClient(boom_app, raise_server_exceptions=False).get("/boom")
    body = assert_common(r, 500)
    assert "내부 비밀 메시지" not in r.text

    app_log = tmp_path / "api" / f"app-{date.today().isoformat()}.log"
    lines = [json.loads(x) for x in app_log.read_text(encoding="utf-8").splitlines()]
    err = [x for x in lines if x["request_id"] == body["request_id"]][-1]
    assert err["level"] == "ERROR"
    assert "내부 비밀 메시지" in err["exc"]

    access_log = tmp_path / "api" / f"access-{date.today().isoformat()}.log"
    assert '"status": 500' in access_log.read_text(encoding="utf-8")
