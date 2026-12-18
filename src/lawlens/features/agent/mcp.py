"""에이전트 도구를 MCP(Model Context Protocol)로 내보내는 엔드포인트 POST /mcp.

에이전트(claude -p)가 --mcp-config 로 이 주소에 붙어 도구를 부른다. 서버에 이미 올라간 검색 모델을
그대로 쓰려고 별도 프로세스 대신 API 서버 안에 둔다.

MCP Streamable HTTP 중 도구에 필요한 부분만 구현한다: initialize, ping, tools/list, tools/call
(요청마다 JSON 응답 하나, 서버 → 클라이언트 스트림 없음 → GET 은 405).
도구 호출은 진행 중인 실행(X-LawLens-Run 헤더)에서만 받는다. 아무나 검색(재정렬 LLM)을 부르지 못하게.
"""

import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from lawlens import __version__
from lawlens.core.database import get_session
from lawlens.features.agent.deps import get_agent_search
from lawlens.features.agent.loop import RUN_HEADER, SERVER_NAME
from lawlens.features.agent.tools import RUNS, TOOL_SPECS, AgentTools, ToolError
from lawlens.features.search.service import SearchService

log = logging.getLogger(__name__)

INSTRUCTIONS = "한국 현행 법령 조문을 검색하고 읽는 도구. 도구 결과의 [번호]로 근거를 인용한다."

router = APIRouter(include_in_schema=False)

# JSON-RPC 오류 코드
_PARSE_ERROR, _INVALID_REQUEST, _METHOD_NOT_FOUND, _INVALID_PARAMS = -32700, -32600, -32601, -32602


def _error(id_: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _text(text: str, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def handle(
    msg: dict[str, Any], run_id: str | None, session: Session, search: SearchService
) -> dict[str, Any] | None:
    """JSON-RPC 메시지 하나 → 응답 (알림이면 None)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _error(
            msg.get("id") if isinstance(msg, dict) else None, _INVALID_REQUEST, "잘못된 요청"
        )
    method, params, id_ = msg["method"], msg.get("params") or {}, msg.get("id")
    if "id" not in msg:  # 알림 (notifications/initialized 등)
        return None
    if method == "initialize":
        result: dict[str, Any] = {
            # 클라이언트가 고른 버전을 그대로 쓴다 (도구 호출 부분은 버전 간 같음)
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": INSTRUCTIONS,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOL_SPECS}
    elif method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return _error(id_, _INVALID_PARAMS, "name · arguments 가 필요합니다")
        run = RUNS.get(run_id)
        if run is None:
            result = _text(
                "진행 중인 에이전트 실행이 아닙니다 (도구는 /api/agent 실행 안에서만 씁니다).", True
            )
        else:
            try:
                result = _text(AgentTools(run, session, search).call(name, args))
            except ToolError as e:
                result = _text(str(e), True)
            except Exception:
                log.exception("에이전트 도구 실패: %s %r", name, args)
                result = _text(f"{name} 실행 중 오류가 났습니다. 다른 방법으로 시도하세요.", True)
    else:
        return _error(id_, _METHOD_NOT_FOUND, f"지원하지 않는 메서드: {method}")
    return {"jsonrpc": "2.0", "id": id_, "result": result}


@router.post("/mcp")
async def mcp(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    search: Annotated[SearchService, Depends(get_agent_search)],
) -> Response:
    try:
        body = json.loads(await request.body())
    except json.JSONDecodeError:
        return JSONResponse(_error(None, _PARSE_ERROR, "JSON 이 아닙니다"), status_code=400)
    run_id = request.headers.get(RUN_HEADER)
    # 검색 · DB 는 동기 함수라 스레드에서 돌린다 (이벤트 루프를 막지 않게)
    msgs = body if isinstance(body, list) else [body]
    out = [
        r
        for m in msgs
        if (r := await run_in_threadpool(handle, m, run_id, session, search)) is not None
    ]
    if not out:
        return Response(status_code=202)
    return JSONResponse(out if isinstance(body, list) else out[0])


@router.get("/mcp")
def mcp_stream() -> Response:
    """서버 → 클라이언트 스트림은 쓰지 않는다 (MCP 규격: 지원하지 않으면 405)."""
    return Response(status_code=405, headers={"Allow": "POST"})
