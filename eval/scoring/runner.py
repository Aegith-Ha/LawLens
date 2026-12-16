"""평가 실행: 문항마다 검색하고 지표를 계산해 데이터셋 · 유형 · 검색 방식별로 묶는다."""

import json
import subprocess
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from eval.dataset import EvalItem
from eval.scoring.embed_cache import EmbeddingCache
from eval.scoring.metrics import hit_at_k, mean, ndcg_at_k, percentile, recall_at_k, reciprocal_rank
from lawlens.features.search.hybrid import SearchMode
from lawlens.features.search.service import SearchResponse

KS = (1, 5, 10, 20)
TOP = max(KS)


class SavesTime(Protocol):
    """캐시로 아낀 시간(ms). 평가가 검색마다 0 으로 되돌리고, 검색 뒤 took_ms 에 더한다."""

    saved_ms: int


class Service(Protocol):
    def search(
        self,
        query: str,
        limit: int = ...,
        kinds: list[str] | None = ...,
        mode: SearchMode = ...,
    ) -> SearchResponse: ...


@dataclass
class ItemResult:
    dataset: str
    id: str
    type: str
    mode: str
    query: str
    gold: dict[str, int]
    retrieved: list[str]
    metrics: dict[str, float]
    took_ms: int
    exact_count: int = 0
    rewrites: list[str] = field(default_factory=list)


@dataclass
class Summary:
    dataset: str
    type: str
    mode: str
    n: int
    metrics: dict[str, float] = field(default_factory=dict)


def ranking(resp: SearchResponse) -> list[str]:
    """화면에 보이는 순서 그대로: 조문 바로가기 → 관련 조문."""
    return [f"{a.law_id}:{a.article_no}" for a in [*resp.exact, *resp.results]]


def score(retrieved: list[str], gains: dict[str, int], depth: int = TOP) -> dict[str, float]:
    """depth 가 TOP 보다 크면 recall@depth 도 더한다 (재정렬 후보 안에 정답이 드는지)."""
    rel = set(gains)
    ks = [k for k in KS if k > 1] + ([depth] if depth > TOP else [])
    m = {f"recall@{k}": recall_at_k(retrieved, rel, k) for k in ks}
    m["hit@1"] = hit_at_k(retrieved, rel, 1)
    m["hit@10"] = hit_at_k(retrieved, rel, 10)
    m["mrr@10"] = reciprocal_rank(retrieved, rel, 10)
    m["ndcg@10"] = ndcg_at_k(retrieved, gains, 10)
    return m


def run(
    datasets: dict[str, list[EvalItem]],
    service: Service,
    modes: Iterable[SearchMode],
    progress: Callable[[str], None] | None = None,
    encoder: EmbeddingCache | None = None,
    every: int = 10,
    caches: Sequence[SavesTime] = (),
    depth: int = TOP,
) -> list[ItemResult]:
    """encoder · caches(LLM 응답, 재정렬 점수)를 쓰면 캐시로 아낀 시간을 took_ms 에 다시 더해 서비스 기준 지연시간으로 맞춘다.

    depth: 검색해 올 조문 수 (기본 TOP). 크게 주면 recall@depth 를 더 잰다. 검색 후보 수가 limit 에
    따라 늘어나므로 상위 10개 순위도 조금 달라질 수 있다. 비교는 같은 depth 끼리 한다."""
    out: list[ItemResult] = []
    modes = list(modes)
    for name, items in datasets.items():
        started = time.perf_counter()
        for i, it in enumerate(items, start=1):
            gains = it.gains()
            if not gains:
                continue  # 정답을 하나도 law_id 로 못 바꾼 문항
            for mode in modes:
                savers = [c for c in (encoder, *caches) if c is not None]
                for c in savers:
                    c.saved_ms = 0
                resp = service.search(it.query, limit=max(depth, TOP), kinds=it.kinds, mode=mode)
                retrieved = ranking(resp)
                took = resp.took_ms + sum(c.saved_ms for c in savers)
                out.append(
                    ItemResult(
                        dataset=name,
                        id=it.id,
                        type=it.type,
                        mode=mode.value,
                        query=it.query,
                        gold=gains,
                        retrieved=retrieved,
                        metrics=score(retrieved, gains, depth),
                        took_ms=took,
                        exact_count=len(resp.exact),
                        rewrites=list(getattr(resp, "rewrites", [])),
                    )
                )
            if progress and (i % every == 0 or i == len(items)):
                el = time.perf_counter() - started
                eta = el / i * (len(items) - i)
                progress(
                    f"{name}: {i}/{len(items)}  경과 {el / 60:.1f}분, 남은 시간 약 {eta / 60:.1f}분"
                )
    return out


