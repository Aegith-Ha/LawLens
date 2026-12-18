"""Agent 도구: 법령 검색 · 조문 보기 · 연결 조문 따라가기.

검색(features/search)의 SearchService · repository 를 감싼다. 도구 결과에 나온 조문은 실행(Run)마다
처음 나온 순서로 [번호]를 붙인다. 최종 답변의 [n] 은 이 번호를 쓰고, 답변 기능의 인용 검증으로 확인한다.

한 실행의 도구 호출은 max_calls 번까지. 넘으면 도구가 "지금까지 본 조문으로 답하라"고 돌려준다.
"""

import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from lawlens.domain.references import article_key, split_article_key
from lawlens.features.answer.sources import CITED, DEFINITION, SEARCH, Source
from lawlens.features.search import repository
from lawlens.features.search.hybrid import LAW_KINDS
from lawlens.features.search.service import SearchService

CITING = "citing"  # 이 조문을 인용하는 조문 (follow_references 의 cited_by)

SEARCH_LIMIT = 8  # search_law 결과 수
SNIPPET_CHARS = 220  # 검색 · 연결 조문 목록의 발췌 길이
ARTICLE_CHARS = 6000  # get_article 본문 길이 (답변 근거와 같음)
RELATED_LIMIT = 10  # follow_references 의 "이 조문을 인용하는 조문" 수


