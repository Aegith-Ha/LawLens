import json
import logging
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from lawlens.core.logging_setup import (
    DailyFileHandler,
    JsonFormatter,
    request_id_var,
    setup_logging,
)


def read_lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_api_logs_json_with_request_id_and_extra(tmp_path: Path) -> None:
    setup_logging("api", log_dir=tmp_path)
    token = request_id_var.set("abc123")
    try:
        logging.getLogger("lawlens.features.search.x").info(
            "hello %s", "world", extra={"mode": "hybrid"}
        )
    finally:
        request_id_var.reset(token)

    lines = read_lines(tmp_path / "api" / f"app-{date.today().isoformat()}.log")
    assert lines[-1]["msg"] == "hello world"
    assert lines[-1]["request_id"] == "abc123"
    assert lines[-1]["mode"] == "hybrid"
    assert lines[-1]["level"] == "INFO"


def test_batch_log_file_named_after_job(tmp_path: Path) -> None:
    setup_logging("batch", name="law_sync", log_dir=tmp_path)
    logging.getLogger("lawlens.batch.law.sync").info("start")
    assert (tmp_path / "batch" / f"law_sync-{date.today().isoformat()}.log").exists()
    assert not (tmp_path / "api").exists()


def test_batch_requires_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        setup_logging("batch", log_dir=tmp_path)


def test_daily_handler_switches_file_when_date_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    handler = DailyFileHandler(tmp_path, "app")
    handler.setFormatter(JsonFormatter())
    record = logging.LogRecord("t", logging.INFO, "", 0, "m", None, None)

    monkeypatch.setattr(handler, "_today", lambda: date(2026, 11, 17))
    handler.emit(record)
    monkeypatch.setattr(handler, "_today", lambda: date(2026, 11, 18))
    handler.emit(record)
    handler.close()

    assert (tmp_path / "app-2026-11-17.log").exists()
    assert (tmp_path / "app-2026-11-18.log").exists()
