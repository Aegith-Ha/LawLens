"""Claude Code CLI 연결: API 키로 과금되지 않게 막는지 (실제 claude 는 부르지 않는다)."""

import json
from types import SimpleNamespace
from typing import Any

import pytest

from lawlens.core import claude_code as C


class FakeRun:
    def __init__(self, auth: dict[str, Any], reply: dict[str, Any]) -> None:
        self.auth, self.reply = auth, reply
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, cmd: list[str], **kw: Any) -> Any:
        self.calls.append((cmd, kw["env"]))
        out = self.auth if cmd[:3] == ["claude", "auth", "status"] else self.reply
        return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C, "_checked", False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok")


def test_runs_with_subscription_and_strips_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRun({"loggedIn": True, "authMethod": "claude.ai"}, {"structured_output": {"a": 1}})
    monkeypatch.setattr(C.subprocess, "run", fake)
    assert C.run_json("질문", {"type": "object"}, model="opus") == {"a": 1}
    for _cmd, env in fake.calls:
        assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env
    cmd = fake.calls[-1][0]
    assert cmd[:2] == ["claude", "-p"] and "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--tools") + 1] == "" and cmd[cmd.index("--model") + 1] == "opus"


@pytest.mark.parametrize("method", ["api_key", "console", None])
def test_refuses_when_not_subscription_login(monkeypatch: pytest.MonkeyPatch, method: Any) -> None:
    fake = FakeRun({"loggedIn": True, "authMethod": method}, {"structured_output": {}})
    monkeypatch.setattr(C.subprocess, "run", fake)
    with pytest.raises(RuntimeError, match="구독 로그인이 아닙니다"):
        C.run_json("질문", {"type": "object"})
    assert all(c[0][:2] != ["claude", "-p"] for c in fake.calls)  # 생성 호출은 하지 않는다


def test_error_reply_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRun(
        {"loggedIn": True, "authMethod": "claude.ai"},
        {"is_error": True, "subtype": "error_max_turns"},
    )
    monkeypatch.setattr(C.subprocess, "run", fake)
    with pytest.raises(RuntimeError, match="error_max_turns"):
        C.run_json("질문", {"type": "object"})


def test_llm_uses_given_system_prompt_and_low_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    reply = {"result": "2,1", "usage": {"input_tokens": 10, "output_tokens": 3},
             "modelUsage": {"claude-sonnet-5-5": {}}}  # fmt: skip
    fake = FakeRun({"loggedIn": True, "authMethod": "claude.ai"}, reply)
    monkeypatch.setattr(C.subprocess, "run", fake)
    llm = C.ClaudeCodeLLM("sonnet")
    assert llm.model == "claude-code:sonnet"
    assert llm.complete("시스템", "질문", reasoning_effort="none") == "2,1"
    cmd, env = fake.calls[-1]
    assert "ANTHROPIC_API_KEY" not in env
    assert cmd[cmd.index("--system-prompt") + 1] == "시스템"
    assert cmd[cmd.index("--effort") + 1] == "low" and cmd[cmd.index("--model") + 1] == "sonnet"
    assert (llm.calls, llm.input_tokens, llm.output_tokens) == (1, 10, 3)
    assert llm.models == {"claude-sonnet-5-5"}
