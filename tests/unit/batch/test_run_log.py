"""배치 실행 기록 (batch_run)."""

from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from lawlens.batch.pipeline.run_log import record_run
from lawlens.core.database import get_sessionmaker, init_db
from lawlens.core.db_schema import BatchRunRow


@dataclass
class Stats:
    saved: int = 0
    failed: int = 0


@pytest.fixture
def maker(tmp_path: Path) -> sessionmaker[Session]:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    return get_sessionmaker(engine)


def only(maker: sessionmaker[Session]) -> BatchRunRow:
    with maker() as s:
        return s.scalars(select(BatchRunRow)).one()


def test_success_records_stats_and_params(maker: sessionmaker[Session]) -> None:
    with record_run(maker, "law_daily", {"since": "2026-12-01", "query": None}) as run:
        row = only(maker)
        assert (row.status, row.finished_at) == ("running", None)
        run.stats = Stats(saved=3)
    row = only(maker)
    assert (row.status, row.error) == ("success", None)
    assert row.finished_at is not None and row.host
    assert row.params == {"since": "2026-12-01"}
    assert row.stats == {"saved": 3, "failed": 0}


def test_item_failures_make_it_partial(maker: sessionmaker[Session]) -> None:
    with record_run(maker, "law_daily") as run:
        run.stats = Stats(saved=3, failed=1)
    assert only(maker).status == "partial"


@pytest.mark.parametrize("exc", [RuntimeError("OC=secret&MST=1"), KeyboardInterrupt()])
def test_failure_keeps_progress_and_masks_secrets(
    maker: sessionmaker[Session], exc: BaseException
) -> None:
    stats = Stats()
    with pytest.raises(type(exc)), record_run(maker, "law_daily") as run:
        run.stats = stats
        stats.saved = 2
        raise exc
    row = only(maker)
    assert row.status == "failed" and row.stats["saved"] == 2
    assert row.error is not None and row.error.startswith(type(exc).__name__)
    assert "secret" not in row.error
