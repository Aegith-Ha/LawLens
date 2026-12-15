"""조문 인용 추출: "제12조제1항", "제3조의2 제2항 제1호", 「민법」 제750조 등."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

_REF = re.compile(
    r"(?:「(?P<law>[^」]+)」\s*)?"
    r"제(?P<article>\d+)조(?:의(?P<branch>\d+))?"
    r"(?:\s*제(?P<paragraph>\d+)항)?"
    r"(?:\s*제(?P<item>\d+)호)?"
)


@dataclass(frozen=True)
class ArticleRef:
    law_name: str | None  # None 이면 같은 법령 내 인용
    article: int
    branch: int | None = None  # 조문 가지번호 (제3조의2 → 2)
    paragraph: int | None = None
    item: int | None = None
    raw: str = ""

    @property
    def article_no(self) -> str:
        """'3' 또는 '3의2' 형태."""
        return f"{self.article}의{self.branch}" if self.branch else str(self.article)


# 인용 지도(reference 테이블)의 조문 → 조문 인용. 키는 버전과 무관한 "{law_id}:{article_no}"
REF_ARTICLE = "article"


def article_key(law_id: str, article_no: str) -> str:
    return f"{law_id}:{article_no}"


def split_article_key(key: str) -> tuple[str, str] | None:
    """ "001774:15" → ("001774", "15"). 형식이 아니면 None."""
    law_id, sep, article_no = key.partition(":")
    return (law_id, article_no) if sep and law_id and article_no else None


def normalize_law_name(name: str) -> str:
    """법령명 비교용: 공백 제거 ("건축법시행령" 과 "건축법 시행령" 을 같게)."""
    return re.sub(r"\s+", "", name)


def family_names(name: str) -> tuple[str, str, str]:
    """법령명 → (법, 시행령, 시행규칙) 이름. 시행령 · 시행규칙을 주어도 같은 묶음이 나온다."""
    base = re.sub(r"\s*시행(령|규칙)$", "", name.strip())
    return base, f"{base} 시행령", f"{base} 시행규칙"


@dataclass(frozen=True)
class LawFamily:
    """한 법령이 속한 묶음의 법령 ID (없으면 None)."""

    law: str | None
    decree: str | None  # 시행령
    rule: str | None  # 시행규칙


@dataclass(frozen=True)
class Citation:
    raw: str  # 인용 표현 그대로 ("법 제29조제1항", "「민법」 제750조")
    law_id: str | None  # None = 어느 법령인지 정하지 못함 (다른 법의 부칙, 모르는 법령명 등)
    article_no: str  # "3" 또는 "3의2"


# 인용 바로 앞 표현 → 어느 법령을 가리키는지. 위에서부터 먼저 맞는 것을 쓴다. w = 인용 표현에 넣을 부분
_BEFORE = 30
_SAME_DECREE = re.compile(r"(?P<w>(?:같은|동)\s*법\s*시행령)\s*$")
_SAME_RULE = re.compile(r"(?P<w>(?:같은|동)\s*법\s*시행규칙)\s*$")
_SAME = re.compile(r"(?P<w>(?:같은|동)\s*(?P<kind>법|영|규칙))\s*$")
_SUPPLEMENT = re.compile(r"(?P<w>부칙)\s*$")  # 다른 법 개정법률의 부칙. 조문 테이블에 없다
_OWN = re.compile(  # "법 제5조", "영 제3조", "법 시행령 제5조", "시행규칙 제2조" (이 법령 묶음)
    r"(?:^|[^가-힣])(?P<w>(?P<kind>법\s*시행령|법\s*시행규칙|시행령|시행규칙|법|영|규칙))\s*$"
)
_NAMED = re.compile(  # 「」 없이 쓴 법령명: "민법 제750조", "건축법시행령 제5조"
    r"(?P<w>[가-힣A-Za-z·ㆍ]*[가-힣A-Za-z](?:법률|법|령|규칙|규정)(?:\s*시행령|\s*시행규칙)?)\s*$"
)
# "제3조 및 제5조", "제3조부터 제5조까지" 처럼 앞 인용에 이어지는 것
_CHAIN = re.compile(r"[\s,ㆍ·및또는부터까지각호의항본문단서전후제\d]*")
_CHAIN_MAX = 25


_GENERIC = {"시행령", "시행규칙"}  # 이름 없이 쓴 "시행령 제5조" 는 이 법령 묶음 (_OWN)

# 「가사소송법」(이하 "법"이라 한다), 「고용보험 및 … 법률」(이하 "고용산재보험료징수법"이라 한다)
_ALIAS = re.compile(
    r"「(?P<law>[^」]+)」(?:\s*\([^()]*\))?\s*\(이하\s*[“\"‘']\s*(?P<abbr>[^”\"’']{1,30}?)\s*[”\"’']"
    r"\s*(?:이)?라\s*한다"
)


def extract_aliases(text: str) -> dict[str, str]:
    """법령 안에서 정의한 줄임말 → 법령명. 먼저 나온 정의를 쓴다. 키는 공백을 뺀 줄임말."""
    out: dict[str, str] = {}
    for m in _ALIAS.finditer(text):
        out.setdefault(normalize_law_name(m["abbr"]), m["law"])
    return out


def _own_kind(
    kind: str, own: LawFamily, aliases: Mapping[str, str], family: Callable[[str], LawFamily]
) -> str | None:
    """이름 없이 쓴 "법" · "영" · "규칙" · "시행령" 이 가리키는 법령. 줄임말 정의를 먼저 쓴다."""
    kind = normalize_law_name(kind)
    law = aliases.get("법")
    parent = family(law) if law else None
    if kind == "법":
        return law or own.law
    if kind == "영":
        return aliases.get("영") or own.decree or (parent.decree if parent else None)
    if kind == "규칙":
        return aliases.get("규칙") or own.rule or (parent.rule if parent else None)
    if kind in ("법시행령", "시행령"):
        return aliases.get("영") or (parent.decree if parent else own.decree)
    return parent.rule if parent else own.rule  # 법 시행규칙, 시행규칙


def resolve_citations(
    text: str,
    law_id: str,
    family: Callable[[str], LawFamily],
    find_law: Callable[[str], str | None],
    aliases: Mapping[str, str] | None = None,
    exists: Callable[[str, str], bool] | None = None,
) -> list[Citation]:
    """조문 본문의 인용을 (법령 ID, 조문번호) 로 해석한다.

    law_id: 이 조문의 법령. family(law_id): 그 법령의 법 · 시행령 · 시행규칙.
    find_law(이름): 법령명 → 법령 ID (모르면 None).
    aliases: 이 법령이 정의한 줄임말 → 법령 ID ("법" → 상위법). extract_aliases 로 찾는다.
    exists(법령 ID, 조문번호): 주면, 이름 없이 쓴 인용이 해석한 법령에 없는 조문일 때 앞에서 이름으로
      인용한 법령, 이 법령 중 그 조문이 있는 쪽으로 본다 ("「형법」 제297조, 제342조(…), 제351조"
      처럼 괄호로 끊긴 경우).

    "법 제N조" 는 상위법, "영 제N조" 는 시행령. 「」 없이 쓴 법령명 · 줄임말도 찾는다.
    "같은 법" · "동법" 은 바로 앞에 이름으로 인용한 법령, 없으면 이 법령 묶음.
    다른 법의 "부칙 제N조" 와 모르는 법령명은 law_id 를 None 으로 둔다.
    """
    aliases = aliases or {}
    own = family(law_id)
    out: list[Citation] = []
    last: str | None = None  # 마지막으로 이름을 적어 인용한 법령 ("같은 법" 이 가리킴)
    prev: str | None = None
    prev_end = -1
    for m in _REF.finditer(text):
        no = f"{m['article']}의{m['branch']}" if m["branch"] else m["article"]
        before = text[max(0, m.start() - _BEFORE) : m.start()]
        p: re.Match[str] | None = None
        unnamed = False
        target: str | None
        if m["law"]:
            target = last = find_law(m["law"])
        elif p := _SAME_DECREE.search(before):
            target = family(last).decree if last else _own_kind("영", own, aliases, family)
        elif p := _SAME_RULE.search(before):
            target = family(last).rule if last else _own_kind("시행규칙", own, aliases, family)
        elif p := _SAME.search(before):
            target = last or _own_kind(p["kind"], own, aliases, family)
        elif p := _SUPPLEMENT.search(before):
            target = None
        elif (p := _NAMED.search(before)) and normalize_law_name(p["w"]) not in _GENERIC:
            target = aliases.get(normalize_law_name(p["w"])) or find_law(p["w"])
            last = target or last
        elif p := _OWN.search(before):
            target = _own_kind(p["kind"], own, aliases, family)
        elif (
            prev_end >= 0
            and m.start() - prev_end < _CHAIN_MAX
            and _CHAIN.fullmatch(text[prev_end : m.start()])
        ):
            target, unnamed = prev, True
        else:
            target, unnamed = law_id, True
        if unnamed and exists is not None and target is not None and not exists(target, no):
            # 이름 없이 쓴 인용: 그 조문이 실제로 있는 쪽 (앞에서 이름으로 인용한 법령 → 이 법령)
            target = next((t for t in (last, law_id) if t and exists(t, no)), target)
        start = m.start() - len(before) + p.start("w") if p else m.start()
        prev, prev_end = target, m.end()
        out.append(Citation(text[start : m.end()], target, no))
    return out


def extract_article_refs(text: str) -> list[ArticleRef]:
    refs: list[ArticleRef] = []
    for m in _REF.finditer(text):
        refs.append(
            ArticleRef(
                law_name=m["law"],
                article=int(m["article"]),
                branch=int(m["branch"]) if m["branch"] else None,
                paragraph=int(m["paragraph"]) if m["paragraph"] else None,
                item=int(m["item"]) if m["item"] else None,
                raw=m.group(0),
            )
        )
    return refs
