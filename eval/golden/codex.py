"""Codex CLI (`codex exec`) 를 JSON 응답 함수처럼 쓴다. 로그인한 ChatGPT 계정의 사용량을 쓴다.

도구를 쓰지 않도록 빈 임시 폴더에서 읽기 전용 샌드박스로 실행하고, 응답은 JSON 스키마로 고정한다.
계정 정보(~/.codex)는 codex 가 직접 읽는다. 이 모듈은 읽지 않는다.

OpenAI API 키로 과금되지 않게 두 겹으로 막는다 (claude_code.py 와 같은 방식).
- 실행할 때 환경 변수에서 OpenAI · Codex API 키와 접속 주소 설정을 뺀다.
- 처음 부를 때 `codex login status` 가 ChatGPT 계정 로그인인지 확인하고, 아니면 멈춘다.
"""

import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

# 이 변수가 있으면 codex 가 ChatGPT 구독 대신 API 키로 과금할 수 있다
_BLOCKED_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID",
                "OPENAI_PROJECT_ID")  # fmt: skip
_checked = False
_lock = threading.Lock()


def clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _BLOCKED_ENV}


def check_chatgpt_login() -> None:
    """codex 가 ChatGPT 계정으로 로그인돼 있는지 확인한다. 아니면 RuntimeError."""
    global _checked
    with _lock:
        if _checked:
            return
        r = subprocess.run(
            ["codex", "login", "status"], capture_output=True, text=True, env=clean_env(),
            timeout=60,
        )  # fmt: skip
        status = (r.stdout + r.stderr).strip()
        if r.returncode != 0 or "ChatGPT" not in status:
            raise RuntimeError(
                f"codex 가 ChatGPT 계정 로그인이 아닙니다 ({status[-200:]!r})."
                " API 키로 과금되지 않게 멈춥니다. `codex login` 으로 ChatGPT 계정에 로그인하세요."
            )
        _checked = True


def run_json(
    text: str,
    schema: dict[str, Any],
    model: str | None = None,
    timeout: int = 900,
    log: Path | None = None,
) -> Any:
    """text 를 프롬프트로 보내고, schema 에 맞는 JSON 응답을 파싱해 돌려준다."""
    check_chatgpt_login()
    with tempfile.TemporaryDirectory() as tmp:
        schema_path, out = Path(tmp, "schema.json"), Path(tmp, "out.json")
        schema_path.write_text(json.dumps(schema), "utf-8")
        cmd = ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only",
               "-C", tmp, "--output-schema", str(schema_path), "-o", str(out),
               "--color", "never"]  # fmt: skip
        if model:
            cmd += ["-m", model]
        r = subprocess.run(
            [*cmd, "-"], input=text, capture_output=True, text=True, timeout=timeout,
            env=clean_env(),
        )  # fmt: skip
        if log:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(r.stdout + "\n--- stderr ---\n" + r.stderr)
        if r.returncode != 0 or not out.exists():
            raise RuntimeError(f"codex 종료 코드 {r.returncode}: {r.stderr[-500:]}")
        return json.loads(out.read_text("utf-8"))