def rescore(
    rows: Iterable[dict[str, Any]],
    gains_by_id: dict[str, dict[str, int]],
    judged_by_id: dict[str, set[str]] | None = None,
) -> tuple[list[ItemResult], int]:
    """저장된 보고서 문항(items.jsonl 의 줄)을 새 정답으로 다시 채점한다. 검색은 다시 하지 않는다.

    items.jsonl 에는 상위 10개만 있으므로 recall@20 은 빼고, judged_by_id(문항 → 판정된 조문 키)를
    주면 상위 10개 중 판정 안 된 비율(unjudged@10)을 더한다. → (결과, 새 정답에 없어 뺀 문항 수)"""
    out: list[ItemResult] = []
    dropped = 0
    for r in rows:
        gains = gains_by_id.get(r["id"])
        if not gains:
            dropped += 1
            continue
        top = r["retrieved"][:10]
        m = score(top, gains)
        del m["recall@20"]
        if judged_by_id is not None:
            judged = judged_by_id.get(r["id"], set())
            m["unjudged@10"] = sum(k not in judged for k in top) / max(1, len(top))
        out.append(
            ItemResult(
                dataset=r["dataset"],
                id=r["id"],
                type=r["type"],
                mode=r["mode"],
                query=r["query"],
                gold=gains,
                retrieved=top,
                metrics=m,
                took_ms=r["took_ms"],
                exact_count=r.get("exact_count", 0),
                rewrites=r.get("rewrites", []),
            )
        )
    return out, dropped


def summarize(results: list[ItemResult]) -> list[Summary]:
    groups: dict[tuple[str, str, str], list[ItemResult]] = defaultdict(list)
    for r in results:
        groups[(r.dataset, "전체", r.mode)].append(r)
        groups[(r.dataset, r.type, r.mode)].append(r)
    out = []
    for (ds, typ, mode), rs in sorted(
        groups.items(), key=lambda kv: (kv[0][0], kv[0][1] != "전체", kv[0][1], kv[0][2])
    ):
        if typ != "전체" and len({r.type for r in results if r.dataset == ds}) == 1:
            continue  # 유형이 하나뿐이면 "전체" 와 같아서 생략
        names = list(rs[0].metrics)
        m = {k: mean([r.metrics[k] for r in rs]) for k in names}
        lat = [float(r.took_ms) for r in rs]
        m["p50_ms"] = percentile(lat, 50)
        m["p95_ms"] = percentile(lat, 95)
        out.append(Summary(ds, typ, mode, len(rs), m))
    return out


COLUMNS = [
    "recall@5",
    "recall@10",
    "recall@20",
    "hit@10",
    "mrr@10",
    "ndcg@10",
    "hit@1",
    "p50_ms",
    "p95_ms",
]


def _fmt(metrics: dict[str, float], c: str) -> str:
    if c not in metrics:
        return "-"
    return f"{metrics[c]:.0f}" if c.endswith("_ms") else f"{metrics[c]:.3f}"


def to_markdown(summaries: list[Summary]) -> str:
    deep = sorted(
        {c for s in summaries for c in s.metrics if c.startswith("recall@") and c not in COLUMNS},
        key=lambda c: int(c.split("@")[1]),
    )
    extra = [c for c in ("unjudged@10",) if any(c in s.metrics for s in summaries)]
    cols = COLUMNS[:3] + deep + COLUMNS[3:] + extra
    head = "| 데이터셋 | 유형 | 방식 | 문항 | " + " | ".join(cols) + " |"
    sep = "|" + "---|" * (4 + len(cols))
    rows = []
    for s in summaries:
        vals = [_fmt(s.metrics, c) for c in cols]
        rows.append(f"| {s.dataset} | {s.type} | {s.mode} | {s.n} | " + " | ".join(vals) + " |")
    return "\n".join([head, sep, *rows])


def _git_commit() -> str:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True)
        return sha + ("-dirty" if dirty.stdout.strip() else "")
    except OSError, subprocess.CalledProcessError:
        return "unknown"


def write_report(
    results: list[ItemResult],
    summaries: list[Summary],
    out_dir: Path,
    config: dict[str, Any],
    name: str | None = None,
) -> Path:
    """out_dir/<name 또는 실행 시각>/ 에 config.json · items.jsonl · report.md 를 쓴다."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = out_dir / (name or stamp)
    d.mkdir(parents=True, exist_ok=True)
    config = {**config, "git": _git_commit(), "created_at": stamp}
    (d / "config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2), "utf-8")
    with (d / "items.jsonl").open("w", encoding="utf-8") as f:
        for r in results:
            row = asdict(r)
            row["retrieved"] = r.retrieved[:10]  # 오답 분석용으로 상위 10개만
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    md = [
        "# 검색 평가 결과",
        "",
        "```json",
        json.dumps(config, ensure_ascii=False, indent=2),
        "```",
        "",
        to_markdown(summaries),
        "",
        "- recall@k: 정답 조문 중 상위 k 안에 든 비율 / mrr@10: 첫 정답 순위의 역수",
        "- hit@10: 정답이 하나라도 상위 10 안에 든 비율 / ndcg@10: 핵심(2)·관련(1) 등급 반영 순위 품질",
        "- hit@1: 1위가 정답인 비율 / p50·p95_ms: 질의당 검색 시간",
        "",
    ]
    (d / "report.md").write_text("\n".join(md), "utf-8")
    return d
