from lawlens.core.milvus_schema import DENSE_FIELD, SPARSE_FIELD, law_schema


def test_milvus_schema_builds_offline() -> None:
    names = [f.name for f in law_schema(1024).fields]
    assert names[0] == "chunk_id"
    assert DENSE_FIELD in names and SPARSE_FIELD in names
    assert {"version_key", "valid_from", "valid_to"} <= set(names)
