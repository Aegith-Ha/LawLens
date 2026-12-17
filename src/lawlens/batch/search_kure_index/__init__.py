"""검색 색인(law_chunks_kure3, KURE-v3 dense + bge-m3 sparse) 만들기. 서비스는 SEARCH_INDEX=search_kure 일 때 읽는다.

이 색인의 약속은 core/indexes/search_kure.py 에 있다.
- job.py: 일배치 반영 (scripts.sync index search_kure). 청킹 · Indexer 는 batch/search_index 와 같다.
- copy.py: law_chunks 를 복사하고 dense 만 KURE-v3 로 다시 임베딩 (scripts.sync copy-kure). 처음 만들 때
  다시 청킹하지 않으려고 쓰며, 끝나면 이 색인의 상태를 law_chunks 의 상태로 맞춘다.
"""
