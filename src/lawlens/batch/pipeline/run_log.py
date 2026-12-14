"""배치 실행 기록 (batch_run 테이블). 관리자 화면의 배치 내역이 이 기록을 보여 준다.

    with record_run(get_sessionmaker(), "law_daily", {"since": "2026-12-01"}) as run:
        run.stats = stats            # dataclass. 처리하면서 값이 늘어나는 객체를 먼저 넘겨 두면
        sync.daily(..., stats=stats)  # 중간에 실패해도 그때까지의 건수가 남는다

배치의 세션과 따로 커밋하므로, 배치가 실패해 되돌려져도 기록은 남는다.
kill -9 나 전원 차단처럼 정리할 틈 없이 끝나면 running 으로 남는다.
"""

import logging
import socket
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from lawlens.common.text import mask_secrets
from lawlens.common.timeutil import now_kst
from lawlens.core.db_schema import BatchRunRow

log = logging.getLogger(__name__)

_MAX_ERROR = 2000


@dataclass
class Run:
    params: dict[str, Any] = field(default_factory=dict)
    stats: Any = None  # dataclass 인스턴스. failed 필드가 있고 0 보다 크면 "일부 실패"


def _finish(maker: sessionmaker[Session], run_id: int, run: Run, error: str | None) -> None:
    stats = asdict(run.stats) if run.stats is not None else {}
    with maker() as s:
        row = s.get_one(BatchRunRow, run_id)
        row.finished_at = now_kst()
        row.status = "failed" if error else "partial" if stats.get("failed") else "success"
        row.params = dict(run.params)
        row.stats = stats
        row.error = error
        s.commit()


@contextmanager
def record_run(
    maker: sessionmaker[Session], job: str, params: Mapping[str, Any] | None = None
) -> Iterator[Run]:
    """실행을 running 으로 남기고, 끝나면 결과를 채운다. 예외는 로그에 남기고 그대로 다시 던진다."""
    run = Run(params={k: v for k, v in (params or {}).items() if v not in (None, False)})
    with maker() as s:
        row = BatchRunRow(
            job=job,
            status="running",
            started_at=now_kst(),
            host=socket.gethostname(),
            params=dict(run.params),
            stats={},
        )
        s.add(row)
        s.commit()
        run_id = row.id
    try:
        yield run
    except BaseException as e:  # Ctrl+C 로 멈춘 것도 기록한다
        log.exception("배치 %s 실패", job)
        error = mask_secrets(f"{type(e).__name__}: {e}")[:_MAX_ERROR]
        try:
            _finish(maker, run_id, run, error)
        except Exception:  # DB 가 끊겨 실패한 경우. 원래 예외를 가리지 않는다
            log.exception("배치 %s 의 실패를 기록하지 못했습니다", job)
        raise
    _finish(maker, run_id, run, None)
