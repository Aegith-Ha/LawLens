"""폴더 사이 import 방향 (STRUCTURE.md "계층과 의존 방향").

[API]   main, api ──► features/* ──┐
                                   ├──► core, domain ──► common
[배치]  scripts ──► batch/* ───────┘
"""

import re
from pathlib import Path

import pytest

SRC = Path(__file__).parents[2] / "src" / "lawlens"
IMPORT = re.compile(r"^\s*(?:from|import)\s+lawlens\.(\w+)(?:\.(\w+))?", re.M)

# 폴더 → import 하면 안 되는 최상위 폴더
FORBIDDEN = {
    "common": {"core", "domain", "features", "api", "batch", "main"},
    "domain": {"core", "features", "api", "batch", "main"},
    "core": {"features", "api", "batch", "main"},
    "batch": {"features", "api", "main"},
    "features": {"api", "batch", "main"},
    "api": {"features", "batch", "main"},
}


def _imports(path: Path) -> list[tuple[str, str | None]]:
    return IMPORT.findall(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_imports(layer: str) -> None:
    bad = [
        f"{p.relative_to(SRC)} → lawlens.{top}"
        for p in (SRC / layer).rglob("*.py")
        for top, _ in _imports(p)
        if top in FORBIDDEN[layer]
    ]
    assert not bad, bad


# 기능 사이에 허용하는 import (한 방향만): 답변 · Agent 는 검색 기능 위에 올라간다
ALLOWED_FEATURE_IMPORTS = {("answer", "search"), ("agent", "search"), ("agent", "answer")}


def test_features_do_not_import_each_other() -> None:
    bad = []
    for p in (SRC / "features").rglob("*.py"):
        rel = p.relative_to(SRC / "features").parts
        if len(rel) < 2:  # features/__init__.py (ROUTERS 등록)
            continue
        for top, sub in _imports(p):
            if (
                top == "features"
                and sub
                and sub != rel[0]
                and (rel[0], sub) not in ALLOWED_FEATURE_IMPORTS
            ):
                bad.append(f"features/{'/'.join(rel)} → lawlens.features.{sub}")
    assert not bad, bad
