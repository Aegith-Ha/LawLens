"""API 기능 모음. 기능 하나 = 폴더 하나. 새 기능은 폴더를 만들고 ROUTERS 에 등록한다.

agent 는 /api/agent 와 에이전트가 쓰는 도구 서버 /mcp 두 라우터를 둔다.
"""

from lawlens.features.admin.router import router as admin_router
from lawlens.features.agent.mcp import router as agent_mcp_router
from lawlens.features.agent.router import router as agent_router
from lawlens.features.answer.router import router as answer_router
from lawlens.features.search.router import router as search_router

ROUTERS = [
    search_router,
    answer_router,
    agent_router,
    agent_mcp_router,
    admin_router,
]
