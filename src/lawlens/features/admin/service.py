"""접속량 집계 · 에러 목록(로그 파일)과 배치 내역(PostgreSQL). 모두 읽기만 한다."""

import math
import re
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from lawlens.common.text import mask_secrets
from lawlens.common.timeutil import KST, now_kst
from lawlens.core.db_schema import BatchRunRow
from lawlens.features.admin import log_reader, repository

# 화면이 자동으로 부르거나 관리자가 보는 요청. 접속량에서 뺀다
_IGNORED = re.compile(
    r"^/(health|api/meta|static/|admin|api/admin|favicon\.ico|docs|openapi\.json)"
)
_ARTICLE = re.compile(r"^/api/articles/.+")
SEARCH_PATH = "/api/search"

ERROR_LEVELS = {"ERROR", "CRITICAL"}

# 이보다 오래 running 이면 강제 종료돼 끝을 기록하지 못한 것으로 본다
STALE_AFTER = timedelta(hours=24)


def _days(until: date, days: int) -> list[date]:
    return [until - timedelta(days=i) for i in range(days - 1, -1, -1)]


def percentile(values: Sequence[float], p: float) -> float | None:
    """가장 가까운 순위 방식. 값이 없으면 None."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


def access_summary(log_dir: Path, until: date, days: int) -> dict[str, Any]:
    """최근 days 일의 접속량. 하루면 시간별, 그보다 길면 날짜별로 묶는다."""
    span = _days(until, days)
    hourly = days == 1
    labels = [f"{h:02d}" for h in range(24)] if hourly else [d.isoformat() for d in span]
    buckets: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    clients: set[str] = set()
    by_path: dict[str, list[float]] = {}
    path_errors: Counter[str] = Counter()
    for day in span:
        for row in log_reader.read_access(log_dir, day):
            path = str(row.get("path") or "")
            if _IGNORED.match(path):
                continue
            path = _ARTICLE.sub("/api/articles/{id}", path)
            status = int(row.get("status") or 0)
            buckets[str(row["ts"])[11:13] if hourly else day.isoformat()] += 1
            statuses[f"{status // 100}xx"] += 1
            if row.get("client"):
                clients.add(str(row["client"]))
            by_path.setdefault(path, []).append(float(row.get("duration_ms") or 0))
            path_errors[path] += status >= 500
    paths = [
        {
            "path": p,
            "requests": len(ms),
            "errors": path_errors[p],
            "p50_ms": percentile(ms, 0.5),
            "p95_ms": percentile(ms, 0.95),
        }
        for p, ms in sorted(by_path.items(), key=lambda x: (-len(x[1]), x[0]))
    ]
    search_ms = by_path.get(SEARCH_PATH, [])
    return {
        "since": span[0],
        "until": until,
        "unit": "hour" if hourly else "day",
        "total": sum(buckets.values()),
        "searches": len(search_ms),
        "clients": len(clients),
        "errors": statuses["5xx"],
        "search_p50_ms": percentile(search_ms, 0.5),
        "search_p95_ms": percentile(search_ms, 0.95),
        "buckets": [{"label": x, "requests": buckets[x]} for x in labels],
        "paths": paths,
    }


def _entry(source: str, row: dict[str, Any], request: dict[str, Any] | None) -> dict[str, Any]:
    exc = row.get("exc")
    rid = row.get("request_id")
    return {
        "ts": row["ts"],
        "level": row.get("level"),
        "source": source,
        "logger": row.get("logger"),
        "message": mask_secrets(str(row.get("msg") or "")),
        "exception": mask_secrets(str(exc)) if exc else None,
        "request_id": None if rid == "-" else rid,
        "request": f"{request['method']} {request['path']}" if request else None,
        "status": request.get("status") if request else None,
    }


def error_list(
    log_dir: Path, until: date, days: int, warnings: bool = False, limit: int = 200
) -> dict[str, Any]:
    """API · 배치 로그의 에러를 최신순으로. request_id 가 같은 요청의 주소 · 상태를 붙인다."""
    levels = ERROR_LEVELS | {"WARNING"} if warnings else ERROR_LEVELS
    items: list[dict[str, Any]] = []
    for day in _days(until, days):
        app = [r for r in log_reader.read_app(log_dir, day) if r.get("level") in levels]
        wanted = {r.get("request_id") for r in app} - {None, "-"}
        requests = (
            {
                r["request_id"]: r
                for r in log_reader.read_access(log_dir, day)
                if r.get("request_id") in wanted
            }
            if wanted
            else {}
        )
        items += [_entry("api", r, requests.get(r.get("request_id"))) for r in app]
        items += [
            _entry(name, r, None)
            for name, r in log_reader.read_batch(log_dir, day)
            if r.get("level") in levels
        ]
    items.sort(key=lambda x: str(x["ts"]), reverse=True)
    return {"total": len(items), "items": items[:limit]}


def _kst(dt: datetime) -> datetime:
    return dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)


def batch_history(
    session: Session,
    f: repository.BatchFilter | None = None,
    page: int = 1,
    size: int = 20,
    now: datetime | None = None,
) -> dict[str, Any]:
    """배치 실행 기록(최신순, 조건 · 페이지)과 배치별 마지막 반영일."""
    now = now or now_kst()
    f = f or repository.BatchFilter()
    total = 0
    rows: Sequence[BatchRunRow] = []
    jobs: list[str] = []
    if repository.has_batch_runs(session):
        stale_before = now - STALE_AFTER
        total, rows = repository.batch_runs(session, f, stale_before, (page - 1) * size, size)
        jobs = repository.batch_jobs(session)
    items = []
    for r in rows:
        started = _kst(r.started_at)
        finished = _kst(r.finished_at) if r.finished_at else None
        stale = r.status == "running" and now - started > STALE_AFTER
        items.append(
            {
                "id": r.id,
                "job": r.job,
                "status": "interrupted" if stale else r.status,
                "started_at": started.isoformat(timespec="seconds"),
                "finished_at": finished.isoformat(timespec="seconds") if finished else None,
                "duration_s": round((finished - started).total_seconds()) if finished else None,
                "host": r.host,
                "params": r.params,
                "stats": r.stats,
                "error": r.error,
            }
        )
    states = [
        {"job": s.job, "last_success_date": s.last_success_date}
        for s in repository.sync_states(session)
    ]
    return {
        "states": states,
        "jobs": jobs,
        "total": total,
        "page": page,
        "size": size,
        "pages": max(1, math.ceil(total / size)),
        "items": items,
    }
