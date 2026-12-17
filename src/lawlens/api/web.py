"""웹 화면. 빌드 없이 api/static/ 의 파일을 그대로 내보낸다.

/ = 검색 화면(index.html), /chat = 대화 화면(chat.html), /admin = 관리자 화면(admin.html).
화면들이 같이 쓰는 것은 common.css · common.js.
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

STATIC_DIR = Path(__file__).parent / "static"
SHARED = {"common.css", "common.js"}

router = APIRouter(include_in_schema=False)


def _file(name: str) -> FileResponse:
    # 파일을 고치면 새로고침만으로 보이도록 브라우저가 매번 바뀌었는지 확인하게 한다
    return FileResponse(STATIC_DIR / name, headers={"Cache-Control": "no-cache"})


@router.get("/")
def index() -> FileResponse:
    return _file("index.html")


@router.get("/chat")
def chat() -> FileResponse:
    return _file("chat.html")


@router.get("/admin")
def admin() -> FileResponse:
    return _file("admin.html")


@router.get("/static/{name}")
def shared(name: str) -> FileResponse:
    if name not in SHARED:
        raise HTTPException(404, "파일을 찾을 수 없습니다")
    return _file(name)
