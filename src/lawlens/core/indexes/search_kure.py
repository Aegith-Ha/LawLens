"""검색 색인 law_chunks_kure3: KURE-v3 dense + bge-m3 sparse. 검색 서비스는 SEARCH_INDEX=search_kure 일 때 읽는다.

law_chunks(search.py)와 청크 · 필드 · sparse 벡터가 같고 dense 벡터만 KURE-v3 다. 4차 평가에서
bge-m3 보다 최종 nDCG@10 이 0.03~0.05 높았다 (eval/eval_result/eval_round4).

- 일배치(scripts.sync index)가 law_chunks 와 함께 반영한다 (batch/search_kure_index/job.py).
- 처음 만들 때는 다시 청킹하지 않고 law_chunks 를 복사한다 (scripts.sync copy-kure). 복사가 끝나면
  이 색인의 상태(index_state)를 law_chunks 의 상태로 맞춘다.

KURE-v3 는 dense 만 내므로 sparse 벡터(문서 · 질의)는 bge-m3(SPARSE_MODEL)로 만든다.
dense 는 2,048차원 중 앞 1,024차원만 쓴다 (Matryoshka, law_chunks 와 같은 차원).
"""

from lawlens.core.encoder import Encoder
from lawlens.core.indexes import IndexSpec
from lawlens.core.indexes import search as _source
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
    "make_encoder",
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


def make_encoder() -> Encoder:
    """이 색인의 모델 (문서 · 질의 공통): KURE-v3 dense + bge-m3 sparse. 두 모델을 올리므로 무겁다."""
    from lawlens.core.encoder import DenseSparseEncoder, KUREDenseEncoder

    dense = KUREDenseEncoder(SPEC.embedding_model, dim=SPEC.dense_dim, max_length=SPEC.max_length)
    return DenseSparseEncoder(dense, _source.make_encoder())
