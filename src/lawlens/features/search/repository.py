"""조문 조회 (PostgreSQL). 검색 결과의 조문 전체 본문 · 버전 정보, 연결 조문(인용 지도)을 돌려준다.

벡터 검색(Milvus)은 hybrid.py 가 맡는다.
"""

from collections.abc import Iterable
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, distinct, func, select
from sqlalchemy.orm import Session

from lawlens.common.timeutil import MAX_DATE, today_kst
from lawlens.core.db_schema import ArticleRow, LawRow, LawVersionRow, ReferenceRow
from lawlens.domain.references import (
    REF_ARTICLE,
    article_key,
    family_names,
    normalize_law_name,
    split_article_key,
)

SNIPPET = 300  # 연결 조문 목록에 보여 줄 본문 앞부분 글자 수
DEFINITION_TITLES = ("정의", "정의 등", "용어의 정의")  # "물건의 정의" 같은 개별 정의는 뺀다


def get_article(session: Session, article_id: str) -> dict[str, Any] | None:
    """조문 하나와 그 버전 · 법령 정보. 없으면 None."""
    row = session.get(ArticleRow, article_id)
    if row is None:
        return None
    ver = session.get(LawVersionRow, row.version_key)
    law = session.get(LawRow, ver.law_id) if ver else None
    return {
        "article_id": row.article_id,
        "law_id": ver.law_id if ver else None,
        "article_no": row.article_no,
        "title": row.title,
        "path": row.path,
        "text": row.text,
        "law_name": law.name if law else None,
        "law_type": law.law_type if law else None,
        "ministry": law.ministry if law else None,
        "effective_date": ver.effective_date if ver else None,
        "promulgation_date": ver.promulgation_date if ver else None,
        "promulgation_no": ver.promulgation_no if ver else None,
        "revision_type": ver.revision_type if ver else None,
        "valid_from": ver.valid_from if ver else None,
        "valid_to": None if ver is None or ver.valid_to == MAX_DATE else ver.valid_to,
    }


# ── 연결 조문 (인용 지도: batch/reference) ─────────────────────────────


def _current(today: date) -> tuple[ColumnElement[bool], ...]:
    return (
        LawVersionRow.valid_from <= today,
        LawVersionRow.valid_to > today,
        ArticleRow.is_deleted.is_(False),
    )


def _definition_laws(session: Session, law_ids: Iterable[str]) -> dict[str, list[str]]:
    """법령마다 정의 조항을 볼 법령: 자기 자신 + (시행령 · 시행규칙이면) 같은 이름의 법률."""
    ids = set(law_ids)
    if not ids:
        return {}
    names = dict(
        session.execute(select(LawRow.law_id, LawRow.name).where(LawRow.law_id.in_(ids))).all()
    )
    bases = {lid: family_names(name)[0] for lid, name in names.items()}
    by_name = dict(
        session.execute(
            select(LawRow.name, LawRow.law_id).where(LawRow.name.in_(set(bases.values())))
        ).all()
    )
    by_norm = {normalize_law_name(n): lid for n, lid in by_name.items()}
    out: dict[str, list[str]] = {}
    for lid in ids:
        parent = by_norm.get(normalize_law_name(bases.get(lid, "")))
        out[lid] = [lid] + ([parent] if parent and parent != lid else [])
    return out


def _definition_keys(session: Session, law_ids: Iterable[str], today: date) -> dict[str, list[str]]:
    """법령 → 그 법령의 정의 조항 키 (조문 순서)."""
    ids = set(law_ids)
    out: dict[str, list[str]] = {lid: [] for lid in ids}
    if not ids:
        return out
    q = (
        select(LawVersionRow.law_id, ArticleRow.article_no)
        .join(ArticleRow, ArticleRow.version_key == LawVersionRow.version_key)
        .where(
            LawVersionRow.law_id.in_(ids),
            ArticleRow.title.in_(DEFINITION_TITLES),
            *_current(today),
        )
        .order_by(ArticleRow.seq)
    )
    for law_id, no in session.execute(q):
        out[law_id].append(article_key(law_id, no))
    return out


