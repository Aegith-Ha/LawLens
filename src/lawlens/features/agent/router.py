"""에이전트 API. 진행 상황을 한 줄에 JSON 하나씩(NDJSON) 흘려 보낸다."""

import json
import logging
from collections.abc import Iterator
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from lawlens.features.agent.deps import get_agent_service
from lawlens.features.agent.loop import AgentError, AgentService
from lawlens.features.answer.schemas import ChatRequest
from lawlens.features.answer.service import Turn

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["agent"])


def _line(ev: dict[str, Any]) -> str:
    return json.dumps(ev, ensure_ascii=False, default=str) + "\n"


def events(
    service: AgentService, question: str, history: list[Turn], mcp_url: str
) -> Iterator[str]:
    try:
        for ev in service.run(question, history, mcp_url):
            if ev["type"] == "done":
                ev = {"type": "done", "result": asdict(ev["result"])}
            yield _line(ev)
    except AgentError as e:
        yield _line({"type": "error", "detail": str(e)})
    except Exception:
        log.exception("에이전트 실패: %r", question)
        yield _line(
            {
                "type": "error",
                "detail": "에이전트 실행 중 오류가 났습니다. 잠시 뒤 다시 시도하세요.",
            }
        )


@router.post("/agent")
def agent(
    req: ChatRequest,
    request: Request,
    service: Annotated[AgentService, Depends(get_agent_service)],
) -> StreamingResponse:
    """에이전트 답변 (대화 형식은 /api/chat 과 같음). 응답은 NDJSON 스트림:

    {"type": "step", "n": 1, "tool": "search_law", "label": "검색: …"}  도구를 부를 때마다
    {"type": "done", "result": {answer, found, citations, sources, steps, …}}  마지막
    {"type": "error", "detail": "…"}  실패하면 (done 대신)

    LLM: Claude Code CLI (구독). 도구 호출마다 검색 설정의 재정렬 LLM 이 더해진다. 도구 2~5번이면 보통 10~30초.
    """
    *history, last = req.messages
    turns = [Turn(m.role, m.content, m.keys) for m in history]
    # 도구 서버는 이 서버 자신. claude 는 같은 PC 에서 돌므로 실제로 받은 포트로 붙는다
    port = (request.scope.get("server") or ("", 8000))[1] or 8000
    mcp_url = f"http://127.0.0.1:{port}/mcp"
    return StreamingResponse(
        events(service, last.content.strip(), turns, mcp_url),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
