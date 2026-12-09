"""Claude Code CLI (`claude -p`) 를 JSON 응답 함수처럼 쓴다. 로그인한 Claude 구독(claude.ai) 사용량을 쓴다.

codex.py 와 같은 역할이다. Anthropic API 키로 과금되지 않게 두 겹으로 막는다.

- 실행할 때 환경 변수에서 Anthropic API 키 · 토큰 · 다른 제공사 설정을 뺀다
  (.env 의 ANTHROPIC_API_KEY 는 pydantic 설정으로만 읽고 os.environ 에 넣지 않지만, 셸에 있을 수도 있다).
- 처음 부를 때 `claude auth status` 로 인증 방식이 claude.ai 구독 로그인인지 확인하고, 아니면 멈춘다.

도구를 쓰지 않도록 내장 도구를 끄고(--tools ""), MCP 서버를 막고, 빈 임시 폴더에서 실행한다.
응답은 --json-schema 로 고정하고 structured_output 을 돌려준다. 세션 기록은 남기지 않는다.
계정 정보(~/.claude)는 claude 가 직접 읽는다. 이 모듈은 읽지 않는다.
"""

import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

# 이 변수가 있으면 claude 가 구독 대신 API 키 · 다른 제공사로 과금할 수 있다
_BLOCKED_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_PROFILE",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_FEDERATION_RULE_ID",
    "ANTHROPIC_IDENTITY_TOKEN",
    "ANTHROPIC_IDENTITY_TOKEN_FILE",
)
_checked = False
_lock = threading.Lock()


def clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _BLOCKED_ENV}


def check_subscription_login() -> None:
    """claude 가 claude.ai 구독 로그인으로 인증돼 있는지 확인한다. 아니면 RuntimeError."""
    global _checked
    with _lock:
        if _checked:
            return
        r = subprocess.run(
            ["claude", "auth", "status"],
            capture_output=True,
            text=True,
            env=clean_env(),
            timeout=60,
        )
        try:
            st = json.loads(r.stdout)
        except json.JSONDecodeError as e:
            raise RuntimeError(
                f"claude auth status 결과를 읽지 못했습니다: {r.stderr[-300:]}"
            ) from e
        if not st.get("loggedIn") or st.get("authMethod") != "claude.ai":
            raise RuntimeError(
                f"claude 가 구독 로그인이 아닙니다 (authMethod={st.get('authMethod')!r}). "
                "API 키 과금을 막으려고 멈춥니다. `claude` 를 실행해 /login 으로 claude.ai 계정에 로그인하세요."
            )
        _checked = True


def run_json(
    text: str,
    schema: dict[str, Any],
    model: str | None = None,
    timeout: int = 900,
    log: Path | None = None,
) -> Any:
    """text 를 프롬프트로 보내고, schema 에 맞는 JSON 응답(structured_output)을 돌려준다."""
    check_subscription_login()
    cmd = ["claude", "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
           "--no-session-persistence", "--json-schema", json.dumps(schema)]  # fmt: skip
    if model:
        cmd += ["--model", model]
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(
            cmd,
            input=text,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=tmp,
            env=clean_env(),
        )
    if log:
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"claude 종료 코드 {r.returncode}: {r.stderr[-500:]}") from e
    if r.returncode != 0 or out.get("is_error") or out.get("structured_output") is None:
        why = out.get("api_error_status") or out.get("subtype") or out.get("result", "")[:300]
        raise RuntimeError(f"claude 실패 (종료 코드 {r.returncode}): {why}")
    return out["structured_output"]
