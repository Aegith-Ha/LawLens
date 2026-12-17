"""API 기능 모음. 기능 하나 = 폴더 하나. 새 기능은 폴더를 만들고 ROUTERS 에 등록한다.

agent 는 아직 라우터가 없다 (구현 전).
"""

from lawlens.features.admin.router import router as admin_router
from lawlens.features.answer.router import router as answer_router
from lawlens.features.search.router import router as search_router

ROUTERS = [
    search_router,
    answer_router,
    admin_router,
]
