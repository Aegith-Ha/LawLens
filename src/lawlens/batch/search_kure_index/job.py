"""검색 색인(law_chunks_kure3, KURE-v3 dense + bge-m3 sparse) 반영 배치.

실행: uv run python -m scripts.sync index search_kure [--rebuild]

청크는 검색 색인(law_chunks)과 같은 chunker 로 만들고(batch/search_index), 모델만 다르다.
이 색인의 상태는 index_state 의 index_name="search_kure" 에 따로 기록한다.

상태가 하나도 없으면 반영하지 않는다. 상태 없이 반영하면 모든 버전(조문 19만 개)을 다시 임베딩하기
때문이다. 처음에는 scripts.sync copy-kure 로 law_chunks 를 복사하면서 상태도 함께 옮기고,
일부러 처음부터 다시 만들 때만 --rebuild 를 쓴다.
"""

from pymilvus import MilvusClient
from sqlalchemy.orm import Session

from lawlens.batch.pipeline.index_state import IndexStateRepository
from lawlens.batch.pipeline.indexer import Indexer, IndexStats, check_raw_for_rebuild, reconcile
from lawlens.batch.pipeline.raw_store import RawStore
from lawlens.batch.search_index.indexer import SearchIndexer
from lawlens.core.indexes.search import ensure_collection
from lawlens.core.indexes.search_kure import SPEC, make_encoder

NAME = SPEC.name


def build_indexer(client: MilvusClient) -> SearchIndexer:
    """컬렉션이 없으면 만들고, KURE-v3 + bge-m3 로 Indexer 를 만든다 (두 모델 로딩)."""
    ensure_collection(client, spec=SPEC)
    return SearchIndexer(client, make_encoder(), collection=SPEC.collection)


def run(
    session: Session,
    store: RawStore,
    indexer: Indexer,
    rebuild: bool = False,
    stats: IndexStats | None = None,
) -> IndexStats:
    if rebuild:
        check_raw_for_rebuild(session, store)
    state = IndexStateRepository(session, NAME)
    if rebuild:
        state.reset()
    elif not state.count():
        raise RuntimeError(
            f"색인 {NAME} 의 상태(index_state)가 없어 반영하지 않습니다. 모든 버전을 다시 임베딩하게 "
            "되기 때문입니다. scripts.sync copy-kure 로 law_chunks 를 복사해 상태를 맞추거나, "
            f"처음부터 만들려면 scripts.sync index {NAME} --rebuild 를 쓰세요."
        )
    session.commit()
    return reconcile(session, store, state, indexer, stats)
