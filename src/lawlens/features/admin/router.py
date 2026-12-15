"""관리자 API. 로그인 · 권한이 아직 없으므로, 서버를 외부에 열기 전에 이 라우터에 인증을 붙여야 한다."""

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from lawlens.common.timeutil import today_kst
from lawlens.core.config import get_settings
from lawlens.core.database import get_session
from lawlens.features.admin import service
from lawlens.features.admin.repository import BatchFilter

router = APIRouter(prefix="/api/admin", tags=["admin"])

Days = Annotated[int, Query(ge=1, le=31, description="오늘을 포함한 최근 일수")]
BatchStatus = Literal["running", "success", "partial", "failed", "interrupted"]


@router.get("/access")
def access(days: Days = 1) -> dict[str, Any]:
    """접속량: 요청 수, 검색 수, 응답 시간, 주소별 요청."""
    return service.access_summary(get_settings().log_dir, today_kst(), days)


@router.get("/errors")
def errors(days: Days = 7, warnings: bool = False) -> dict[str, Any]:
    """에러 로그 (API · 배치). warnings 를 켜면 경고도 함께."""
    return service.error_list(get_settings().log_dir, today_kst(), days, warnings=warnings)


@router.get("/batches")
def batches(
    session: Annotated[Session, Depends(get_session)],
    job: Annotated[
        str | None, Query(max_length=50, description="배치 이름 (예: law_daily)")
    ] = None,
    status: Annotated[BatchStatus | None, Query(description="상태")] = None,
    q: Annotated[
        str | None,
        Query(max_length=100, description="오류 내용 · 실행한 컴퓨터 · 배치 이름의 일부"),
    ] = None,
    since: Annotated[date | None, Query(description="시작일 (KST, 포함)")] = None,
    until: Annotated[date | None, Query(description="종료일 (KST, 포함)")] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """배치 실행 기록(최신순, 검색 · 페이지)과 배치별 마지막 반영일."""
    f = BatchFilter(
        job=job or None, status=status, q=(q or "").strip() or None, since=since, until=until
    )
    return service.batch_history(session, f, page, size)
