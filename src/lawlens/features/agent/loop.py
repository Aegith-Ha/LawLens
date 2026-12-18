"""에이전트 루프: Claude Code CLI(claude -p, 구독)가 lawlens 도구(MCP)를 여러 번 부르며 조사하고 답한다.

API 키를 쓰지 않으려고 도구 호출 반복은 Claude Code 에 맡긴다.
- 도구: 이 서버의 POST /mcp (mcp.py). 실행 id 를 헤더로 붙여 도구 결과의 [번호]를 실행마다 따로 매긴다.
- 내장 도구(Bash · 파일 등)는 끄고(--tools ""), lawlens 도구만 허용한다. 빈 임시 폴더에서 실행한다.
- 진행 상황: --output-format stream-json 의 도구 호출을 단계(step) 이벤트로 바로 내보낸다.
- 한도: 도구 호출 max_calls 번 (넘으면 도구가 마무리하라고 답함), 전체 timeout 초 (넘으면 프로세스 종료).
- 답변의 [n] 은 답변 기능의 인용 검증(check_citations)으로 확인한다.
"""

import json
import logging
import subprocess
import tempfile
import threading
import time
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from lawlens.core.claude_code import check_subscription_login, clean_env
from lawlens.features.agent.prompts import load_prompt
from lawlens.features.agent.tools import RUNS, TOOL_NAMES, Run
from lawlens.features.answer.service import NOT_FOUND, NOTICE, Turn, check_citations, format_history
from lawlens.features.answer.sources import Source

log = logging.getLogger(__name__)

SYSTEM = load_prompt("agent")
SERVER_NAME = "lawlens"
RUN_HEADER = "X-LawLens-Run"
TOOL_PREFIX = f"mcp__{SERVER_NAME}__"


class AgentError(RuntimeError):
    """에이전트가 답을 내지 못함 (CLI 실패, 도구 서버 연결 실패, 시간 초과 등)."""


@dataclass
class Step:
    tool: str
    input: dict[str, Any]
    label: str  # 화면 표시용 ("검색: …")


@dataclass
class AgentResult:
    question: str
    answer: str
    found: bool
    citations: list[Source] = field(default_factory=list)  # 답변이 인용한 조문 (처음 나온 순서)
    sources: list[Source] = field(default_factory=list)  # 전체를 읽었거나 인용한 조문 (번호 순)
    seen: int = 0  # 도구 결과에 나온 조문 수
    invalid_citations: list[int] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    tool_calls: int = 0
    turns: int = 0  # 모델 응답 횟수
    model: str = ""
    took_ms: int = 0
    notice: str = NOTICE


def step_label(tool: str, args: dict[str, Any], run: Run) -> str:
    ref = str(args.get("ref", "")).strip().strip("[]")
    if ref.isdigit() and (s := run.by_number(int(ref))) is not None:
        ref = f"{s.law_name} {s.label}"
    if tool == "search_law":
        kinds = f" ({', '.join(args['kinds'])})" if args.get("kinds") else ""
        return f"검색: {args.get('query', '')}{kinds}"
    if tool == "get_article":
        return f"조문 읽기: {ref}"
    if tool == "follow_references":
        return f"연결 조문 따라가기: {ref}"
    return tool


def build_prompt(question: str, history: list[Turn]) -> str:
    if not history:
        return f"질문: {question}"
    return f"이전 대화 (맥락 참고용, 근거 아님):\n{format_history(history)}\n\n질문: {question}"


def finish(question: str, text: str, run: Run) -> AgentResult:
    """최종 답변 → 인용 검증 · 근거 목록."""
    answer, used, invalid = check_citations(text, len(run.sources))
    cited = [run.sources[n - 1] for n in used]
    keep = {s.key for s in cited} | run.read
    return AgentResult(
        question=question,
        answer=answer or NOT_FOUND,
        found=bool(used),
        citations=cited,
        sources=[s for s in run.sources if s.key in keep],
        seen=len(run.sources),
        invalid_citations=invalid,
        tool_calls=run.calls,
    )


