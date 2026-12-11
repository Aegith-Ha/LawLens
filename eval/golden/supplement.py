"""판정 보충 (정답 v2): 평가 보고서의 상위 결과 중 pool 에 없던 조문을 모아 판정하고 기존 판정과 합친다.

pool 은 1차 검색(hybrid · dense · sparse) 상위 10개로 모았기 때문에, 재정렬기처럼 순서를 크게 바꾸는
방식이 위로 올린 조문은 판정되지 않아 오답으로 셌다. 이 모듈은 그 빈 곳을 채운다.

1. new_keys: 보고서(items.jsonl)의 상위 10개 중 pool 에 없는 조문을 상황별로 모은다.
2. build_add: 그 조문 + 기준점(anchor) 으로 보충 pool 을 만든다. 기준점은 이미 판정된 후보에서
   관련 이상 몇 개 · 무관 몇 개를 고른 것이다. 판정자에게 비교 기준을 주고, 다시 판정한 결과를
   기존 판정과 비교해 판정 기준이 흔들렸는지 본다. 기준점의 기존 판정은 바꾸지 않는다.
3. combine: 기존 pool · 판정에 보충 후보 · 판정을 더해 v2 pool · 판정을 만든다.
"""

import json
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from eval.golden.judge import Judgments, kappa
from eval.golden.pool import Candidate, PoolCase, _order

TOP = 10
Fetch = Callable[[str, str], tuple[str, str] | None]  # (law_id, article_no) → (법령명, 본문)


def report_rows(report_dirs: Iterable[Path]) -> Iterable[tuple[str, dict[str, Any]]]:
    for d in report_dirs:
        with (d / "items.jsonl").open(encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    yield d.name, json.loads(ln)


def new_keys(
    pool: list[PoolCase], rows: Iterable[tuple[str, dict[str, Any]]], top: int = TOP
) -> dict[str, dict[str, list[str]]]:
    """→ {상황: {pool 에 없던 조문 키: ["<보고서>/<방식>@<순위>", ...]}}. pool 에 없는 문항은 건너뛴다."""
    case_of = {q["id"]: p.case for p in pool for q in p.queries}
    have = {p.case: {c.key for c in p.candidates} for p in pool}
    out: dict[str, dict[str, list[str]]] = {}
    for stamp, r in rows:
        case = case_of.get(r["id"])
        if case is None:
            continue
        for rank, key in enumerate(r["retrieved"][:top], start=1):
            if key not in have[case]:
                out.setdefault(case, {}).setdefault(key, []).append(f"{stamp}/{r['mode']}@{rank}")
    return out


def _best_rank(found_by: list[str]) -> int:
    return min(int(f.rsplit("@", 1)[1]) for f in found_by)


def build_add(
    pool: list[PoolCase],
    final: dict[str, Judgments],
    found: dict[str, dict[str, list[str]]],
    fetch: Fetch,
    anchors_rel: int = 4,
    anchors_irr: int = 4,
    max_text: int = 2000,
) -> tuple[list[PoolCase], dict[str, Any]]:
    """보충 pool. 상황마다 새 후보 전부 + 기준점(관련 이상 anchors_rel 개, 무관 anchors_irr 개).

    final 은 그 평가셋의 최종 판정(정답을 만든 판정)이다. 기준점을 고를 때만 쓴다."""
    out: list[PoolCase] = []
    stats: Counter[str] = Counter()
    for p in pool:
        keys = found.get(p.case)
        if not keys:
            continue
        new: list[Candidate] = []
        for key, by in sorted(keys.items()):
            law_id, article_no = key.split(":", 1)
            got = fetch(law_id, article_no)
            if got is None:  # 기준 날짜에 없는 조문 (삭제 등): 판정할 수 없다
                stats["missing_text"] += 1
                continue
            name, t = got
            t = t if len(t) <= max_text else t[:max_text] + " …(생략)"
            new.append(Candidate(key, law_id, article_no, name, t, p.seeds.get(key),
                                 _best_rank(by), sorted(by)))  # fmt: skip
        if not new:
            continue
        g = final.get(p.case, {})
        by_hash = sorted(
            (c for c in p.candidates if c.key in g), key=lambda c: _order(c.key, p.case + ":anchor")
        )
        rel = [c for c in by_hash if g[c.key] > 0][:anchors_rel]
        irr = [c for c in by_hash if g[c.key] == 0][:anchors_irr]
        cands = sorted([*new, *rel, *irr], key=lambda c: _order(c.key, p.case))
        out.append(replace(p, candidates=cands))
        stats["cases"] += 1
        stats["new"] += len(new)
        stats["anchors"] += len(rel) + len(irr)
    stats["candidates"] = stats["new"] + stats["anchors"]
    return out, dict(stats)


def combine(
    pool: list[PoolCase],
    add: list[PoolCase],
    old: dict[str, Judgments],
    add_judged: dict[str, Judgments],
) -> tuple[list[PoolCase], dict[str, Judgments], list[tuple[int, int]]]:
    """기존 pool · 판정 + 보충 → (v2 pool, v2 판정, 기준점 (기존 등급, 다시 판정한 등급) 목록).

    기존 후보의 등급은 바꾸지 않는다 (기준점을 다시 판정한 결과는 비교에만 쓴다).
    보충 pool 의 상황이 판정되지 않았으면 ValueError (보충을 끝까지 판정한 뒤 합친다)."""
    adds = {p.case: p for p in add}
    missing = sorted(set(adds) - set(add_judged))
    if missing:
        raise ValueError(f"보충 판정이 없는 상황 {len(missing)}개 (예: {missing[:3]})")
    v2_pool: list[PoolCase] = []
    v2: dict[str, Judgments] = {}
    anchors: list[tuple[int, int]] = []
    for p in pool:
        have = {c.key for c in p.candidates}
        extra = [c for c in adds[p.case].candidates if c.key not in have] if p.case in adds else []
        cands = sorted([*p.candidates, *extra], key=lambda c: _order(c.key, p.case))
        v2_pool.append(replace(p, candidates=cands))
        if p.case not in old:
            continue
        v2[p.case] = dict(old[p.case])
        if p.case in adds:
            for k, g in add_judged[p.case].items():
                if k in have:
                    anchors.append((old[p.case][k], g))
                else:
                    v2[p.case][k] = g
    return v2_pool, v2, anchors


def anchor_stats(pairs: list[tuple[int, int]]) -> dict[str, Any]:
    """기준점: 기존 등급과 다시 판정한 등급의 일치도. 관련 이상 비율이 크게 달라지면 기준이 흔들린 것."""
    a = [x for x, _ in pairs]
    b = [y for _, y in pairs]
    n = len(pairs)
    return {
        "n": n,
        "exact": round(sum(x == y for x, y in pairs) / max(1, n), 3),
        "kappa": round(kappa(a, b), 3),
        "relevant_kappa": round(kappa([min(x, 1) for x in a], [min(y, 1) for y in b]), 3),
        "relevant_rate_old": round(sum(x > 0 for x in a) / max(1, n), 3),
        "relevant_rate_new": round(sum(y > 0 for y in b) / max(1, n), 3),
        "confusion": dict(sorted(Counter(f"{x}→{y}" for x, y in pairs).items())),
    }