def _definitions(session: Session, keys: Iterable[str], today: date) -> dict[str, list[str]]:
    """조문 키 → 볼 만한 정의 조항 키 (자기 법령 → 상위 법률, 자기 자신은 뺌)."""
    keys = list(keys)
    laws = {p[0]: p[0] for k in keys if (p := split_article_key(k))}
    family = _definition_laws(session, laws)
    defs = _definition_keys(session, {lid for ids in family.values() for lid in ids}, today)
    out: dict[str, list[str]] = {}
    for k in keys:
        lid = k.partition(":")[0]
        out[k] = [d for f in family.get(lid, []) for d in defs.get(f, []) if d != k]
    return out


def related_counts(
    session: Session, keys: list[str], today: date | None = None
) -> dict[str, dict[str, int]]:
    """조문 키마다 연결 조문 수: 인용하는(cites) · 정의 조항(definitions) · 인용받는(cited_by)."""
    today = today or today_kst()
    keys = [k for k in dict.fromkeys(keys) if split_article_key(k)]
    out = {k: {"cites": 0, "definitions": 0, "cited_by": 0} for k in keys}
    if not keys:
        return out
    ref = ReferenceRow
    cites = (
        select(ref.from_id, func.count(distinct(ref.to_id)))
        .where(ref.from_type == REF_ARTICLE, ref.from_id.in_(keys), ref.to_id.is_not(None))
        .group_by(ref.from_id)
    )
    for src, n in session.execute(cites):
        out[src]["cites"] = n
    cited_by = (
        select(ref.to_id, func.count(distinct(ref.from_id)))
        .where(ref.from_type == REF_ARTICLE, ref.to_id.in_(keys))
        .group_by(ref.to_id)
    )
    for dst, n in session.execute(cited_by):
        if dst is not None:
            out[dst]["cited_by"] = n
    for k, defs in _definitions(session, keys, today).items():
        out[k]["definitions"] = len(defs)
    return out


def _label(article_no: str, title: str | None) -> str:
    main, _, branch = article_no.partition("의")
    no = f"제{main}조의{branch}" if branch else f"제{main}조"
    return f"{no}({title})" if title else no


def _articles(
    session: Session, keys: Iterable[str], today: date, chars: int | None = SNIPPET
) -> dict[str, dict[str, Any]]:
    """조문 키 → 현행 조문 정보 (현행에 없는 키는 빠짐). 본문은 앞 chars 자, None 이면 안 읽는다."""
    pairs = {p for k in keys if (p := split_article_key(k))}
    if not pairs:
        return {}
    cols: list[Any] = [
        LawVersionRow.law_id,
        LawRow.name,
        LawRow.law_type,
        ArticleRow.article_id,
        ArticleRow.article_no,
        ArticleRow.title,
        ArticleRow.seq,
        LawVersionRow.valid_to,
    ]
    if chars is not None:
        cols.append(func.substr(ArticleRow.text, 1, chars))
    q = (
        select(*cols)
        .join(ArticleRow, ArticleRow.version_key == LawVersionRow.version_key)
        .join(LawRow, LawRow.law_id == LawVersionRow.law_id)
        .where(
            LawVersionRow.law_id.in_({p[0] for p in pairs}),
            ArticleRow.article_no.in_({p[1] for p in pairs}),
            *_current(today),
        )
    )
    out: dict[str, dict[str, Any]] = {}
    for row in session.execute(q):
        law_id, name, law_type, article_id, no, title, seq, valid_to = row[:8]
        if (law_id, no) not in pairs:  # 법령 × 조문번호로 넓게 읽어서 걸러 낸다 (튜플 IN 은 느림)
            continue
        key = article_key(law_id, no)
        out[key] = {
            "key": key,
            "article_id": article_id,
            "law_id": law_id,
            "law_name": name,
            "law_type": law_type,
            "article_no": no,
            "label": _label(no, title),
            "seq": seq,
            "valid_to": None if valid_to == MAX_DATE else valid_to,
        }
        if chars is not None:
            out[key]["text"] = row[8]
    return out


