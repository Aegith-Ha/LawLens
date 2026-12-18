"""에이전트: 도구(SQLite) · MCP 엔드포인트 · claude -p 스트림 처리 · /api/agent."""

import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from lawlens.core.database import get_session
from lawlens.features.agent import loop
from lawlens.features.agent.deps import get_agent_search, get_agent_service
from lawlens.features.agent.loop import (
    RUN_HEADER,
    AgentError,
    AgentResult,
    AgentService,
    Step,
    build_prompt,
    step_label,
)
from lawlens.features.agent.tools import RUNS, TOOL_NAMES, AgentTools, Run, ToolError
from lawlens.features.answer.service import Turn
from lawlens.features.answer.sources import CITED, DEFINITION, SEARCH
from lawlens.features.search.hybrid import SearchMode
from lawlens.features.search.service import ArticleResult, SearchResponse
from lawlens.main import app
from tests.unit.features.search.test_related import TODAY, session  # noqa: F401 (fixture)


def _art(law_id: str, no: str, name: str, text: str) -> ArticleResult:
    return ArticleResult(
        article_id=f"{law_id}1_20200101:{no}",
        version_key=f"{law_id}1_20200101",
        law_id=law_id,
        law_name=name,
        law_type="법률",
        article_no=no,
        label=text.split(" ")[0],
        path=[],
        text=text,
        valid_from=None,
        valid_to=None,
    )


@dataclass
class FakeSearch:
    """검색 결과: 임대법 제3조 · 제4조 + DB 에 없는 조문 (빠져야 함). "민법 제536조" 는 바로 찾는다."""

    def search(self, query: str, limit: int = 10, **_: Any) -> SearchResponse:
        return SearchResponse(
            query=query,
            mode=SearchMode.HYBRID,
            results=[
                _art("L", "3", "임대법", "제3조(대항력) 제2조에 따른 임차인은 준용한다."),
                _art("Z", "1", "없는법", "제1조 없음"),
                _art("L", "4", "임대법", "제4조(보증금) 제3조에 따른 대항력을 갖춘 임차인은"),
            ],
        )

    def find_articles(
        self, query: str, kinds: list[str] | None = None
    ) -> tuple[list[ArticleResult], list[str]]:
        if "민법" in query:
            return [_art("M", "536", "민법", "제536조 쌍무계약")], []
        return [], [query]


def _tools(session: Session, max_calls: int = 12) -> AgentTools:  # noqa: F811
    return AgentTools(Run(max_calls=max_calls), session, FakeSearch(), today=TODAY)  # type: ignore[arg-type]


# ── 도구 ────────────────────────────────────────────────────────────


def test_tools_number_articles_in_order_of_appearance(session: Session) -> None:  # noqa: F811
    t = _tools(session)
    out = t.call("search_law", {"query": "보증금"})
    assert "[1] 「임대법」 제3조(대항력) (법률)\n  제2조에 따른 임차인은" in out
    assert "[2] 「임대법」 제4조(보증금) (법률)" in out and "없는법" not in out

    art = t.call("get_article", {"ref": "[2]"})
    assert art.startswith("[2] 「임대법」 제4조(보증금) (법률)\n제4조(보증금) 제3조에 따른")
    assert t.run.read == {"L:4"}

    rel = t.call("follow_references", {"ref": "1"})
    assert rel.startswith("[1] 「임대법」 제3조(대항력) (법률) 의 연결 조문")
    for title in (
        "이 조문이 인용하는 조문:",
        "정의 조항:",
        "이 조문을 인용하는 조문 (전체 3개 중):",
    ):
        assert title in rel
    keys = [s.key for s in t.run.sources]
    assert keys[:4] == ["L:3", "L:4", "L:2", "M:536"]  # 처음 나온 순서, 이미 본 조문은 그 번호
    kinds = {s.key: s.kind for s in t.run.sources}
    assert kinds["L:3"] == SEARCH and kinds["M:536"] == CITED and kinds["L:2"] == CITED
    assert "D:1" in kinds and kinds["D:1"] == "citing"

    # "법령명 제N조" 로도 부른다. 이미 본 조문이라 같은 번호
    assert t.call("get_article", {"ref": "민법 제536조"}).startswith("[4] 「민법」")
    assert t.run.calls == 4


