"""요청 로깅 미들웨어.

요청마다 request_id 를 정해(X-Request-ID 헤더가 있으면 재사용) 모든 로그에 붙이고,
응답 헤더 X-Request-ID 로 돌려주며, access 로그에 1줄을 남긴다.
예상하지 못한 예외는 여기서 로그를 남기고 공통 500 응답(api/errors.py)으로 바꾼다.
요청·응답 본문은 기록하지 않는다(민감정보).
"""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

from lawlens.api.errors import internal_error_response
from lawlens.core.logging_setup import ACCESS_LOGGER, request_id_var

access_log = logging.getLogger(ACCESS_LOGGER)
logger = logging.getLogger(__name__)

_VALID_RID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def register_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_logging(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get("X-Request-ID", "")
        rid = incoming if _VALID_RID.match(incoming) else uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        start = time.perf_counter()
        status = 500
        try:
            try:
                response = await call_next(request)
            except Exception:
                logger.exception("처리되지 않은 예외")
                response = internal_error_response()
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            access_log.info(
                "%s %s %s",
                request.method,
                request.url.path,
                status,
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "query": request.url.query or None,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - start) * 1000, 1),
                    "client": request.client.host if request.client else None,
                },
            )
            request_id_var.reset(token)
