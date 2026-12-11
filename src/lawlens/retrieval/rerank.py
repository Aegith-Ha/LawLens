"""재정렬: 검색 상위 후보를 질문과의 관련도 순으로 다시 줄 세운다.

LLMReranker: LLM 이 후보 목록을 한 번에 보고 순서를 정한다 (listwise). 서비스용.
CrossEncoderReranker: 로컬 cross-encoder(bge-reranker-v2-m3)가 질문 · 조문 쌍마다 점수를 매긴다.
  CPU(6코어)에서 후보 20개에 약 50초라 서비스에는 못 쓰고, 평가에서 LLM 재정렬과 비교하는 용도다.

LLM 재정렬:

후보마다 「법령명」 조문 제목과 본문 앞부분(max_chars)만 보낸다. 본문 전체를 보내면 입력이
1.7배로 늘고, 긴 입력에서 모델이 번호 일부만 쓰고 끝내는 일이 잦았다 (eval/eval_result/eval_round3-1 (llm reranker).md).

- 모델이 빠뜨린 번호는 원래 순서대로 뒤에 붙인다. 순서를 못 읽거나 호출이 실패하면 원래 순서를 쓴다.
- 조문 바로가기(exact)는 재정렬하지 않는다. 사용자가 직접 지정한 조문이라 맨 앞에 둔다.
"""

import logging
import re
from typing import Any, Protocol, TypeVar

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


class Reranker(Protocol):
    top: int

    def rerank(self, query: str, articles: list[T]) -> list[T]: ...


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


class PairScorer(Protocol):
    """질문 · 지문 쌍의 관련도 점수. name 은 캐시 키에 쓴다 (모델 · 설정이 바뀌면 달라져야 한다)."""

    name: str

    def score(self, query: str, passages: list[str]) -> list[float]: ...


class CrossEncoderScorer:
    """bge-reranker-v2-m3 (FlagEmbedding). 처음 점수를 매길 때 모델을 불러온다 (2.2GB, 메모리 약 4GB).

    threads 를 주면 torch 가 쓰는 CPU 코어 수를 제한한다 (프로세스 전체에 적용).
    """

    def __init__(
        self,
        model_name: str = "BAAI/bge-reranker-v2-m3",
        max_length: int = 512,
        batch_size: int = 32,
        threads: int | None = None,
    ) -> None:
        self.model_name = model_name
        self.max_length = max_length
        self.batch_size = batch_size
        self.threads = threads
        self.name = f"{model_name}|max_length={max_length}"
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            import torch
            from FlagEmbedding import FlagReranker

            if self.threads:
                torch.set_num_threads(self.threads)
            use_fp16 = torch.cuda.is_available()
            self._model = FlagReranker(self.model_name, use_fp16=use_fp16)
        return self._model

    def score(self, query: str, passages: list[str]) -> list[float]:
        out = self._load().compute_score(
            [(query, p) for p in passages], max_length=self.max_length, batch_size=self.batch_size
        )
        return [float(x) for x in (out if isinstance(out, list) else [out])]


def passage(a: Candidate) -> str:
    return f"「{a.law_name}」 {a.label}\n{a.text}"


def zscores(xs: list[float]) -> list[float]:
    """질의 안에서 표준화. 값이 모두 같으면 0."""
    m = sum(xs) / len(xs)
    sd = (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5
    return [(x - m) / sd if sd else 0.0 for x in xs]


class CrossEncoderReranker:
    """mix 를 주면 리랭커 점수만 쓰지 않고 1차 검색 점수(score)와 섞는다:
    질의마다 둘을 표준화한 뒤 mix × 리랭커 + (1 − mix) × 1차.
    (eval/eval_result/eval_round3-2 (cross-encoder reranker).md 의 "점수 섞기", a = 0.6)"""

    def __init__(
        self, scorer: PairScorer | None = None, top: int = 20, mix: float | None = None
    ) -> None:
        self.scorer: PairScorer = scorer or CrossEncoderScorer()
        self.top = top
        self.mix = mix
        self.failures = 0

    def rerank(self, query: str, articles: list[T]) -> list[T]:
        head, tail = articles[: self.top], articles[self.top :]
        if len(head) < 2:
            return articles
        try:
            scores = self.scorer.score(query, [passage(a) for a in head])
        except Exception:
            self.failures += 1
            log.warning("cross-encoder 재정렬 실패, 원래 순서로 반환: %r", query, exc_info=True)
            return articles
        if self.mix is not None:
            first = zscores([float(getattr(a, "score", 0.0)) for a in head])
            scores = [
                self.mix * c + (1 - self.mix) * f
                for c, f in zip(zscores(scores), first, strict=True)
            ]
        order = sorted(range(len(head)), key=lambda i: -scores[i])  # 같은 점수면 원래 순서
        return [head[i] for i in order] + tail
