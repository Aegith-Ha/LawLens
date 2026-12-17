"""색인 반영의 공통 흐름. 색인마다 Indexer 구현(청킹 · 임베딩 · 컬렉션)만 다르다.

PostgreSQL(law_version)이 기준이고, 색인은 index_state 에 기록된 자기 상태와 비교해 차이만 반영한다.
    - 새 버전 · 내용 변경   → 원본(raw_document)을 다시 파싱해 index_version (재임베딩)
    - 유효기간만 변경       → update_validity (재임베딩 없음)
    - law_version 에서 삭제 → delete_version
"""

import logging
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from sqlalchemy.orm import Session

from lawlens.batch.pipeline.index_state import IndexStateRepository
from lawlens.batch.pipeline.raw_store import RawStore
from lawlens.batch.pipeline.repositories import LawRepository
from lawlens.batch.pipeline.statute_parser import parse_law
from lawlens.core.lawgo.targets import Target
from lawlens.domain.statute import LawVersion

log = logging.getLogger(__name__)


class Indexer(Protocol):
    def index_version(self, version: LawVersion, valid_from: date, valid_to: date) -> int:
        """버전의 청크를 모두 지우고 다시 넣는다. 넣은 청크 수 반환."""
        ...

    def update_validity(self, version_key: str, valid_from: date, valid_to: date) -> None:
        """내용은 그대로, 유효기간만 바꾼다 (재임베딩 없음)."""
        ...

    def delete_version(self, version_key: str) -> None: ...


@dataclass
class IndexStats:
    indexed: int = 0  # 재색인 (재임베딩)
    validity_updated: int = 0  # 유효기간만 갱신
    deleted: int = 0  # 색인에서 지움


def check_raw_for_rebuild(session: Session, store: RawStore) -> None:
    """전체 재색인 전에, 원본이 없는 버전이 있으면 시작하지 않는다.

    색인 상태를 지운 뒤 중간에 멈추면 무엇을 반영했는지 알 수 없게 되기 때문이다.
    """
    missing = LawRepository(session).all_version_keys() - set(store.iter_ids(Target.EFLAW))
    if missing:
        raise RuntimeError(
            f"원본이 없는 법령 버전이 {len(missing)}개라 전체 재색인을 시작하지 않습니다. "
            "먼저 scripts.sync law import-raw 또는 law fill-raw 로 원본을 채우세요."
        )


def reconcile(
    session: Session,
    store: RawStore,
    state: IndexStateRepository,
    indexer: Indexer,
    stats: IndexStats | None = None,
) -> IndexStats:
    """PostgreSQL 과 이 색인의 차이를 맞춘다. 버전 하나마다 커밋해서 중간에 멈춰도 이어서 한다."""
    stats = stats or IndexStats()
    for key in state.orphans():
        indexer.delete_version(key)
        state.remove(key)
        session.commit()
        stats.deleted += 1
    for row, current in state.pending():
        if current is None or current.content_hash != row.content_hash:
            raw = store.load(Target.EFLAW, row.version_key)
            version = parse_law(raw, mst=row.mst, effective_date=row.effective_date)
            indexer.index_version(version, row.valid_from, row.valid_to)
            stats.indexed += 1
        else:
            indexer.update_validity(row.version_key, row.valid_from, row.valid_to)
            stats.validity_updated += 1
        state.mark(row)
        session.commit()
    log.info("색인 %s: %s", state.name, stats)
    return stats
