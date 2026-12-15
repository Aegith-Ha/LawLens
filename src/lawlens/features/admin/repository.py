"""배치 실행 기록 · 진행 상태 조회 (PostgreSQL)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import ColumnElement, and_, func, inspect, or_, select
from sqlalchemy.orm import Session

from lawlens.common.timeutil import KST
from lawlens.core.db_schema import BatchRunRow, SyncStateRow


@dataclass(frozen=True)
class BatchFilter:
    """배치 내역 검색 조건. 비어 있는 조건은 거르지 않는다."""

    job: str | None = None
    status: str | None = (
        None  # running · success · partial · failed · interrupted(오래 running 인 것)
    )
    q: str | None = None  # 오류 내용 · 실행한 컴퓨터 · 배치 이름의 일부
    since: date | None = None  # 시작일 (KST, 이날 포함)
    until: date | None = None  # 종료일 (KST, 이날 포함)


def has_batch_runs(session: Session) -> bool:
    """batch_run 테이블은 배치를 처음 실행할 때 만들어진다. 그 전에는 없을 수 있다."""
    return inspect(session.connection()).has_table(BatchRunRow.__tablename__)


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _conditions(f: BatchFilter, stale_before: datetime) -> list[ColumnElement[bool]]:
    r = BatchRunRow
    conds: list[ColumnElement[bool]] = []
    if f.job:
        conds.append(r.job == f.job)
    if f.status == "interrupted":
        conds.append(and_(r.status == "running", r.started_at < stale_before))
    elif f.status == "running":
        conds.append(and_(r.status == "running", r.started_at >= stale_before))
    elif f.status:
        conds.append(r.status == f.status)
    if f.q:
        pattern = _like(f.q.strip())
        conds.append(
            or_(
                r.error.ilike(pattern, escape="\\"),
                r.host.ilike(pattern, escape="\\"),
                r.job.ilike(pattern, escape="\\"),
            )
        )
    if f.since:
        conds.append(r.started_at >= datetime.combine(f.since, time.min, KST))
    if f.until:
        conds.append(r.started_at < datetime.combine(f.until + timedelta(days=1), time.min, KST))
    return conds


def batch_runs(
    session: Session, f: BatchFilter, stale_before: datetime, offset: int, limit: int
) -> tuple[int, Sequence[BatchRunRow]]:
    """조건에 맞는 실행 기록 수와 그중 offset 부터 limit 개 (최신순)."""
    conds = _conditions(f, stale_before)
    total = session.scalar(select(func.count()).select_from(BatchRunRow).where(*conds)) or 0
    q = (
        select(BatchRunRow)
        .where(*conds)
        .order_by(BatchRunRow.started_at.desc(), BatchRunRow.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return int(total), session.scalars(q).all()


def batch_jobs(session: Session) -> list[str]:
    """기록에 있는 배치 이름 (검색 조건 목록용)."""
    return list(session.scalars(select(BatchRunRow.job).distinct().order_by(BatchRunRow.job)))


def sync_states(session: Session) -> Sequence[SyncStateRow]:
    return session.scalars(select(SyncStateRow).order_by(SyncStateRow.job)).all()
