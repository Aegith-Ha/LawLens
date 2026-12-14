from datetime import date

from lawlens.features.search.hybrid import build_filter
from lawlens.features.search.query import parse_query


def test_parse_query_structured() -> None:
    pq = parse_query("민법 제750조 관련 판례 2019다12345 알려줘")
    assert pq.is_structured
    assert pq.case_numbers == ["2019다12345"]
    assert pq.article_refs[0].law_name == "민법"
    assert pq.article_refs[0].article_no == "750"


def test_parse_query_enforcement_decree() -> None:
    pq = parse_query("근로기준법 시행령 제23조 내용")
    assert pq.article_refs[0].law_name == "근로기준법 시행령"


def test_parse_query_natural_language() -> None:
    assert not parse_query("집주인이 보증금을 안 돌려줘요").is_structured


def test_build_filter_uses_validity_window() -> None:
    assert build_filter(today=date(2026, 11, 11)) == (
        "valid_from <= 20261111 and valid_to > 20261111"
    )
    assert build_filter(["법률"], today=date(2020, 3, 1)) == (
        'valid_from <= 20200301 and valid_to > 20200301 and law_type in ["법률"]'
    )


def test_fuse_rrf_weights_and_dedup() -> None:
    from lawlens.features.search.hybrid import SearchHit, fuse_rrf

    def hits(*ids: str) -> list[SearchHit]:
        return [SearchHit(chunk_id=i, score=0.0, fields={"id": i}) for i in ids]

    dense, sparse = hits("a", "b", "c"), hits("c", "d")
    # 같은 가중치면 양쪽에 다 나온 c 가 1위
    assert [h.chunk_id for h in fuse_rrf([dense, sparse], [0.5, 0.5], k=30)][0] == "c"
    # dense 쪽을 크게 주면 dense 1위 a 가 1위, 결과에 중복 없음
    out = fuse_rrf([dense, sparse], [0.95, 0.05], k=30, limit=3)
    assert [h.chunk_id for h in out] == ["a", "c", "b"]
    assert out[0].fields == {"id": "a"} and out[0].score > out[1].score
