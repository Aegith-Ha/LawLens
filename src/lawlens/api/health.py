"""헬스체크. 검색 모델(bge-m3) 준비 상태도 함께 알려 준다."""

from fastapi import APIRouter

from lawlens import __version__

router = APIRouter(tags=["health"])

# main.py 의 시작 작업(warm-up)이 갱신한다. loading → ready | error
model_state = {"status": "loading", "error": ""}


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__, "model": model_state["status"]}
