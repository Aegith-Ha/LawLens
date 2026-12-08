"""LLM 재정렬: 검색 상위 후보를 LLM 이 질문과의 관련도 순으로 다시 줄 세운다 (listwise).

후보마다 「법령명」 조문 제목과 본문 앞부분(max_chars)만 보낸다. 본문 전체를 보내면 입력이
1.7배로 늘고, 긴 입력에서 모델이 번호 일부만 쓰고 끝내는 일이 잦았다 (eval/eval_result/eval_round3.md).

- 모델이 빠뜨린 번호는 원래 순서대로 뒤에 붙인다. 순서를 못 읽거나 호출이 실패하면 원래 순서를 쓴다.
- 조문 바로가기(exact)는 재정렬하지 않는다. 사용자가 직접 지정한 조문이라 맨 앞에 둔다.
"""

import logging
import re
from typing import Protocol, TypeVar

from lawlens.generation.llm import LLM

log = logging.getLogger(__name__)

SYSTEM = """\
너는 한국 법령 검색 결과를 재정렬한다. 사용자 질문과 번호가 붙은 조문 후보가 주어진다.
질문에 답하는 데 직접 근거가 되는 조문일수록 앞에 오도록 후보 번호를 정렬한다.
- 후보 {n}개의 번호를 모두 한 번씩, 쉼표로 구분해 한 줄로만 쓴다. 예: 3,1,7,2,...
- 관련 없어 보이는 후보도 빼지 말고 뒤쪽에 쓴다.
- 설명은 쓰지 않는다.
"""


class Candidate(Protocol):
    law_name: str
    label: str
    text: str


T = TypeVar("T", bound=Candidate)


def parse_order(text: str, n: int) -> tuple[list[int], bool]:
    """LLM 출력 → 0부터 시작하는 후보 순서. (순서, 모든 번호가 있었는지)

    범위 밖 번호와 중복은 버리고, 빠진 번호는 원래 순서대로 뒤에 붙인다.
    """
    order: list[int] = []
    seen: set[int] = set()
    for x in re.findall(r"\d+", text):
        i = int(x) - 1
        if 0 <= i < n and i not in seen:
            seen.add(i)
            order.append(i)
    complete = len(order) == n
    order += [i for i in range(n) if i not in seen]
    return order, complete


class LLMReranker:
    def __init__(
        self,
        llm: LLM,
        top: int = 20,
        max_chars: int = 600,
        reasoning_effort: str | None = "none",
        max_tokens: int = 1024,
    ) -> None:
        self.llm = llm
        self.top = top  # 앞에서부터 이만큼만 재정렬한다
        self.max_chars = max_chars
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self.failures = 0  # 호출 실패 → 원래 순서
        self.incomplete = 0  # 번호 일부만 씀 → 빠진 번호를 뒤에 붙임

    def prompt(self, query: str, articles: list[T]) -> str:
        lines = [f"질문: {query}", "", "후보:"]
        for i, a in enumerate(articles, 1):
            lines.append(f"[{i}] 「{a.law_name}」 {a.label}\n{a.text[: self.max_chars]}")
        return "\n\n".join(lines)

    def rerank(self, query: str, articles: list[T]) -> list[T]:
        head, tail = articles[: self.top], articles[self.top :]
        if len(head) < 2:
            return articles
        try:
            text = self.llm.complete(
                SYSTEM.format(n=len(head)),
                self.prompt(query, head),
                max_tokens=self.max_tokens,
                reasoning_effort=self.reasoning_effort,
            )
        except Exception:
            self.failures += 1
            log.warning("LLM 재정렬 실패, 원래 순서로 반환: %r", query, exc_info=True)
            return articles
        order, complete = parse_order(text, len(head))
        if not complete:
            self.incomplete += 1
        return [head[i] for i in order] + tail
