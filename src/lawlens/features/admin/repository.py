"""배치 실행 기록 · 진행 상태 조회 (PostgreSQL)."""

from collections.abc import Sequence

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from lawlens.core.db_schema import BatchRunRow, SyncStateRow


def has_batch_runs(session: Session) -> bool:
    """batch_run 테이블은 배치를 처음 실행할 때 만들어진다. 그 전에는 없을 수 있다."""
    return inspect(session.connection()).has_table(BatchRunRow.__tablename__)


def batch_runs(session: Session, limit: int) -> Sequence[BatchRunRow]:
    q = select(BatchRunRow).order_by(BatchRunRow.started_at.desc(), BatchRunRow.id.desc())
    return session.scalars(q.limit(limit)).all()


def sync_states(session: Session) -> Sequence[SyncStateRow]:
    return session.scalars(select(SyncStateRow).order_by(SyncStateRow.job)).all()
