"""공통 오류 응답.

모든 오류는 같은 형식의 JSON 으로 응답한다.
    {"detail": "<사람이 읽는 메시지>", "request_id": "<X-Request-ID 와 같은 값>", ...추가 필드}

- 요청 형식 오류(422): "errors" 에 필드별 위치·메시지 (입력값은 되돌려주지 않음)
- 예상하지 못한 오류(500): 내부 메시지는 숨기고 일반 문구만. 상세는 로그(같은 request_id)에 남김
  → 500 은 api/middleware.py 가 internal_error_response() 로 만든다
    (FastAPI 의 Exception 핸들러는 미들웨어 바깥에서 실행되어 request_id 를 알 수 없기 때문)

기능 코드는 예외를 던지거나 HTTPException 만 쓰고, 오류 JSON 을 직접 만들지 않는다.
"""

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from lawlens.core.logging_setup import request_id_var

logger = logging.getLogger(__name__)

INTERNAL_ERROR_MESSAGE = "서버 내부 오류가 발생했습니다. 문제가 계속되면 request_id 를 알려 주세요."


def error_response(
    status: int, detail: str, headers: Mapping[str, str] | None = None, **extra: Any
) -> JSONResponse:
    body = {"detail": detail, "request_id": request_id_var.get(), **extra}
    return JSONResponse(status_code=status, content=body, headers=headers)


def internal_error_response() -> JSONResponse:
    return error_response(500, INTERNAL_ERROR_MESSAGE)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        # 404(없는 경로), 405(허용되지 않은 메서드), 코드에서 raise HTTPException(...) 한 경우
        return error_response(exc.status_code, str(exc.detail), headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return error_response(422, "요청 형식이 올바르지 않습니다.", errors=errors)

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        # 보통은 미들웨어에서 먼저 처리된다. 미들웨어 밖에서 난 오류를 위한 안전장치.
        logger.error("처리되지 않은 예외", exc_info=exc)
        return internal_error_response()
