"""Milvus 색인 정의. 색인 하나 = 파일 하나 (search.py = 검색 기능의 law_chunks).

색인을 쓰는 쪽(features/<기능>)과 만드는 쪽(batch/<색인>_index)이 같이 보는 약속이다:
컬렉션 이름, 필드, 임베딩 모델. 색인마다 청킹 · 모델 · 컬렉션이 달라도 되고, 한 색인을 바꿔도
다른 색인에는 영향이 없다. 색인 상태(무엇을 반영했나)도 index_state 테이블에 색인 이름별로 따로 기록한다.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class IndexSpec:
    name: str  # index_state.index_name
    collection: str  # Milvus collection
    embedding_model: str
    dense_dim: int
    max_length: int  # 임베딩 최대 토큰 수 (문서 · 질의 공통)