def _public(a: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {k: v for k, v in a.items() if k not in ("seq", "valid_to")} | extra


def get_related(
    session: Session, law_id: str, article_no: str, limit: int = 30, today: date | None = None
) -> dict[str, Any]:
    """조문 하나의 연결 조문 (인용 지도에 없으면 빈 목록).

    cites: 이 조문이 인용하는 조문 (본문에 나온 순서, raw = 인용 표현)
    definitions: 자기 법령 → 상위 법률의 정의 조항
    cited_by: 이 조문을 인용하는 조문 (같은 법령 → 시행령 · 시행규칙 → 다른 법령 순, limit 개까지)
    """
    today = today or today_kst()
    key = article_key(law_id, article_no)
    ref = ReferenceRow
    cites: dict[str, str] = {}
    q = (
        select(ref.to_id, ref.raw_text)
        .where(ref.from_type == REF_ARTICLE, ref.from_id == key, ref.to_id.is_not(None))
        .order_by(ref.id)
    )
    for to_id, raw in session.execute(q):
        if to_id is not None:
            cites.setdefault(to_id, raw)
    defs = _definitions(session, [key], today)[key]
    info = _articles(session, [*cites, *defs], today)

    citing = session.scalars(
        select(ref.from_id).distinct().where(ref.from_type == REF_ARTICLE, ref.to_id == key)
    ).all()
    own = session.get(LawRow, law_id)
    family = {normalize_law_name(n) for n in family_names(own.name)} if own else set()

    def group(a: dict[str, Any]) -> tuple[int, str, int]:
        g = 0 if a["law_id"] == law_id else 1 if normalize_law_name(a["law_name"]) in family else 2
        return (g, a["law_name"], a["seq"])

    by = sorted(_articles(session, citing, today, chars=None).values(), key=group)
    shown = _articles(session, [a["key"] for a in by[:limit]], today)
    return {
        "key": key,
        "cites": [_public(info[k], raw=raw) for k, raw in cites.items() if k in info],
        "definitions": [_public(info[k]) for k in defs if k in info],
        "cited_by": [_public(shown[a["key"]]) for a in by[:limit] if a["key"] in shown],
        "cited_by_total": len(by),
    }


# ── 답변 근거 (features/answer) ──────────────────────────────────────


def articles_by_key(
    session: Session, keys: Iterable[str], chars: int, today: date | None = None
) -> dict[str, dict[str, Any]]:
    """조문 키 → 현행 조문 (key, article_id, law_id, law_name, law_type, article_no, label,
    valid_to = 시행예정 개정으로 바뀌는 날 또는 None, text = 본문 앞 chars 자). 현행에 없는 키는 빠짐."""
    return {
        k: {kk: v for kk, v in a.items() if kk != "seq"}
        for k, a in _articles(session, keys, today or today_kst(), chars=chars).items()
    }


def definition_keys(
    session: Session, keys: Iterable[str], today: date | None = None
) -> dict[str, list[str]]:
    """조문 키 → 볼 만한 정의 조항 키 (자기 법령 → 상위 법률 순)."""
    return _definitions(session, keys, today or today_kst())


def cited_keys(session: Session, keys: Iterable[str]) -> dict[str, list[str]]:
    """조문 키 → 그 조문이 인용하는 조문 키 (본문에 나온 순서, 인용 지도)."""
    keys = list(keys)
    out: dict[str, list[str]] = {k: [] for k in keys}
    if not keys:
        return out
    ref = ReferenceRow
    q = (
        select(ref.from_id, ref.to_id)
        .where(ref.from_type == REF_ARTICLE, ref.from_id.in_(keys), ref.to_id.is_not(None))
        .order_by(ref.id)
    )
    for src, dst in session.execute(q):
        if dst is not None and dst not in out[src]:
            out[src].append(dst)
    return out
