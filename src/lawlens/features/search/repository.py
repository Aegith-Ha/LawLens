"""조문 조회 (PostgreSQL). 검색 결과의 조문 전체 본문 · 버전 정보를 돌려준다.

벡터 검색(Milvus)은 hybrid.py 가 맡는다.
"""

from typing import Any

from sqlalchemy.orm import Session

from lawlens.common.timeutil import MAX_DATE
from lawlens.core.db_schema import ArticleRow, LawRow, LawVersionRow


def get_article(session: Session, article_id: str) -> dict[str, Any] | None:
    """조문 하나와 그 버전 · 법령 정보. 없으면 None."""
    row = session.get(ArticleRow, article_id)
    if row is None:
        return None
    ver = session.get(LawVersionRow, row.version_key)
    law = session.get(LawRow, ver.law_id) if ver else None
    return {
        "article_id": row.article_id,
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