def test_definitions_are_marked(session: Session) -> None:  # noqa: F811
    t = _tools(session)
    t.call("follow_references", {"ref": "D:1"})  # 시행령 → 인용하는 법률 조문 · 상위 법률 정의 조항
    kinds = {s.key: s.kind for s in t.run.sources}
    assert kinds == {"D:1": SEARCH, "L:3": CITED, "L:2": DEFINITION}


def test_tool_call_limit_and_errors(session: Session) -> None:  # noqa: F811
    t = _tools(session, max_calls=2)
    with pytest.raises(ToolError, match="99"):
        t.call("get_article", {"ref": "99"})
    with pytest.raises(ToolError, match="찾지 못했습니다"):
        t.call("get_article", {"ref": "없는법 제1조"})
    assert t.run.calls == 2  # 실패한 호출도 센다
    assert "호출 한도(2회)" in t.call("search_law", {"query": "q"})
    assert t.run.calls == 2

    t = _tools(session)
    with pytest.raises(ToolError, match="없는 도구"):
        t.call("delete_all", {})
    with pytest.raises(ToolError, match="입력이 잘못"):
        t.call("search_law", {"q": "x"})
    with pytest.raises(ToolError, match="법령 종류"):
        t.call("search_law", {"query": "x", "kinds": ["판례"]})


def test_register_fills_scheduled_amendment_date() -> None:
    run = Run()
    a = {"key": "L:1", "article_id": "i", "law_id": "L", "law_name": "법", "law_type": "법률"}
    a |= {"article_no": "1", "label": "제1조"}
    first = run.register(a, CITED)
    again = run.register({**a, "valid_to": date(2027, 1, 1)}, SEARCH)
    assert again is first and first.n == 1 and first.valid_to == date(2027, 1, 1)
    assert first.kind == CITED and run.by_number(2) is None


# ── MCP 엔드포인트 ───────────────────────────────────────────────────


@pytest.fixture
def mcp_client(session: Session) -> Iterator[TestClient]:  # noqa: F811
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_agent_search] = lambda: FakeSearch()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _rpc(method: str, params: dict[str, Any] | None = None, id_: int | None = 1) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if id_ is not None:
        msg["id"] = id_
    return msg


def test_mcp_protocol(mcp_client: TestClient) -> None:
    r = mcp_client.post("/mcp", json=_rpc("initialize", {"protocolVersion": "2025-11-25"}))
    init = r.json()["result"]
    assert init["protocolVersion"] == "2025-11-25" and init["serverInfo"]["name"] == "lawlens"
    assert "tools" in init["capabilities"]

    assert (
        mcp_client.post("/mcp", json=_rpc("notifications/initialized", id_=None)).status_code == 202
    )
    tools = mcp_client.post("/mcp", json=_rpc("tools/list")).json()["result"]["tools"]
    assert [t["name"] for t in tools] == TOOL_NAMES
    assert all(t["inputSchema"]["type"] == "object" for t in tools)

    err = mcp_client.post("/mcp", json=_rpc("resources/list")).json()["error"]
    assert err["code"] == -32601
    assert mcp_client.post("/mcp", content=b"{not json").status_code == 400
    assert mcp_client.get("/mcp").status_code == 405


def test_mcp_tool_call_needs_running_agent(mcp_client: TestClient) -> None:
    call = _rpc("tools/call", {"name": "search_law", "arguments": {"query": "보증금"}})
    anon = mcp_client.post("/mcp", json=call).json()["result"]
    assert anon["isError"] and "진행 중인" in anon["content"][0]["text"]

    run = Run()
    RUNS.add(run)
    try:
        h = {RUN_HEADER: run.id}
        ok = mcp_client.post("/mcp", json=call, headers=h).json()["result"]
        assert not ok["isError"] and "[1] 「임대법」 제3조" in ok["content"][0]["text"]
        bad = _rpc("tools/call", {"name": "get_article", "arguments": {"ref": "9"}}, id_=2)
        both = mcp_client.post("/mcp", json=[bad, _rpc("ping", id_=3)], headers=h).json()
        assert both[0]["result"]["isError"] and both[1] == {"jsonrpc": "2.0", "id": 3, "result": {}}
    finally:
        RUNS.remove(run.id)


