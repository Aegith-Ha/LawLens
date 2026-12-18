"""에이전트 기능의 LLM 프롬프트 (*.md). 파일 내용을 글자 하나까지 그대로 LLM 에 보낸다."""

from functools import cache
from pathlib import Path

_DIR = Path(__file__).parent


@cache
def load_prompt(name: str) -> str:
    return (_DIR / f"{name}.md").read_text(encoding="utf-8")
