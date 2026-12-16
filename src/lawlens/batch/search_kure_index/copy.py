"""law_chunks → law_chunks_kure3 복사. 청크 · 필드 · sparse 는 그대로, dense 만 KURE-v3 로 새로 만든다.

- 다시 청킹하지 않고 복사하므로 두 컬렉션의 청크가 같다. 평가 차이가 모델에서만 나온다.
- 이어 하기: 대상에 이미 있는 chunk_id 는 건너뛴다. 중간에 멈추면 같은 명령을 다시 실행한다.
- 끝까지 돌면(limit 없음) 원본에 없는 청크를 대상에서 지워 두 컬렉션을 맞춘다.
- 원본(law_chunks)은 읽기만 한다.
"""

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from pymilvus import MilvusClient

from lawlens.core.indexes.search import ensure_collection
from lawlens.core.indexes.search_kure import (
    DENSE_FIELD,
    OUTPUT_FIELDS,
    SOURCE,
    SPARSE_FIELD,
    SPEC,
)

log = logging.getLogger(__name__)

_DELETE_CHUNK = 1000  # 한 번에 지울 chunk_id 수 (필터 문자열 길이 제한)


class DenseEncoder(Protocol):
    def encode_documents(self, texts: list[str]) -> list[list[float]]: ...


@dataclass
class CopyStats:
    source: int = 0  # 원본에서 읽은 청크
    skipped: int = 0  # 이미 대상에 있어 건너뜀
    copied: int = 0  # 새로 임베딩해 넣음
    removed: int = 0  # 원본에 없어 대상에서 지움


def _iter_rows(
    client: MilvusClient, collection: str, fields: list[str], batch_size: int
) -> Iterator[list[dict[str, Any]]]:
    it = client.query_iterator(
        collection_name=collection, batch_size=batch_size, filter="", output_fields=fields
    )
    try:
        while rows := it.next():
            yield rows
    finally:
        it.close()


def _ids(client: MilvusClient, collection: str) -> set[str]:
    return {
        r["chunk_id"] for rows in _iter_rows(client, collection, ["chunk_id"], 16384) for r in rows
    }


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def copy_with_dense(
    client: MilvusClient,
    encoder: DenseEncoder,
    batch_size: int = 1000,
    limit: int | None = None,
    recreate: bool = False,
    stats: CopyStats | None = None,
) -> CopyStats:
    """원본을 batch_size 개씩 읽어 dense 만 encoder 로 바꿔 대상에 넣는다.

    limit 은 시험용 (새로 넣을 청크 수). recreate 면 대상 컬렉션을 지우고 처음부터 만든다.
    """
    stats = stats or CopyStats()
    created = ensure_collection(client, drop=recreate, spec=SPEC)
    done = set() if created else _ids(client, SPEC.collection)
    total = client.query(collection_name=SOURCE.collection, filter="", output_fields=["count(*)"])[
        0
    ]["count(*)"]
    log.info(
        "%s → %s 복사 시작: 원본 %d개, 대상에 이미 %d개",
        SOURCE.collection,
        SPEC.collection,
        total,
        len(done),
    )
    seen: set[str] = set()
    started = time.perf_counter()
    fields = [*OUTPUT_FIELDS, SPARSE_FIELD]
    for rows in _iter_rows(client, SOURCE.collection, fields, batch_size):
        stats.source += len(rows)
        seen.update(r["chunk_id"] for r in rows)
        todo = [r for r in rows if r["chunk_id"] not in done]
        stats.skipped += len(rows) - len(todo)
        if limit is not None:
            todo = todo[: max(limit - stats.copied, 0)]
        if todo:
            dense = encoder.encode_documents([r["text"] for r in todo])
            data = [
                {**{f: r[f] for f in fields}, DENSE_FIELD: d}
                for r, d in zip(todo, dense, strict=True)
            ]
            client.insert(collection_name=SPEC.collection, data=data)
            stats.copied += len(todo)
            elapsed = time.perf_counter() - started
            left = max(total - stats.source, 0) * elapsed / max(stats.copied, 1)
            log.info(
                "%d/%d 읽음, %d개 넣음, 경과 %.1f분, 남은 시간 약 %.1f분",
                stats.source,
                total,
                stats.copied,
                elapsed / 60,
                left / 60,
            )
        if limit is not None and stats.copied >= limit:
            log.info("limit %d 에 닿아 멈춤 (이어 하려면 다시 실행)", limit)
            return stats

    stale = sorted(done - seen)
    for i in range(0, len(stale), _DELETE_CHUNK):
        part = stale[i : i + _DELETE_CHUNK]
        client.delete(
            collection_name=SPEC.collection,
            filter=f"chunk_id in [{', '.join(_quote(c) for c in part)}]",
        )
    stats.removed = len(stale)
    client.flush(collection_name=SPEC.collection)
    log.info("복사 끝: %s", stats)
    return stats
