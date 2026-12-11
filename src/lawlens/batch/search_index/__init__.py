"""검색 색인(law_chunks) 만들기: 청킹 · 임베딩 · Milvus 반영.

이 색인의 약속(컬렉션 · 필드 · 모델)은 core/indexes/search.py 에 있고, features/search 가 읽는다.
청킹 방식이나 모델을 바꿔도 다른 색인에는 영향이 없다.
"""
