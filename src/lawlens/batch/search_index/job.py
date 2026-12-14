"""검색 색인 반영 배치. 실행: uv run python -m scripts.sync index search [--rebuild]

PostgreSQL(law_version)과 이 색인의 상태(index_state, index_name="search")를 비교해 차이만 반영한다.
법령 동기화(scripts.sync law full|daily)가 끝나면 이어서 실행된다.
"""

from pymilvus import MilvusClient
from sqlalchemy.orm import Session

from lawlens.batch.pipeline.index_state import IndexStateRepository
from lawlens.batch.pipeline.indexer import Indexer, IndexStats, reconcile
from lawlens.batch.pipeline.raw_store import RawStore
from lawlens.batch.pipeline.repositories import LawRepository
from lawlens.batch.search_index.indexer import SearchIndexer
from lawlens.core.indexes.search import SPEC, ensure_collection
from lawlens.core.lawgo.targets import Target

NAME = SPEC.name


def build_indexer(client: MilvusClient) -> SearchIndexer:
    """컬렉션이 없으면 만들고, 이 색인의 모델로 Indexer 를 만든다 (bge-m3 로딩)."""
    from lawlens.core.encoder import BGEM3Encoder

    ensure_collection(client)
    return SearchIndexer(client, BGEM3Encoder(SPEC.embedding_model, max_length=SPEC.max_length))


def run(
    session: Session,
    store: RawStore,
    indexer: Indexer,
    rebuild: bool = False,
    stats: IndexStats | None = None,
) -> IndexStats:
    """rebuild=True 면 이 색인만 전체 재색인한다 (청킹 · 모델 변경 시).

    원본이 없는 버전이 있으면 재색인을 시작하지 않는다. 색인 상태를 지운 뒤 중간에 멈추면
    무엇을 반영했는지 알 수 없게 되기 때문이다.
    """
    if rebuild:
        missing = LawRepository(session).all_version_keys() - set(store.iter_ids(Target.EFLAW))
        if missing:
            raise RuntimeError(
                f"원본이 없는 법령 버전이 {len(missing)}개라 전체 재색인을 시작하지 않습니다. "
                "먼저 scripts.sync law import-raw 또는 law fill-raw 로 원본을 채우세요."
            )
    state = IndexStateRepository(session, NAME)
    state.migrate_legacy()  # 처음 한 번: 이전 방식(law_version.indexed_*)의 상태를 옮겨 옴
    if rebuild:
        state.reset()
    session.commit()
    return reconcile(session, store, state, indexer, stats)
