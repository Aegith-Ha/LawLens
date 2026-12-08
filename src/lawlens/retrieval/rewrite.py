"""질의 바꿔 쓰기: 일상어 질문을 조문에 쓰이는 법률 용어 검색어로 바꾼다.

"집주인이 다음 세입자 들어와야 전세금을 준대요"
  → "임대차 종료 시 신규 임차인 입주를 조건으로 한 임대인의 보증금 반환 지연"

검색은 원문과 바꿔 쓴 질의를 함께 쓴다 (HybridSearcher.search 의 extra_queries).
일상어 질의(평가셋 C)는 sparse 검색이 거의 맞히지 못하는데, 조문 용어로 바꾸면 sparse · dense 가
모두 살아난다 (eval/README.md "실험 2").

LLM 호출이 실패하면 원문만으로 검색한다. 검색 자체는 막지 않는다.
"""

import logging
import re

from lawlens.generation.llm import LLM

log = logging.getLogger(__name__)

SYSTEM = """\
너는 한국 법령 조문 검색을 돕는다. 사용자의 질문을, 그 질문의 답이 되는 조문을 찾기 위한 검색어로 바꿔 쓴다.

규칙:
- 조문에 실제로 쓰이는 법률 용어로 바꾼다. (예: 집주인 → 임대인, 세입자 → 임차인, 전세금 → 임대차보증금, 월급 → 임금)
- 질문의 핵심 쟁점(누가, 무엇을, 어떤 요건이나 효과)을 빠뜨리지 않는다.
- 관련 법령 이름을 확실히 알면 넣는다. 조문 번호는 넣지 않는다.
- 질문에 이미 법률 용어가 있으면 그대로 둔다.
- 검색어를 정확히 {n}줄만 쓴다 (한 줄에 하나). {n}줄보다 많이 쓰지 않는다.
- 번호, 기호, 따옴표, 설명 없이 검색어만 쓴다.
"""

_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")


def parse_lines(text: str, n: int, original: str) -> list[str]:
    """LLM 출력 → 검색어 목록. 번호 · 기호 · 따옴표를 떼고, 빈 줄 · 중복 · 원문과 같은 줄은 뺀다."""
    out: list[str] = []
    seen = {original.strip()}
    for line in text.splitlines():
        q = _BULLET.sub("", line).strip().strip("\"'“”‘’「」").strip()
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out[:n]


class QueryRewriter:
    def __init__(
        self,
        llm: LLM,
        n: int = 1,
        reasoning_effort: str | None = "low",
        max_tokens: int = 1024,
    ) -> None:
        self.llm = llm
        self.n = n
        self.reasoning_effort = reasoning_effort
        self.max_tokens = max_tokens
        self.failures = 0

    def rewrite(self, query: str) -> list[str]:
        try:
            text = self.llm.complete(
                SYSTEM.format(n=self.n),
                query,
                max_tokens=self.max_tokens,
                reasoning_effort=self.reasoning_effort,
            )
        except Exception:
            self.failures += 1
            log.warning("질의 바꿔 쓰기 실패, 원문으로만 검색: %r", query, exc_info=True)
            return []
        return parse_lines(text, self.n, query)
