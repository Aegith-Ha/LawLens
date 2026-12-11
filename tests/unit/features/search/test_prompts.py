"""프롬프트 파일이 바뀌면 알린다.

평가의 LLM 응답 저장본(eval/llm_responses.jsonl)은 프롬프트 원문으로 키를 만든다. 글자 하나만
바뀌어도 저장된 응답을 못 쓰고 새로 호출(유료)하므로, 의도한 변경일 때만 아래 해시를 고친다.
"""

import hashlib

from lawlens.features.search import rerank, rewrite

EXPECTED = {
    "rewrite": "f0ce201eca78fb44184c6a0549cc427d88f1d9bf8641fca73bafdaf25c73e503",
    "rerank": "3ebe057e0d43a17236dd9d6cce6b3f353a0ce69082e0a899c0af01e1358597d2",
}


def test_prompts_unchanged() -> None:
    got = {
        "rewrite": hashlib.sha256(rewrite.SYSTEM.encode("utf-8")).hexdigest(),
        "rerank": hashlib.sha256(rerank.SYSTEM.encode("utf-8")).hexdigest(),
    }
    assert got == EXPECTED
