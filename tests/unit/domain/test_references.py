"""조문 인용 해석 (resolve_citations): 인용 표현 → (법령 ID, 조문번호)."""

import pytest

from lawlens.domain.references import (
    LawFamily,
    extract_aliases,
    family_names,
    normalize_law_name,
    resolve_citations,
)

NAMES = {
    "L": "건축법",
    "LD": "건축법 시행령",
    "LR": "건축법 시행규칙",
    "M": "민법",
    "H": "주택법",
    "HD": "주택법 시행령",
}
BY_NAME = {normalize_law_name(n): i for i, n in NAMES.items()}


def family(law_id: str) -> LawFamily:
    law, decree, rule = (BY_NAME.get(normalize_law_name(n)) for n in family_names(NAMES[law_id]))
    return LawFamily(law, decree, rule)


def find_law(name: str) -> str | None:
    return BY_NAME.get(normalize_law_name(name))


def resolve(text: str, law_id: str = "LD") -> list[tuple[str, str | None, str]]:
    return [
        (c.raw, c.law_id, c.article_no) for c in resolve_citations(text, law_id, family, find_law)
    ]


def test_family_names() -> None:
    assert family_names("건축법 시행규칙") == ("건축법", "건축법 시행령", "건축법 시행규칙")
    assert family_names("민법") == ("민법", "민법 시행령", "민법 시행규칙")


@pytest.mark.parametrize(
    ("text", "law_id", "expected"),
    [
        # 이름 없이 쓴 조문은 이 법령
        ("제3조제1항에 따른", "LD", [("제3조제1항", "LD", "3")]),
        # 시행령에서 "법" 은 법, "영" 은 시행령, "규칙" 은 시행규칙
        ("법 제29조제1항 본문에 따라", "LD", [("법 제29조제1항", "L", "29")]),
        ("영 제5조의2에 따른", "LR", [("영 제5조의2", "LD", "5의2")]),
        ("이 규칙 제2조", "LR", [("규칙 제2조", "LR", "2")]),
        ("법 시행령 제5조에 따라", "LR", [("법 시행령 제5조", "LD", "5")]),
        ("시행령 제5조에 따라", "L", [("시행령 제5조", "LD", "5")]),
        # 「」 로 쓴 법령명, 이어지는 인용은 앞 법령을 따름
        (
            "「민법」 제750조 및 제751조",
            "L",
            [("「민법」 제750조", "M", "750"), ("제751조", "M", "751")],
        ),
        # 같은 법 · 동법 = 바로 앞에 이름으로 인용한 법령
        (
            "「주택법」 제2조 및 같은 법 시행령 제3조",
            "L",
            [("「주택법」 제2조", "H", "2"), ("같은 법 시행령 제3조", "HD", "3")],
        ),
        (
            "「주택법」 제2조, 동법 제5조",
            "L",
            [("「주택법」 제2조", "H", "2"), ("동법 제5조", "H", "5")],
        ),
        # 앞에 이름으로 인용한 법령이 없으면 같은 법 = 이 법령 묶음
        ("같은 법 제4조", "LD", [("같은 법 제4조", "L", "4")]),
        # 「」 없이 쓴 법령명
        ("민법 제854조의2제1항", "LR", [("민법 제854조의2제1항", "M", "854의2")]),
        ("건축법시행령 제5조제2항", "H", [("건축법시행령 제5조제2항", "LD", "5")]),
        ("건축법 시행령 제5조", "H", [("건축법 시행령 제5조", "LD", "5")]),
        # 다른 법 개정법률의 부칙, 모르는 법령명은 정하지 않음
        ("법률 제8366호 의료법 전부개정법률 부칙 제9조", "L", [("부칙 제9조", None, "9")]),
        ("「없는법」 제1조 및 제2조", "L", [("「없는법」 제1조", None, "1"), ("제2조", None, "2")]),
    ],
)
def test_resolve_citations(
    text: str, law_id: str, expected: list[tuple[str, str | None, str]]
) -> None:
    assert resolve(text, law_id) == expected


def test_chain_stops_after_unrelated_text() -> None:
    # 앞 인용과 사이에 다른 말이 있으면 이어진 것으로 보지 않는다 → 이 법령
    got = resolve("「민법」 제750조에 따른 손해배상은 제3조에 따라 정한다", "L")
    assert got[1] == ("제3조", "L", "3")


def test_extract_aliases() -> None:
    text = '이 규칙은 「가사소송법」(이하 "법"이라 한다) 및 「고용보험 및 산업재해보상보험의 보험료징수 등에 관한 법률」(이하 “보험료 징수법”이라 한다)'
    assert extract_aliases(text) == {
        "법": "가사소송법",
        "보험료징수법": "고용보험 및 산업재해보상보험의 보험료징수 등에 관한 법률",
    }


def test_aliases_take_priority() -> None:
    # 줄임말 정의가 있으면 "법" · 약칭은 정의한 법령으로
    got = resolve_citations(
        "법 제3조와 보험료징수법 제5조",
        "LR",
        family,
        find_law,
        aliases={"법": "H", "보험료징수법": "M"},
    )
    assert [(c.law_id, c.article_no) for c in got] == [("H", "3"), ("M", "5")]


def test_unnamed_citation_falls_back_to_last_named_law_when_missing() -> None:
    # 괄호 설명으로 이어짐이 끊겨도, 이 법령에 없는 조문이고 앞 법령에 있으면 앞 법령으로
    have = {("M", "750"), ("M", "751"), ("M", "760"), ("L", "3")}
    text = "「민법」 제750조, 제751조(제750조의 경우에 한정한다), 제760조 및 제3조"

    def exists(law_id: str, no: str) -> bool:
        return (law_id, no) in have

    got = resolve_citations(text, "L", family, find_law, exists=exists)
    assert [(c.law_id, c.article_no) for c in got] == [
        ("M", "750"),
        ("M", "751"),
        ("M", "750"),
        ("M", "760"),  # 이 법령(L)에 제760조가 없고 민법에 있음
        ("L", "3"),  # 이 법령에 있으면 그대로
    ]