class AgentService:
    def __init__(
        self,
        model: str = "sonnet",
        effort: str = "low",
        max_calls: int = 12,
        timeout: int = 240,
        mcp_url: str | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_calls = max_calls
        self.timeout = timeout
        self.mcp_url = mcp_url

    def command(self, mcp_config: Path) -> list[str]:
        return [
            "claude", "-p", "--output-format", "stream-json", "--verbose",
            "--tools", "",  # 내장 도구(Bash · 파일 · 웹) 끔
            "--strict-mcp-config", "--mcp-config", str(mcp_config),
            "--allowedTools", ",".join(TOOL_PREFIX + t for t in TOOL_NAMES),
            "--no-session-persistence",
            "--system-prompt", SYSTEM,
            "--model", self.model,
            "--effort", self.effort,
        ]  # fmt: skip

    def run(
        self, question: str, history: list[Turn], mcp_url: str | None = None
    ) -> Iterator[dict[str, Any]]:
        """이벤트를 차례로 낸다: {"type": "step", ...} 여러 번 → {"type": "done", "result": AgentResult}.

        실패하면 AgentError. 소비자가 중간에 멈추면(연결 끊김) CLI 프로세스를 끝낸다.
        """
        url = self.mcp_url or mcp_url
        if not url:
            raise AgentError("도구 서버(MCP) 주소가 없습니다 (AGENT_MCP_URL)")
        started = time.perf_counter()
        run = Run(max_calls=self.max_calls)
        RUNS.add(run)
        steps: list[Step] = []
        try:
            check_subscription_login()
            with tempfile.TemporaryDirectory() as tmp:
                cfg = Path(tmp) / "mcp.json"
                server = {"type": "http", "url": url, "headers": {RUN_HEADER: run.id}}
                cfg.write_text(json.dumps({"mcpServers": {SERVER_NAME: server}}))
                err_path = Path(tmp) / "stderr.txt"
                with err_path.open("w") as err:
                    result = yield from self._stream(cfg, tmp, err, question, history, run, steps)
                stderr = err_path.read_text()[-500:]
            if result is None:
                raise AgentError(f"에이전트가 답을 내지 못했습니다. {stderr}".strip())
            if result.get("is_error") or result.get("subtype") != "success":
                why = result.get("api_error_status") or result.get("subtype") or ""
                raise AgentError(f"에이전트 실패: {why} {str(result.get('result', ''))[:200]}")
            out = finish(question, str(result.get("result") or ""), run)
            out.steps = steps
            out.turns = int(result.get("num_turns") or 0)
            out.model = f"claude-code:{self.model}"
            out.took_ms = round((time.perf_counter() - started) * 1000)
            log.info(
                "에이전트 완료: 도구 %d회, 응답 %d회, %.1f초, 인용 %d",
                out.tool_calls, out.turns, out.took_ms / 1000, len(out.citations),
            )  # fmt: skip
            yield {"type": "done", "result": out}
        finally:
            RUNS.remove(run.id)

    def _stream(
        self,
        cfg: Path,
        cwd: str,
        err: Any,
        question: str,
        history: list[Turn],
        run: Run,
        steps: list[Step],
    ) -> Generator[dict[str, Any], None, dict[str, Any] | None]:
        """claude -p 를 띄워 stream-json 을 읽는다. 단계 이벤트를 내고, 마지막 result 이벤트를 돌려준다."""
        proc = subprocess.Popen(
            self.command(cfg),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
            cwd=cwd,
            env=clean_env(),
        )
        timed_out = threading.Event()

        def kill() -> None:
            timed_out.set()
            proc.kill()

        timer = threading.Timer(self.timeout, kill)
        timer.start()
        result: dict[str, Any] | None = None
        try:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(build_prompt(question, history))
            proc.stdin.close()
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = ev.get("type")
                if kind == "system" and ev.get("subtype") == "init":
                    servers = {s.get("name"): s.get("status") for s in ev.get("mcp_servers") or []}
                    if servers.get(SERVER_NAME) != "connected":
                        raise AgentError(
                            f"도구 서버(MCP)에 연결하지 못했습니다: {servers.get(SERVER_NAME)}"
                        )
                elif kind == "assistant":
                    for block in (ev.get("message") or {}).get("content") or []:
                        name = str(block.get("name", ""))
                        if block.get("type") != "tool_use" or not name.startswith(TOOL_PREFIX):
                            continue
                        tool, args = name.removeprefix(TOOL_PREFIX), block.get("input") or {}
                        step = Step(tool, args, step_label(tool, args, run))
                        steps.append(step)
                        yield {"type": "step", "n": len(steps), "tool": tool, "label": step.label}
                elif kind == "result":
                    result = ev
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if timed_out.is_set():
            raise AgentError(f"제한 시간({self.timeout}초) 안에 답하지 못했습니다")
        return result