# ── claude -p 스트림 처리 (가짜 CLI) ──────────────────────────────────


def _fake_cli(lines: list[dict[str, Any]], sleep: float = 0) -> list[str]:
    script = (
        "import json, sys, time\n"
        "sys.stdin.read()\n"
        f"time.sleep({sleep})\n"
        f"for ev in json.loads({json.dumps(lines)!r}):\n"
        "    print(json.dumps(ev), flush=True)\n"
    )
    return [sys.executable, "-c", script]


INIT = {
    "type": "system",
    "subtype": "init",
    "mcp_servers": [{"name": "lawlens", "status": "connected"}],
}


def _tool_use(name: str, args: dict[str, Any]) -> dict[str, Any]:
    block = {"type": "tool_use", "name": name, "input": args}
    return {
        "type": "assistant",
        "message": {"content": [{"type": "text", "text": "찾아보자"}, block]},
    }


class FakeCLIAgent(AgentService):
    def __init__(self, lines: list[dict[str, Any]], sleep: float = 0, timeout: int = 30) -> None:
        super().__init__(timeout=timeout)
        self.lines, self.sleep = lines, sleep

    def command(self, mcp_config: Any) -> list[str]:
        cfg = json.loads(mcp_config.read_text())["mcpServers"]["lawlens"]
        assert cfg["url"] == "http://127.0.0.1:9/mcp" and cfg["headers"][RUN_HEADER]
        return _fake_cli(self.lines, self.sleep)


@pytest.fixture(autouse=True)
def _no_login_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(loop, "check_subscription_login", lambda: None)


def _prefilled(monkeypatch: pytest.MonkeyPatch) -> Run:
    """가짜 CLI 는 도구를 부르지 못하므로, 도구로 본 조문 두 개를 미리 넣어 둔다."""
    run = Run()
    for no in ("3", "4"):
        a = {"key": f"L:{no}", "article_id": f"i{no}", "law_id": "L", "law_name": "임대법"}
        run.register(a | {"law_type": "법률", "article_no": no, "label": f"제{no}조"}, SEARCH)
    run.read.add("L:4")
    monkeypatch.setattr(loop, "Run", lambda max_calls: run)
    return run


