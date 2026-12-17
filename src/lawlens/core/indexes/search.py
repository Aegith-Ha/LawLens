"""검색 색인 law_chunks: 조문 청크 + bge-m3 dense · sparse 벡터 (batch/search_index 가 만든다).

유효기간(valid_from, valid_to)으로 현행만 거른다. 필드 · 인덱스는 search_kure(law_chunks_kure3)도 같이 쓴다.
검색 서비스가 읽는 색인은 설정 SEARCH_INDEX 로 고른다 (기본 search = 이 색인).
"""

from pymilvus import DataType, MilvusClient
from pymilvus.milvus_client.index import IndexParams
from pymilvus.orm.schema import CollectionSchema

from lawlens.core.encoder import Encoder
from lawlens.core.indexes import IndexSpec

SPEC = IndexSpec(
    name="search",
    collection="law_chunks",
    embedding_model="BAAI/bge-m3",
    dense_dim=1024,
    max_length=1024,
)


def make_encoder() -> Encoder:
    """이 색인의 모델 (문서 · 질의 공통). bge-m3 를 메모리에 올리므로 무겁다."""
    from lawlens.core.encoder import BGEM3Encoder

    return BGEM3Encoder(SPEC.embedding_model, max_length=SPEC.max_length)


DENSE_FIELD = "dense_vector"
SPARSE_FIELD = "sparse_vector"

OUTPUT_FIELDS = [
    "chunk_id",
    "law_id",
    "mst",
    "version_key",
    "article_id",
    "law_name",
    "law_type",
    "article_no",
    "valid_from",
    "valid_to",
    "text",
]


def schema(dense_dim: int = SPEC.dense_dim) -> CollectionSchema:
    s = MilvusClient.create_schema(auto_id=False, enable_dynamic_field=False)
    s.add_field("chunk_id", DataType.VARCHAR, max_length=128, is_primary=True)
    s.add_field("law_id", DataType.VARCHAR, max_length=32)
    s.add_field("mst", DataType.VARCHAR, max_length=32)
    s.add_field("version_key", DataType.VARCHAR, max_length=48)  # {MST}_{시행일자}
    s.add_field("article_id", DataType.VARCHAR, max_length=96)
    s.add_field("law_name", DataType.VARCHAR, max_length=300)
    s.add_field("law_type", DataType.VARCHAR, max_length=50)
    s.add_field("article_no", DataType.VARCHAR, max_length=24)
    s.add_field("valid_from", DataType.INT64)  # YYYYMMDD, 시행일자
    s.add_field("valid_to", DataType.INT64)  # YYYYMMDD, 다음 버전 시행일 (없으면 99991231)
    s.add_field("text", DataType.VARCHAR, max_length=8192)
    s.add_field(DENSE_FIELD, DataType.FLOAT_VECTOR, dim=dense_dim)
    s.add_field(SPARSE_FIELD, DataType.SPARSE_FLOAT_VECTOR)
    return s


def index_params() -> IndexParams:
    p = MilvusClient.prepare_index_params()
    p.add_index(
        field_name=DENSE_FIELD,
        index_type="HNSW",
        metric_type="COSINE",
        params={"M": 16, "efConstruction": 200},
    )
    p.add_index(
        field_name=SPARSE_FIELD,
        index_type="SPARSE_INVERTED_INDEX",
        metric_type="IP",
    )
    # 필터 · 버전 단위 삭제/갱신에 쓰는 스칼라 필드
    p.add_index(field_name="valid_from", index_type="STL_SORT")
    p.add_index(field_name="valid_to", index_type="STL_SORT")
    p.add_index(field_name="version_key", index_type="INVERTED")
    p.add_index(field_name="law_type", index_type="INVERTED")
    p.add_index(field_name="law_id", index_type="INVERTED")
    return p


def ensure_collection(client: MilvusClient, drop: bool = False, spec: IndexSpec = SPEC) -> bool:
    """collection 이 없으면 만든다. 새로 만들었으면 True.

    spec 은 같은 필드 구성에 모델만 다른 색인(search_kure)이 자기 컬렉션 이름 · 차원을 넘길 때 쓴다.
    """
    if client.has_collection(spec.collection):
        if not drop:
            return False
        client.drop_collection(spec.collection)
    client.create_collection(
        collection_name=spec.collection,
        schema=schema(spec.dense_dim),
        index_params=index_params(),
    )
    return True
