from typing import Any

from lawlens.batch.search_kure_index.copy import copy_with_dense
from lawlens.core.indexes.search_kure import OUTPUT_FIELDS, SOURCE, SPARSE_FIELD, SPEC


def _row(chunk_id: str) -> dict[str, Any]:
    row: dict[str, Any] = {f: f"{f}-{chunk_id}" for f in OUTPUT_FIELDS}
    row.update(chunk_id=chunk_id, text=f"본문 {chunk_id}", valid_from=20260101, valid_to=99991231)
    row[SPARSE_FIELD] = {1: 0.5}
    row["dense_vector"] = [9.0]  # 원본 dense (복사하면 안 됨)
    return row


def _target(chunk_id: str, valid_to: int = 99991231) -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "dense_vector": [1.0],
        "valid_from": 20260101,
        "valid_to": valid_to,
    }


class _Iter:
    def __init__(self, rows: list[dict[str, Any]], fields: list[str], size: int) -> None:
        self.rows = [{f: r[f] for f in fields} for r in rows]
        self.size = size

    def next(self) -> list[dict[str, Any]]:
        out, self.rows = self.rows[: self.size], self.rows[self.size :]
        return out

    def close(self) -> None:
        pass


class FakeMilvus:
    def __init__(self, source: list[dict[str, Any]], target: list[dict[str, Any]] | None = None):
        self.data = {SOURCE.collection: source}
        if target is not None:
            self.data[SPEC.collection] = target
        self.deleted: list[str] = []

    def has_collection(self, name: str) -> bool:
        return name in self.data

    def drop_collection(self, name: str) -> None:
        del self.data[name]

    def create_collection(self, collection_name: str, **_: Any) -> None:
        self.data[collection_name] = []

    def query(self, collection_name: str, **_: Any) -> list[dict[str, Any]]:
        return [{"count(*)": len(self.data[collection_name])}]

    def query_iterator(
        self, collection_name: str, batch_size: int, output_fields: list[str], **_: Any
    ) -> _Iter:
        return _Iter(self.data[collection_name], output_fields, batch_size)

    def insert(self, collection_name: str, data: list[dict[str, Any]]) -> None:
        assert collection_name == SPEC.collection  # 원본에는 쓰지 않는다
        self.data[collection_name] += data

    def delete(self, collection_name: str, filter: str) -> None:
        assert collection_name == SPEC.collection
        ids = [
            s.strip().strip('"')
            for s in filter.removeprefix("chunk_id in [").removesuffix("]").split(",")
        ]
        self.deleted += ids
        self.data[collection_name] = [
            r for r in self.data[collection_name] if r["chunk_id"] not in ids
        ]

    def upsert(
        self, collection_name: str, data: list[dict[str, Any]], partial_update: bool
    ) -> None:
        assert collection_name == SPEC.collection and partial_update
        new = {d["chunk_id"]: d for d in data}
        for r in self.data[collection_name]:
            r.update(new.get(r["chunk_id"], {}))

    def flush(self, collection_name: str) -> None:
        pass


class FakeEncoder:
    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        self.seen += texts
        return [[float(len(t))] for t in texts]


def test_copy_replaces_only_dense() -> None:
    client = FakeMilvus([_row("a"), _row("b"), _row("c")])
    stats = copy_with_dense(client, FakeEncoder(), batch_size=2)  # type: ignore[arg-type]

    out = client.data[SPEC.collection]
    assert [r["chunk_id"] for r in out] == ["a", "b", "c"]
    assert all(r["dense_vector"] == [float(len(r["text"]))] for r in out)
    assert out[0][SPARSE_FIELD] == {1: 0.5} and out[0]["law_name"] == "law_name-a"
    assert (stats.source, stats.copied, stats.skipped, stats.removed) == (3, 3, 0, 0)


def test_copy_resumes_and_removes_stale() -> None:
    target = [_target("a"), _target("old")]
    client = FakeMilvus([_row("a"), _row("b")], target)
    enc = FakeEncoder()
    stats = copy_with_dense(client, enc)  # type: ignore[arg-type]

    assert enc.seen == ["본문 b"]  # 이미 있는 a 는 다시 임베딩하지 않음
    assert sorted(r["chunk_id"] for r in client.data[SPEC.collection]) == ["a", "b"]
    assert client.deleted == ["old"]
    assert (stats.copied, stats.skipped, stats.removed) == (1, 1, 1)


def test_copy_limit_stops_without_removing() -> None:
    client = FakeMilvus([_row("a"), _row("b"), _row("c")], [_target("old")])
    stats = copy_with_dense(client, FakeEncoder(), batch_size=1, limit=1)  # type: ignore[arg-type]

    assert stats.copied == 1
    assert client.deleted == []  # 끝까지 읽지 않았으면 지우지 않는다


def test_copy_syncs_validity_of_existing_chunks_without_reembedding() -> None:
    # 원본에서 유효기간만 바뀐 청크 (일배치의 update_validity) → 대상도 유효기간만 맞춘다
    client = FakeMilvus([_row("a"), _row("b")], [_target("a", valid_to=20261231), _target("b")])
    enc = FakeEncoder()
    stats = copy_with_dense(client, enc)  # type: ignore[arg-type]

    assert enc.seen == []
    out = {r["chunk_id"]: r for r in client.data[SPEC.collection]}
    assert out["a"]["valid_to"] == 99991231 and out["a"]["dense_vector"] == [1.0]
    assert (stats.copied, stats.skipped, stats.validity_updated) == (0, 2, 1)
