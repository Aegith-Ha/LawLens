from lawlens.core.indexes import search


def test_search_index_schema_builds_offline() -> None:
    names = [f.name for f in search.schema().fields]
    assert names[0] == "chunk_id"
    assert search.DENSE_FIELD in names and search.SPARSE_FIELD in names
    assert {"version_key", "valid_from", "valid_to"} <= set(names)
    assert set(search.OUTPUT_FIELDS) <= set(names)


def test_search_index_spec_matches_current_collection() -> None:
    # 바꾸면 기존 Milvus 컬렉션 · 평가 임베딩 캐시와 맞지 않는다. 새 색인은 새 컬렉션 이름으로.
    assert (search.SPEC.name, search.SPEC.collection) == ("search", "law_chunks")
    assert (search.SPEC.embedding_model, search.SPEC.max_length) == ("BAAI/bge-m3", 1024)


def test_search_kure_index_spec() -> None:
    from lawlens.core.indexes import search_kure

    # 실험 색인은 law_chunks 를 덮지 않고 새 컬렉션에 둔다. 필드는 law_chunks 와 같다.
    assert search_kure.SPEC.collection == "law_chunks_kure3"
    assert search_kure.SPEC.collection != search.SPEC.collection
    assert search_kure.SPEC.name != search.SPEC.name
    assert search_kure.SOURCE == search.SPEC
    dense = next(
        f for f in search_kure.schema(search_kure.SPEC.dense_dim).fields if f.name == "dense_vector"
    )
    assert dense.params["dim"] == search_kure.SPEC.dense_dim == 1024
