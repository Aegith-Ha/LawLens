"""검색 색인 실험: KURE-v3 dense + bge-m3 sparse (law_chunks_kure3).

law_chunks(search.py)와 청크 · 필드 · sparse 벡터가 같고 dense 벡터만 KURE-v3 로 바꾼 컬렉션이다.
임베딩 모델만의 차이를 평가하려고, 다시 청킹하지 않고 law_chunks 를 복사해 만든다
(batch/search_kure_index, 실행은 scripts.sync copy-kure). 일배치(scripts.sync index)는 이 색인을
반영하지 않으므로, law_chunks 가 바뀐 뒤 비교하려면 copy-kure 를 다시 돌린다.

KURE-v3 는 dense 만 내므로 질의의 sparse 벡터는 bge-m3(SPARSE_MODEL)로 만든다.
dense 는 2,048차원 중 앞 1,024차원만 쓴다 (Matryoshka, law_chunks 와 같은 차원).
"""

from lawlens.core.indexes import IndexSpec
from lawlens.core.indexes.search import (
    DENSE_FIELD,
    OUTPUT_FIELDS,
    SPARSE_FIELD,
    index_params,
    schema,
)
from lawlens.core.indexes.search import SPEC as SOURCE

__all__ = [
    "DENSE_FIELD",
    "OUTPUT_FIELDS",
    "SOURCE",
    "SPARSE_FIELD",
    "SPARSE_MODEL",
    "SPEC",
    "index_params",
    "schema",
]

SPEC = IndexSpec(
    name="search_kure",
    collection="law_chunks_kure3",
    embedding_model="nlpai-lab/KURE-v3",
    dense_dim=1024,
    max_length=2048,  # 청크 최대 약 1,530토큰 (표본 3,000개) → 잘리는 청크 없음
)

SPARSE_MODEL = SOURCE.embedding_model  # sparse 벡터는 law_chunks 의 bge-m3 값을 그대로 복사