def test_run_streams_steps_and_checks_citations(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _prefilled(monkeypatch)
    lines = [
        INIT,
        _tool_use("mcp__lawlens__search_law", {"query": "보증금"}),
        _tool_use("mcp__lawlens__get_article", {"ref": "2"}),
        _tool_use("Bash", {"command": "ls"}),  # lawlens 도구가 아니면 단계로 보이지 않는다
        {"type": "result", "subtype": "success", "result": "결론 [2]. 또 [1, 7].", "num_turns": 3},
    ]
    events = list(FakeCLIAgent(lines).run("보증금?", [], "http://127.0.0.1:9/mcp"))

    assert [e["label"] for e in events[:-1]] == ["검색: 보증금", "조문 읽기: 임대법 제4조"]
    done = events[-1]
    assert done["type"] == "done"
    r: AgentResult = done["result"]
    assert r.answer == "결론 [2]. 또 [1]." and r.invalid_citations == [7] and r.found
    assert [c.key for c in r.citations] == ["L:4", "L:3"]
    assert [s.key for s in r.sources] == ["L:3", "L:4"] and r.seen == 2
    assert r.turns == 3 and [s.tool for s in r.steps] == ["search_law", "get_article"]
    assert RUNS.get(run.id) is None  # 끝나면 실행을 지운다


def test_run_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "http://127.0.0.1:9/mcp"
    no_mcp = {
        "type": "system",
        "subtype": "init",
        "mcp_servers": [{"name": "lawlens", "status": "failed"}],
    }
    with pytest.raises(AgentError, match="도구 서버"):
        list(FakeCLIAgent([no_mcp]).run("q", [], url))
    with pytest.raises(AgentError, match="error_max_turns"):
        list(
            FakeCLIAgent([INIT, {"type": "result", "subtype": "error_max_turns"}]).run("q", [], url)
        )
    with pytest.raises(AgentError, match="답을 내지 못했습니다"):
        list(FakeCLIAgent([INIT]).run("q", [], url))
    with pytest.raises(AgentError, match="제한 시간"):
        list(FakeCLIAgent([INIT], sleep=5, timeout=1).run("q", [], url))
    with pytest.raises(AgentError, match="주소"):
        list(AgentService().run("q", [], None))


def test_step_label_and_prompt() -> None:
    run = Run()
    a = {"key": "L:1", "article_id": "i", "law_id": "L", "law_name": "민법", "law_type": "법률"}
    run.register(a | {"article_no": "750", "label": "제750조(불법행위)"}, SEARCH)
    assert step_label("search_law", {"query": "q", "kinds": ["법률"]}, run) == "검색: q (법률)"
    assert (
        step_label("follow_references", {"ref": "[1]"}, run)
        == "연결 조문 따라가기: 민법 제750조(불법행위)"
    )
    assert step_label("get_article", {"ref": "형법 제1조"}, run) == "조문 읽기: 형법 제1조"
    assert build_prompt("q", []) == "질문: q"
    hist = build_prompt("그럼요?", [Turn("user", "처음"), Turn("assistant", "답 [1].")])
    assert (
        hist.startswith("이전 대화") and "도우미: 답 ." in hist and hist.endswith("질문: 그럼요?")
    )


def test_command_allows_only_lawlens_tools(tmp_path: Any) -> None:
    cmd = AgentService(model="opus", effort="medium").command(tmp_path / "m.json")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--allowedTools") + 1].split(",") == [
        f"mcp__lawlens__{t}" for t in TOOL_NAMES
    ]
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--model") + 1] == "opus"


# ── /api/agent ─────────────────────────────────────────────────────


class FakeAgent:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.calls: list[tuple[str, list[Turn], str | None]] = []

    def run(
        self, question: str, history: list[Turn], mcp_url: str | None = None
    ) -> Iterator[dict[str, Any]]:
        self.calls.append((question, history, mcp_url))
        yield {"type": "step", "n": 1, "tool": "search_law", "label": "검색: q"}
        if self.fail:
            raise self.fail
        r = AgentResult(question=question, answer="답", found=False)
        r.steps = [Step("search_law", {"query": "q"}, "검색: q")]
        yield {"type": "done", "result": r}


def test_agent_api_streams_ndjson() -> None:
    fake = FakeAgent()
    app.dependency_overrides[get_agent_service] = lambda: fake
    try:
        client = TestClient(app)
        msgs = [
            {"role": "user", "content": "처음"},
            {"role": "assistant", "content": "답", "keys": ["L:1"]},
            {"role": "user", "content": " 그럼요? "},
        ]
        r = client.post("/api/agent", json={"messages": msgs})
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
        lines = [json.loads(x) for x in r.text.splitlines()]
        assert [x["type"] for x in lines] == ["step", "done"]
        assert lines[1]["result"]["steps"][0]["label"] == "검색: q"
        question, history, url = fake.calls[0]
        assert question == "그럼요?" and history[1].keys == ["L:1"]
        assert url is not None and url.startswith("http://127.0.0.1:") and url.endswith("/mcp")

        app.dependency_overrides[get_agent_service] = lambda: FakeAgent(AgentError("시간 초과"))
        lines = [
            json.loads(x)
            for x in client.post("/api/agent", json={"messages": msgs}).text.splitlines()
        ]
        assert lines[-1] == {"type": "error", "detail": "시간 초과"}

        app.dependency_overrides[get_agent_service] = lambda: FakeAgent(RuntimeError("boom"))
        last = client.post("/api/agent", json={"messages": msgs}).text.splitlines()[-1]
        assert json.loads(last)["type"] == "error" and "boom" not in last

        assert client.post("/api/agent", json={"messages": []}).status_code == 422
    finally:
        app.dependency_overrides.clear()