@dataclass
class Run:
    """에이전트 실행 하나의 상태. MCP 요청 헤더의 실행 id 로 찾는다."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    max_calls: int = 12
    calls: int = 0
    sources: list[Source] = field(default_factory=list)  # [n] = sources[n-1]
    read: set[str] = field(default_factory=set)  # get_article 로 전체를 읽은 조문 키
    _by_key: dict[str, Source] = field(default_factory=dict)

    def register(self, a: dict[str, Any], kind: str) -> Source:
        """조문(articles_by_key 형식) → 번호 붙은 근거. 이미 본 조문이면 그 번호."""
        if (s := self._by_key.get(a["key"])) is not None:
            if s.valid_to is None and a.get("valid_to"):  # 연결 조문 목록에는 개정 예정일이 없다
                s.valid_to = a["valid_to"]
            return s
        s = Source(
            n=len(self.sources) + 1,
            kind=kind,
            key=a["key"],
            article_id=a["article_id"],
            law_id=a["law_id"],
            law_name=a["law_name"],
            law_type=a["law_type"],
            article_no=a["article_no"],
            label=a["label"],
            valid_to=a.get("valid_to"),
            text="",
        )
        self.sources.append(s)
        self._by_key[s.key] = s
        return s

    def by_number(self, n: int) -> Source | None:
        return self.sources[n - 1] if 1 <= n <= len(self.sources) else None


class Runs:
    """진행 중인 실행 (프로세스 메모리). MCP 요청이 어느 실행의 것인지 찾는다."""

    def __init__(self) -> None:
        self._runs: dict[str, Run] = {}
        self._lock = threading.Lock()

    def add(self, run: Run) -> None:
        with self._lock:
            self._runs[run.id] = run

    def get(self, run_id: str | None) -> Run | None:
        with self._lock:
            return self._runs.get(run_id or "")

    def remove(self, run_id: str) -> None:
        with self._lock:
            self._runs.pop(run_id, None)


RUNS = Runs()


class ToolError(ValueError):
    """도구 입력이 잘못됨. 에이전트에게 오류 결과로 돌려준다."""


# ── 도구 정의 (MCP tools/list) ──────────────────────────────────────

_REF_DESC = (
    '[번호] (예: "3") 또는 "법령명 제N조" (예: "민법 제750조", "도로교통법 시행령 제53조의2")'
)

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "search_law",
        "description": (
            "현행 법령 조문 검색 (법률 · 시행령 · 시행규칙 · 행정규칙). 의미 + 키워드 하이브리드 검색 후 재정렬한 "
            f"상위 {SEARCH_LIMIT}개 조문을 [번호] · 법령 · 조문 · 발췌로 돌려준다. 일상어보다 법률 용어로 쓰면 잘 찾는다. "
            '질의에 "법령명 제N조" 가 있으면 그 조문을 먼저 돌려준다.'
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "검색어 (한 쟁점에 한 문장)"},
                "kinds": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(LAW_KINDS)},
                    "description": "법령 종류로 좁힐 때만",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_article",
        "description": "조문 전체 본문과 시행 정보. 답의 근거로 쓸 조문은 이 도구로 전체를 읽는다.",
        "inputSchema": {
            "type": "object",
            "properties": {"ref": {"type": "string", "description": _REF_DESC}},
            "required": ["ref"],
        },
    },
    {
        "name": "follow_references",
        "description": (
            "조문의 연결 조문: 이 조문이 인용하는 조문(위임한 시행령 · 시행규칙, 준용 조문 등), 정의 조항, "
            "이 조문을 인용하는 조문(같은 법령 → 시행령 · 시행규칙 → 다른 법령 순). "
            '"대통령령으로 정한다" 같은 위임이나 다른 조문에 기댄 내용을 확인할 때 쓴다.'
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"ref": {"type": "string", "description": _REF_DESC}},
            "required": ["ref"],
        },
    },
]
TOOL_NAMES = [t["name"] for t in TOOL_SPECS]


# ── 도구 실행 ───────────────────────────────────────────────────────


def _snippet(text: str, label: str, chars: int = SNIPPET_CHARS) -> str:
    body = text[len(label) :] if label and text.startswith(label) else text
    body = re.sub(r"\s+", " ", body).strip()
    return body[:chars] + ("…" if len(body) > chars else "")


def _head(s: Source) -> str:
    head = f"[{s.n}] 「{s.law_name}」 {s.label} ({s.law_type})"
    if s.valid_to:
        head += f" - {s.valid_to.isoformat()}부터 개정 시행 예정"
    return head


class AgentTools:
    """한 실행(Run)에 묶인 도구 모음. 요청마다 DB 세션과 함께 만든다."""

    def __init__(
        self,
        run: Run,
        session: Session,
        search: SearchService,
        today: date | None = None,
    ) -> None:
        self.run = run
        self.session = session
        self.search = search
        self.today = today
        self._tools: dict[str, Callable[..., str]] = {
            "search_law": self.search_law,
            "get_article": self.get_article,
            "follow_references": self.follow_references,
        }

    def call(self, name: str, args: dict[str, Any]) -> str:
        """도구 하나 실행 → 에이전트에게 보낼 텍스트. 입력이 잘못되면 ToolError."""
        fn = self._tools.get(name)
        if fn is None:
            raise ToolError(f"없는 도구: {name}")
        if self.run.calls >= self.run.max_calls:
            return (
                f"도구 호출 한도({self.run.max_calls}회)에 도달했습니다. "
                "더 찾지 말고 지금까지 본 조문으로 답을 마무리하세요."
            )
        self.run.calls += 1
        try:
            return fn(**args)
        except TypeError as e:
            raise ToolError(f"{name} 입력이 잘못됐습니다: {e}") from e

    def _articles(self, keys: list[str], chars: int = SNIPPET_CHARS * 2) -> dict[str, Any]:
        return repository.articles_by_key(self.session, keys, chars=chars, today=self.today)

    def _resolve(self, ref: str) -> str:
        """[번호] 또는 "법령명 제N조" → 조문 키."""
        ref = str(ref).strip().strip("[]")
        if ref.isdigit():
            s = self.run.by_number(int(ref))
            if s is None:
                raise ToolError(f"[{ref}] 번 조문이 없습니다. 검색 결과의 번호를 쓰세요.")
            return s.key
        if split_article_key(ref):  # 내부 키 "{law_id}:{article_no}" 도 받는다
            return ref
        found, missing = self.search.find_articles(ref)
        if not found:
            what = ", ".join(missing) or ref
            raise ToolError(f"{what}: 현행 법령에서 찾지 못했습니다. search_law 로 찾아보세요.")
        return article_key(found[0].law_id, found[0].article_no)

    def search_law(self, query: str, kinds: list[str] | None = None) -> str:
        query = str(query).strip()
        if not query:
            raise ToolError("query 가 비었습니다")
        if kinds and (unknown := set(kinds) - LAW_KINDS.keys()):
            raise ToolError(f"알 수 없는 법령 종류: {sorted(unknown)} (가능: {list(LAW_KINDS)})")
        resp = self.search.search(query, limit=SEARCH_LIMIT, kinds=kinds or None)
        hits = [*resp.exact, *resp.results]
        info = self._articles([article_key(a.law_id, a.article_no) for a in hits])
        lines = [f"검색: {query}"]
        if resp.missing:
            lines.append(f"현행 법령에 없음: {', '.join(resp.missing)}")
        shown = 0
        for a in hits:
            key = article_key(a.law_id, a.article_no)
            if key not in info:
                continue
            s = self.run.register(info[key], SEARCH)
            lines.append(f"{_head(s)}\n  {_snippet(a.text, a.label)}")
            shown += 1
        if not shown:
            lines.append("결과 없음. 다른 표현 · 법률 용어로 다시 검색해 보세요.")
        return "\n".join(lines)

    def get_article(self, ref: str) -> str:
        key = self._resolve(ref)
        info = self._articles([key], chars=ARTICLE_CHARS + 1)
        if key not in info:
            raise ToolError(f"{ref}: 현행 조문이 아닙니다")
        a = info[key]
        s = self.run.register(a, SEARCH)
        self.run.read.add(key)
        text = a["text"]
        cut = len(text) > ARTICLE_CHARS
        return f"{_head(s)}\n{text[:ARTICLE_CHARS]}" + (" …(이하 생략)" if cut else "")

    def follow_references(self, ref: str) -> str:
        key = self._resolve(ref)
        pair = split_article_key(key)
        assert pair is not None
        d = repository.get_related(self.session, *pair, limit=RELATED_LIMIT, today=self.today)
        origin = self._articles([key]).get(key)
        if origin is None:
            raise ToolError(f"{ref}: 현행 조문이 아닙니다")
        head = self.run.register(origin, SEARCH)
        lines = [f"{_head(head)} 의 연결 조문"]
        groups = [
            ("이 조문이 인용하는 조문", d["cites"], CITED),
            ("정의 조항", d["definitions"], DEFINITION),
            (f"이 조문을 인용하는 조문 (전체 {d['cited_by_total']}개 중)", d["cited_by"], CITING),
        ]
        for title, items, kind in groups:
            if not items:
                continue
            lines.append(f"\n{title}:")
            for a in items:
                s = self.run.register({**a, "valid_to": None}, kind)
                lines.append(f"{_head(s)}\n  {_snippet(a.get('text') or '', a['label'])}")
        if len(lines) == 1:
            lines.append("연결된 조문이 없습니다.")
        return "\n".join(lines)
