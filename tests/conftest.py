"""공통 pytest fixture."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from lawlens.core.config import get_settings
from lawlens.core.logging_setup import reset_logging


@pytest.fixture(autouse=True)
def _isolated_logging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """테스트 중 앱이 setup_logging() 을 불러도 저장소의 logs/ 대신 임시 폴더에 쓴다."""
    monkeypatch.setattr(get_settings(), "log_dir", tmp_path / "logs")
    yield
    reset_logging()
