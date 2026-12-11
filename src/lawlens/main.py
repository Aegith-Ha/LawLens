"""FastAPI 앱.  실행: uv run uvicorn lawlens.main:app

http://localhost:8000/        검색 화면
http://localhost:8000/docs    API 문서

앱 생성과 라우터 등록만 한다. 기능은 features/ 에, HTTP 공통은 api/ 에 있다.
"""

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from lawlens import __version__
from lawlens.api.errors import register_exception_handlers
from lawlens.api.health import model_state
from lawlens.api.health import router as health_router
from lawlens.api.middleware import register_middleware
from lawlens.api.web import router as web_router
from lawlens.core.logging_setup import setup_logging
from lawlens.features import ROUTERS
from lawlens.features.search.deps import get_search_service

log = logging.getLogger(__name__)


def _warm_up() -> None:
    """bge-m3 로딩(수십 초)을 서버 시작 직후 백그라운드에서 끝내 둔다."""
    try:
        get_search_service().searcher  # noqa: B018 - 지연 생성 트리거
        model_state["status"] = "ready"
    except Exception as e:  # 검색 요청 때 다시 시도된다
        log.exception("검색 모델 로딩 실패")
        model_state.update(status="error", error=str(e))


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging("api")  # 서버 시작 시 한 번
    threading.Thread(target=_warm_up, name="warm-up", daemon=True).start()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="LawLens", version=__version__, lifespan=lifespan)
    register_exception_handlers(app)
    register_middleware(app)
    app.include_router(web_router)
    app.include_router(health_router)
    for router in ROUTERS:
        app.include_router(router)
    return app


app = create_app()
