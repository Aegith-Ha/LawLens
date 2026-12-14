"""로그 파일(core/logging_setup.py 가 쓴 하루 1파일, JSON 한 줄) 읽기.

<log_dir>/api/access-YYYY-MM-DD.log, <log_dir>/api/app-YYYY-MM-DD.log, <log_dir>/batch/<배치>-YYYY-MM-DD.log
이 서버의 파일만 본다. 다른 PC 에서 돌린 배치의 로그는 보이지 않는다.
"""

import json
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

# 예외 메시지에 요청 주소가 통째로 들어갈 수 있어, 화면에 내보내기 전에 인증값을 가린다
_SECRETS = [
    (re.compile(r"(?i)\b(OC|api_?key|token|password)=[^&\s'\"]+"), r"\1=***"),
    (re.compile(r"(://[^:/@\s]+):[^@\s]+@"), r"\1:***@"),
]


def mask(text: str) -> str:
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text


def _read(path: Path) -> Iterator[dict[str, Any]]:
    if not path.is_file():
        return
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue  # 쓰는 도중이거나 깨진 줄
            if isinstance(row, dict) and row.get("ts"):
                yield row


def read_access(log_dir: Path, day: date) -> Iterator[dict[str, Any]]:
    return _read(log_dir / "api" / f"access-{day.isoformat()}.log")


def read_app(log_dir: Path, day: date) -> Iterator[dict[str, Any]]:
    return _read(log_dir / "api" / f"app-{day.isoformat()}.log")


def read_batch(log_dir: Path, day: date) -> Iterator[tuple[str, dict[str, Any]]]:
    """그날의 모든 배치 로그. (배치 이름, 로그 한 줄)"""
    suffix = f"-{day.isoformat()}.log"
    for path in sorted((log_dir / "batch").glob(f"*{suffix}")):
        for row in _read(path):
            yield path.name.removesuffix(suffix), row
