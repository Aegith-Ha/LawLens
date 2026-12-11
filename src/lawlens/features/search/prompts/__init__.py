"""검색 기능의 LLM 프롬프트 (*.md).

파일 내용은 글자 하나까지 그대로 LLM 에 보낸다. 평가의 LLM 응답 저장본(eval/llm_responses.jsonl)은
프롬프트 원문으로 키를 만들므로, 고치면 저장된 응답을 못 쓰고 새로 호출한다(유료).
"""

from functools import cache
from pathlib import Path

_DIR = Path(__file__).parent


@cache
def load_prompt(name: str) -> str:
    return (_DIR / f"{name}.md").read_text(encoding="utf-8")
