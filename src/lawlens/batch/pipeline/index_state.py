"""색인 상태 저장소 (index_state 테이블). 색인 이름별로 따로 기록한다.

"반영할 것" = law_version 과 이 색인의 상태가 다른 버전 (새 버전, 내용 변경, 유효기간 변경)
"지울 것"   = 이 색인에는 있는데 law_version 에서 지워진 버전
"""

from collections.abc import Sequence

from sqlalchemy import and_, delete, func, insert, or_, select
from sqlalchemy.orm import Session

from lawlens.common.timeutil import now_kst
from lawlens.core.db_schema import IndexStateRow, LawVersionRow


class IndexStateRepository:
    def __init__(self, session: Session, index_name: str) -> None:
        self.s = session
        self.name = index_name

    def count(self) -> int:
        q = (
            select(func.count())
            .select_from(IndexStateRow)
            .where(IndexStateRow.index_name == self.name)
        )
        return int(self.s.scalar(q) or 0)

    def pending(self) -> Sequence[tuple[LawVersionRow, IndexStateRow | None]]:
        """반영할 버전과 그 버전의 현재 색인 상태(없으면 None)."""
        v, st = LawVersionRow, IndexStateRow
        q = (
            select(v, st)
            .outerjoin(st, and_(st.version_key == v.version_key, st.index_name == self.name))
            .where(
                or_(
                    st.version_key.is_(None),
                    st.content_hash != v.content_hash,
                    st.valid_from.is_(None),
                    st.valid_from != v.valid_from,
                    st.valid_to.is_(None),
                    st.valid_to != v.valid_to,
                )
            )
            .order_by(v.version_key)
        )
        return [(row, state) for row, state in self.s.execute(q)]

    def orphans(self) -> list[str]:
        """이 색인에는 있는데 law_version 에 없는 버전 (삭제된 버전)."""
        st, v = IndexStateRow, LawVersionRow
        q = (
            select(st.version_key)
            .outerjoin(v, v.version_key == st.version_key)
            .where(st.index_name == self.name, v.version_key.is_(None))
            .order_by(st.version_key)
        )
        return list(self.s.scalars(q))

    def mark(self, row: LawVersionRow) -> None:
        state = self.s.get(IndexStateRow, (self.name, row.version_key))
        if state is None:
            state = IndexStateRow(index_name=self.name, version_key=row.version_key)
            self.s.add(state)
        state.content_hash = row.content_hash
        state.valid_from = row.valid_from
        state.valid_to = row.valid_to
        state.indexed_at = now_kst()
        self.s.flush()

    def remove(self, version_key: str) -> None:
        self.s.execute(
            delete(IndexStateRow).where(
                IndexStateRow.index_name == self.name, IndexStateRow.version_key == version_key
            )
        )
        self.s.flush()

    def reset(self) -> int:
        """이 색인의 상태를 모두 지운다 → 다음 반영 때 전체 재색인 (모델 · 청킹 변경 시)."""
        n = self.count()
        self.s.execute(delete(IndexStateRow).where(IndexStateRow.index_name == self.name))
        self.s.flush()
        return n

    def copy_from(self, source: str) -> int:
        """다른 색인(source)의 상태로 이 색인의 상태를 바꾼다. 옮긴 행 수.

        다른 색인을 그대로 복사해 만든 색인(예: search → search_kure)이 원본과 같은 버전을
        반영한 상태에서 출발할 때 쓴다. 복사가 끝나 두 컬렉션이 같을 때만 불러야 한다.
        """
        st = IndexStateRow
        rows = self.s.execute(
            select(
                st.version_key, st.content_hash, st.valid_from, st.valid_to, st.indexed_at
            ).where(st.index_name == source)
        ).all()
        self.reset()
        if rows:
            self.s.execute(
                insert(IndexStateRow),
                [
                    {
                        "index_name": self.name,
                        "version_key": key,
                        "content_hash": h,
                        "valid_from": vf,
                        "valid_to": vt,
                        "indexed_at": at,
                    }
                    for key, h, vf, vt, at in rows
                ],
            )
        self.s.flush()
        return len(rows)

    def migrate_legacy(self) -> int:
        """이전 방식(law_version.indexed_*)의 상태를 이 색인으로 옮긴다. 옮긴 행 수.

        이 색인의 상태가 하나도 없을 때만 한다 (처음 한 번). 이전 방식의 상태는 검색 색인
        (law_chunks) 하나의 것이라, 검색 색인만 이 함수를 부른다.
        """
        if self.count():
            return 0
        v = LawVersionRow
        rows = self.s.execute(
            select(v.version_key, v.indexed_hash, v.indexed_valid_from, v.indexed_valid_to).where(
                v.indexed_hash.is_not(None)
            )
        ).all()
        if not rows:
            return 0
        now = now_kst()
        self.s.execute(
            insert(IndexStateRow),
            [
                {
                    "index_name": self.name,
                    "version_key": key,
                    "content_hash": h,
                    "valid_from": vf,
                    "valid_to": vt,
                    "indexed_at": now,
                }
                for key, h, vf, vt in rows
            ],
        )
        self.s.flush()
        return len(rows)
