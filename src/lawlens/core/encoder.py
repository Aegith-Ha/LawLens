"""dense + sparse 벡터 인코더.

기본 구현은 bge-m3 (FlagEmbedding). `uv sync --extra ml` 로 설치한다.
"""

from dataclasses import dataclass
from typing import Any, Protocol

SparseVector = dict[int, float]


@dataclass
class Encoded:
    dense: list[list[float]]
    sparse: list[SparseVector]


class Encoder(Protocol):
    dim: int

    def encode_documents(self, texts: list[str]) -> Encoded: ...

    def encode_queries(self, texts: list[str]) -> Encoded: ...


class BGEM3Encoder:
    def __init__(
        self,
        model_name: str = "BAAI/bge-m3",
        use_fp16: bool | None = None,
        batch_size: int = 16,
        max_length: int = 1024,
    ) -> None:
        import torch  # 무거운 의존성이므로 지연 import
        from FlagEmbedding import BGEM3FlagModel

        if use_fp16 is None:
            use_fp16 = torch.cuda.is_available()  # CPU 에서 fp16 은 느리거나 지원되지 않는다
        self._model: Any = BGEM3FlagModel(model_name, use_fp16=use_fp16)
        self.batch_size = batch_size
        self.max_length = max_length
        self.dim = 1024

    def _encode(self, texts: list[str]) -> Encoded:
        out = self._model.encode(
            texts,
            batch_size=self.batch_size,
            max_length=self.max_length,
            return_dense=True,
            return_sparse=True,
        )
        dense = [v.tolist() for v in out["dense_vecs"]]
        sparse = [{int(k): float(w) for k, w in lw.items()} for lw in out["lexical_weights"]]
        return Encoded(dense=dense, sparse=sparse)

    def encode_documents(self, texts: list[str]) -> Encoded:
        return self._encode(texts)

    def encode_queries(self, texts: list[str]) -> Encoded:
        return self._encode(texts)


class DenseOnly(Protocol):
    dim: int

    def encode_documents(self, texts: list[str]) -> list[list[float]]: ...

    def encode_queries(self, texts: list[str]) -> list[list[float]]: ...


class DenseSparseEncoder:
    """dense 와 sparse 를 다른 모델로 만든다 (예: KURE-v3 dense + bge-m3 sparse, 색인 search_kure).

    sparse 쪽 Encoder 가 함께 내는 dense 는 버린다.
    """

    def __init__(self, dense: DenseOnly, sparse: Encoder) -> None:
        self.dense = dense
        self.sparse = sparse
        self.dim = dense.dim

    def encode_documents(self, texts: list[str]) -> Encoded:
        return Encoded(
            dense=self.dense.encode_documents(texts),
            sparse=self.sparse.encode_documents(texts).sparse,
        )

    def encode_queries(self, texts: list[str]) -> Encoded:
        return Encoded(
            dense=self.dense.encode_queries(texts), sparse=self.sparse.encode_queries(texts).sparse
        )


class KUREDenseEncoder:
    """KURE-v3 dense 벡터 (sentence-transformers). sparse 는 만들지 않는다.

    질의 · 문서 prompt("query: " / "passage: ")는 모델 설정에 있어 encode_query · encode_document 가
    붙인다. Matryoshka 모델이라 앞 dim 차원만 잘라 정규화한다. GPU 면 bf16, CPU 면 float32 로 올린다.
    """

    def __init__(
        self,
        model_name: str = "nlpai-lab/KURE-v3",
        dim: int = 1024,
        max_length: int = 2048,
        batch_size: int = 16,
    ) -> None:
        import torch  # 무거운 의존성이므로 지연 import
        from sentence_transformers import SentenceTransformer

        cuda = torch.cuda.is_available()
        self._model: Any = SentenceTransformer(
            model_name,
            device="cuda" if cuda else "cpu",
            # CPU 에서는 float32 가 bf16 보다 빠르다 (질의당 약 450ms vs 550ms, 벡터는 거의 같음)
            model_kwargs={"dtype": torch.bfloat16 if cuda else torch.float32},
            truncate_dim=dim,
        )
        self._model.max_seq_length = max_length
        self.batch_size = batch_size
        self.max_length = max_length
        self.dim = dim

    def _vectors(self, out: Any) -> list[list[float]]:
        return [v.tolist() for v in out]

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return self._vectors(
            self._model.encode_document(
                texts, batch_size=self.batch_size, normalize_embeddings=True
            )
        )

    def encode_queries(self, texts: list[str]) -> list[list[float]]:
        return self._vectors(
            self._model.encode_query(texts, batch_size=self.batch_size, normalize_embeddings=True)
        )
