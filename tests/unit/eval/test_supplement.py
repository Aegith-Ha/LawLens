import json
from pathlib import Path

import pytest

from eval.golden import judge as J
from eval.golden import supplement as S
from eval.golden.pool import Candidate, PoolCase
from eval.scoring.runner import rescore


def _pool() -> list[PoolCase]:
    cands = [
        Candidate("L1:2", "L1", "2", "가법", "[가법 제2조]", seed=2),
        Candidate("L1:3", "L1", "3", "가법", "[가법 제3조]"),
        Candidate("L2:5", "L2", "5", "나법", "[나법 제5조]"),
    ]
    queries = [
        {"id": "c-1-user", "type": "u", "query": "q1"},
        {"id": "c-1-short", "type": "s", "query": "q2"},
    ]
    return [
        PoolCase("c-1", "상황", queries, {"L1:2": 2}, cands),
        PoolCase("c-2", "상황2", [{"id": "c-2-user", "type": "u", "query": "q"}], {},
                 [Candidate("L3:1", "L3", "1", "다법", "[다법 제1조]")]),
    ]  # fmt: skip


def _rows() -> list[tuple[str, dict[str, object]]]:
    return [
        ("r1", {"id": "c-1-user", "mode": "hybrid", "retrieved": ["L1:2", "L9:1", "L9:2"]}),
        ("r2", {"id": "c-1-short", "mode": "hybrid", "retrieved": ["L9:1", "L1:3"]}),
        ("r2", {"id": "other-1", "mode": "hybrid", "retrieved": ["L9:9"]}),  # pool 에 없는 문항
        ("r2", {"id": "c-2-user", "mode": "hybrid", "retrieved": ["L3:1"]}),
    ]


def test_new_keys_collects_unjudged_top_results_per_case() -> None:
    found = S.new_keys(_pool(), _rows(), top=10)
    assert found == {"c-1": {"L9:1": ["r1/hybrid@2", "r2/hybrid@1"], "L9:2": ["r1/hybrid@3"]}}
    assert S.new_keys(_pool(), _rows(), top=2) == {"c-1": {"L9:1": ["r1/hybrid@2", "r2/hybrid@1"]}}


def test_build_add_adds_new_candidates_and_anchors() -> None:
    final = {"c-1": {"L1:2": 2, "L1:3": 0, "L2:5": 1}, "c-2": {"L3:1": 2}}
    found = S.new_keys(_pool(), _rows())
    texts = {("L9", "1"): ("구법", "[구법 제1조] 본문")}
    add, stats = S.build_add(_pool(), final, found, lambda lid, no: texts.get((lid, no)), 1, 1)
    assert [p.case for p in add] == ["c-1"]  # 새 후보가 없는 상황은 빠진다
    keys = {c.key: c for c in add[0].candidates}
    assert set(keys) == {"L9:1", "L1:3"} | ({"L1:2"} & set(keys)) | ({"L2:5"} & set(keys))
    assert keys["L9:1"].best_rank == 1 and keys["L9:1"].law_name == "구법"
    assert len(keys) == 3  # 새 1개 (L9:2 는 본문이 없어 뺌) + 관련 1 + 무관 1
    assert stats == {"cases": 1, "new": 1, "anchors": 2, "missing_text": 1, "candidates": 3}


def test_combine_keeps_old_grades_and_reports_anchors() -> None:
    pool = _pool()
    old = {"c-1": {"L1:2": 2, "L1:3": 0, "L2:5": 1}, "c-2": {"L3:1": 2}}
    add = [PoolCase("c-1", "상황", pool[0].queries, pool[0].seeds, [
        Candidate("L9:1", "L9", "1", "구법", "[구법 제1조]"), pool[0].candidates[1]])]  # fmt: skip
    v2_pool, v2, anchors = S.combine(pool, add, old, {"c-1": {"L9:1": 1, "L1:3": 1}})
    assert v2["c-1"] == {
        "L1:2": 2,
        "L1:3": 0,
        "L2:5": 1,
        "L9:1": 1,
    }  # 기준점 L1:3 은 기존 등급 유지
    assert v2["c-2"] == {"L3:1": 2}
    assert anchors == [(0, 1)]
    assert {c.key for c in v2_pool[0].candidates} == {"L1:2", "L1:3", "L2:5", "L9:1"}
    with pytest.raises(ValueError, match="보충 판정이 없는"):
        S.combine(pool, add, old, {})
    st = S.anchor_stats([(0, 0), (2, 2), (1, 0), (0, 0)])
    assert st["n"] == 4 and st["exact"] == 0.75 and st["relevant_rate_old"] == 0.5


def test_from_answers_accepts_judgments_file(tmp_path: Path) -> None:
    pool = _pool()
    path = tmp_path / "x.codex.judgments.jsonl"
    J.save_judgments(pool, {"c-1": {"L1:2": 2, "L1:3": 0, "L2:5": 1}}, path, "codex")
    fn = J.from_answers(path)
    assert fn(pool[0]) == {"L1:2": 2, "L1:3": 0, "L2:5": 1}
    assert fn(pool[1]) is None


def test_rescore_uses_new_gold_and_counts_unjudged() -> None:
    row = {"dataset": "d", "id": "c-1-user", "type": "u", "mode": "hybrid", "query": "q",
           "gold": {"L1:2": 2}, "retrieved": ["L9:1", "L1:2"], "metrics": {}, "took_ms": 5}  # fmt: skip
    old, _ = rescore([row], {"c-1-user": {"L1:2": 2}})
    new, dropped = rescore(
        [row, {**row, "id": "gone"}], {"c-1-user": {"L1:2": 2, "L9:1": 1}}, {"c-1-user": {"L1:2"}}
    )
    assert dropped == 1 and "recall@20" not in new[0].metrics
    assert old[0].metrics["hit@1"] == 0 and new[0].metrics["hit@1"] == 1
    assert new[0].metrics["ndcg@10"] > old[0].metrics["ndcg@10"]
    assert new[0].metrics["unjudged@10"] == 0.5
    assert json.dumps(new[0].gold) == json.dumps({"L1:2": 2, "L9:1": 1})
