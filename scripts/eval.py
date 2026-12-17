"""검색 평가.

  # 평가셋 만들기
  uv run python -m scripts.eval build-expc                 # A: data/raw/expc → eval/datasets/expc.jsonl
  uv run python -m scripts.eval build-synth --n 300        # B: Claude 로 합성 (ANTHROPIC_API_KEY 필요, 유료)

  # 정답 다듬기 (모든 소스 공통): 후보 모으기 → 등급 판정 → 사람 표본으로 검증
  uv run python -m scripts.eval pool eval/datasets/x.jsonl           # → x.pool.jsonl
  uv run python -m scripts.eval judge eval/datasets/x.pool.jsonl     # → x.judged.jsonl (새 정답 평가셋)
  uv run python -m scripts.eval judge-sample eval/datasets/x.pool.jsonl   # → x.human.jsonl
  uv run python -m scripts.eval judge-agree eval/datasets/x.human.jsonl

  # 평가 실행 (결과: eval/reports/<시각>/report.md, items.jsonl)
  uv run python -m scripts.eval run eval/datasets/expc.jsonl eval/datasets/synth.jsonl
  uv run python -m scripts.eval run eval/datasets/expc.jsonl --modes hybrid,dense,sparse --sample 100
  # 색인은 기본이 서비스 설정(SEARCH_INDEX, 기본 search = bge-m3). KURE-v3 색인으로는 --index search_kure
  # 재정렬 후보 40개 안의 recall 까지
  uv run python -m scripts.eval run ... --index search_kure --depth 40
  # 검색은 실행한 날의 현행 법령으로 한다 (과거 시점 검색은 없다)

평가셋 형식은 eval/dataset.py 참고.
"""

import json
import logging
import random
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import typer

from eval.dataset import EvalItem, load_jsonl, resolve_law_ids, save_jsonl
from eval.golden.catalog import LawCatalog, data_snapshot
from eval.scoring.embed_cache import DEFAULT_PATH as EMBED_CACHE
from eval.scoring.embed_cache import EmbeddingCache
from eval.scoring.llm_cache import DEFAULT_PATH as LLM_CACHE
from eval.scoring.runner import TOP, summarize, to_markdown, write_report
from eval.scoring.runner import run as run_eval
from lawlens.common.timeutil import today_kst
from lawlens.core.config import get_settings
from lawlens.core.database import get_sessionmaker
from lawlens.core.indexes.search import SPEC as SEARCH_INDEX
from lawlens.features.search.hybrid import HybridSearcher, SearchMode
from lawlens.features.search.rerank import CrossEncoderReranker, CrossEncoderScorer, LLMReranker

app = typer.Typer(add_completion=False, no_args_is_help=True)
DATASETS = Path("eval/datasets")


def _quiet_logs() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


INDEX_NAMES = ("search", "search_kure")


@contextmanager
def _embedding_cache(service: Any, path: Path | None, refresh: bool) -> Iterator[tuple[Any, Any]]:
    """질의 임베딩을 검색 방식(hybrid/dense/sparse)끼리, 그리고 다음 실행 때도 다시 쓴다.

    색인이 search_kure 면(인코더가 KURE-v3 dense + bge-m3 sparse) sparse 는 bge-m3 캐시(sparse_cache)를
    따로 거쳐, 색인 search(bge-m3) 평가와 같은 값을 쓴다.
    → (질의 임베딩 캐시, sparse 캐시 또는 None)
    """
    from lawlens.core.encoder import DenseSparseEncoder

    typer.echo("검색 모델 불러오는 중…")
    searcher = service.searcher  # 모델 로딩 시간이 첫 문항 지연시간에 섞이지 않게 미리 불러온다
    if not isinstance(searcher, HybridSearcher):
        yield None, None
        return
    original = searcher.encoder
    kure = original if isinstance(original, DenseSparseEncoder) else None
    sparse_cache = None
    if kure is not None:
        from lawlens.core.indexes.search_kure import SPEC as KURE

        bge = kure.sparse
        bge_ns = f"{SEARCH_INDEX.embedding_model}|max_length={getattr(bge, 'max_length', '')}"
        sparse_cache = EmbeddingCache(bge, bge_ns, path, refresh=refresh)
        kure.sparse = sparse_cache
        namespace = (
            f"{KURE.embedding_model}|dim={KURE.dense_dim}|max_length={KURE.max_length}"
            f"|sparse={bge_ns}"
        )
    else:
        namespace = (
            f"{SEARCH_INDEX.embedding_model}|max_length={getattr(original, 'max_length', '')}"
        )
    cache = EmbeddingCache(original, namespace, path, refresh=refresh)
    searcher.encoder = cache
    try:
        yield cache, sparse_cache
    finally:
        searcher.encoder = original
        if kure is not None and sparse_cache is not None:
            kure.sparse = sparse_cache.inner
        cache.close()
        typer.echo(f"질의 임베딩: 캐시 {cache.hits}회, 새로 계산 {cache.misses}회")
        if sparse_cache is not None:
            sparse_cache.close()
            typer.echo(
                f"  sparse(bge-m3): 캐시 {sparse_cache.hits}회, 새로 계산 {sparse_cache.misses}회"
            )


@app.command()
def run(
    datasets: list[Path] = typer.Argument(..., help="평가셋 jsonl (여러 개 가능)"),
    modes: str = typer.Option("hybrid,dense,sparse", help="검색 방식 (쉼표로 조합)"),
    index: str | None = typer.Option(
        None,
        help="검색할 색인: search (law_chunks, bge-m3) · "
        "search_kure (law_chunks_kure3, KURE-v3 dense + bge-m3 sparse). 기본은 서비스 설정(SEARCH_INDEX)",
    ),
    depth: int = typer.Option(
        TOP,
        help=f"검색해 올 조문 수 (기본 {TOP}). 40 이면 recall@40 (재정렬 후보 40개 안에 정답이 드는 비율)도 잰다",
    ),
    sample: int | None = typer.Option(None, help="데이터셋마다 무작위로 이만큼만 (빠른 확인용)"),
    seed: int = typer.Option(0, help="--sample 난수 시드"),
    out: Path = typer.Option(Path("eval/reports"), help="결과 폴더"),
    cache: Path = typer.Option(EMBED_CACHE, help="질의 임베딩 캐시 파일"),
    no_cache: bool = typer.Option(False, "--no-cache", help="질의 임베딩을 파일에 저장하지 않음"),
    refresh_cache: bool = typer.Option(
        False, "--refresh-cache", help="저장된 질의 임베딩을 무시하고 새로 계산해 덮어씀"
    ),
    rewrite: bool = typer.Option(
        False, "--rewrite", help="질의를 법률 용어로 바꿔 쓴 검색어도 함께 검색 (LLM 호출, 유료)"
    ),
    rewrite_n: int = typer.Option(1, help="바꿔 쓴 검색어 개수"),
    extra_weight: float = typer.Option(None, help="바꿔 쓴 질의들의 RRF 몫 (기본: 코드 기본값)"),
    dense_weight: float = typer.Option(None, help="hybrid 의 dense 비중 (기본: 코드 기본값)"),
    rerank: bool = typer.Option(
        False, "--rerank", help="검색 상위 후보를 LLM 으로 다시 줄 세움 (LLM 호출, 유료)"
    ),
    rerank_local: bool = typer.Option(
        False,
        "--rerank-local",
        help="검색 상위 후보를 로컬 cross-encoder(bge-reranker-v2-m3)로 다시 줄 세움 (CPU, 느림)",
    ),
    rerank_top: int = typer.Option(20, help="재정렬할 상위 후보 수"),
    rerank_model: str | None = typer.Option(
        None,
        help="--rerank 에 쓸 모델 (기본: LLM_MODEL). claude-* 는 Anthropic API, claude-code:<모델> 은 Claude Code CLI(구독, API 키 안 씀), 나머지는 OpenAI",
    ),
    rerank_max_length: int = typer.Option(512, help="--rerank-local 의 질의+조문 최대 토큰 수"),
    rerank_mix: float | None = typer.Option(
        None,
        help="--rerank-local 점수를 1차 검색 점수와 섞는 비중 (예: 0.6 = 리랭커 6 : 1차 4, 질의마다 표준화)",
    ),
    threads: int | None = typer.Option(
        None, help="torch 가 쓰는 CPU 코어 수 (기본: 전부). 다른 작업과 같이 돌릴 때 줄인다"
    ),
    llm_offline: bool = typer.Option(
        False,
        "--llm-offline",
        help="저장된 LLM 응답만 씀. 바꿔 쓰기 응답이 하나라도 없으면 시작하지 않음 (비용 0 보장)",
    ),
    rewrite_offline: bool = typer.Option(
        False,
        "--rewrite-offline",
        help="바꿔 쓰기만 저장된 응답으로 (없으면 시작하지 않음). 재정렬은 새로 부를 수 있다",
    ),
    llm_cache: Path = typer.Option(
        LLM_CACHE, help="LLM 응답 저장 파일 (git 에 커밋. 같은 호출은 다시 쓴다)"
    ),
    refresh_llm_cache: bool = typer.Option(
        False,
        "--refresh-llm-cache",
        help="저장된 LLM 응답을 무시하고 새로 호출해 파일 끝에 덧붙임 (이후 새 응답을 씀)",
    ),
) -> None:
    """평가셋으로 검색해 Recall@k · MRR · nDCG 등을 계산한다."""
    _quiet_logs()
    index = index or get_settings().search_index
    if index not in INDEX_NAMES:
        raise typer.BadParameter(f"--index 는 {', '.join(INDEX_NAMES)} 중 하나")
    if depth < TOP:
        raise typer.BadParameter(f"--depth 는 {TOP} 이상")
    if rerank and rerank_local:
        raise typer.BadParameter("--rerank 와 --rerank-local 은 하나만 쓴다")
    if rerank_model and not rerank:
        raise typer.BadParameter("--rerank-model 은 --rerank 와 함께 쓴다")
    if rerank_mix is not None and not rerank_local:
        raise typer.BadParameter("--rerank-mix 는 --rerank-local 과 함께 쓴다")
    if threads:
        import os

        import torch

        os.environ["TOKENIZERS_PARALLELISM"] = "false"  # 토크나이저가 코어를 다 쓰지 않게
        torch.set_num_threads(threads)
    from lawlens.features.search.deps import build_search_service

    mode_list = [SearchMode(m.strip()) for m in modes.split(",") if m.strip()]
    base_date = today_kst()
    loaded: dict[str, list[EvalItem]] = {}
    with get_sessionmaker()() as session:
        catalog = LawCatalog.load(session)
        data = data_snapshot(session)
    for path in datasets:
        items = load_jsonl(path)
        missing = resolve_law_ids(items, catalog.law_id)
        if missing:
            typer.echo(f"{path.name}: 법령명을 찾지 못한 정답 {len(missing)}개 (예: {missing[:3]})")
        if sample and len(items) > sample:
            items = random.Random(seed).sample(items, sample)
        loaded[path.stem] = items
        typer.echo(f"{path.name}: {len(items)}문항")

    service = build_search_service(index)
    # .env 의 SEARCH_REWRITE · SEARCH_RERANK 는 검색 서버용이다. 평가는 옵션으로만 켠다
    # (안 그러면 --rerank 없이도 저장본을 거치지 않고 LLM 을 부르고, 보고서에도 안 남는다)
    service.rewriter = None
    service.reranker = None
    searcher = service.searcher
    if isinstance(searcher, HybridSearcher):
        if extra_weight is not None:
            searcher.extra_weight = extra_weight
        if dense_weight is not None:
            searcher.dense_weight = dense_weight
    cached_llm = rerank_llm = None
    if rewrite:
        from eval.scoring.llm_cache import CachedLLM
        from lawlens.core.llm import get_llm
        from lawlens.features.search.rewrite import QueryRewriter

        rw_offline = llm_offline or rewrite_offline
        cached_llm = CachedLLM(get_llm(), llm_cache, refresh=refresh_llm_cache, offline=rw_offline)
        rw = QueryRewriter(cached_llm, n=rewrite_n)
        service.rewriter = rw
        if rw_offline:
            from lawlens.features.search.rewrite import SYSTEM as REWRITE_SYSTEM

            missing = [
                it.query
                for items in loaded.values()
                for it in items
                if not cached_llm.has(
                    REWRITE_SYSTEM.format(n=rw.n), it.query, rw.max_tokens, rw.reasoning_effort
                )
            ]
            if missing:
                typer.echo(
                    f"저장된 바꿔 쓰기 응답이 없는 질의 {len(missing)}개 (예: {missing[:2]})"
                )
                raise typer.Exit(1)
    if rerank:
        from eval.scoring.llm_cache import CachedLLM
        from lawlens.core.llm import LLM, OpenAILLM, get_llm, make_llm

        base = get_llm()
        inner: LLM
        if rerank_model and rerank_model.startswith("claude-code:"):
            # Claude Code CLI (구독 사용량). API 키를 쓰지 않는다 (eval/golden/claude_code.py)
            from eval.golden.claude_code import ClaudeCodeLLM

            inner = ClaudeCodeLLM(rerank_model.split(":", 1)[1])
        elif rerank_model and rerank_model != base.model:
            inner = make_llm(rerank_model)
        elif isinstance(base, OpenAILLM):
            # 토큰 사용량을 바꿔 쓰기와 따로 세려고 클라이언트만 같이 쓰는 인스턴스를 만든다
            inner = OpenAILLM(base.model, client=base._client)
        else:
            inner = base
        rerank_llm = CachedLLM(inner, llm_cache, refresh=refresh_llm_cache, offline=llm_offline)
        service.reranker = LLMReranker(rerank_llm, top=rerank_top)
    scorer = None
    if rerank_local:
        from eval.scoring.rerank_cache import CachedScorer

        scorer = CachedScorer(CrossEncoderScorer(max_length=rerank_max_length, threads=threads))
        service.reranker = CrossEncoderReranker(scorer, top=rerank_top, mix=rerank_mix)
    llms = [c for c in (cached_llm, rerank_llm) if c is not None]
    caches: list[Any] = [*llms, *([scorer] if scorer is not None else [])]
    try:
        with _embedding_cache(service, None if no_cache else cache, refresh_cache) as (
            embed_cache,
            sparse_cache,
        ):
            results = run_eval(
                loaded,
                service,
                mode_list,
                progress=typer.echo,
                encoder=embed_cache,
                # 처음 실행 때 KURE 질의 임베딩이 캐시된 bge-m3 sparse 를 쓰면 그 시간도 지연시간에 더한다
                caches=[*caches, *([sparse_cache] if sparse_cache is not None else [])],
                depth=depth,
            )
    finally:
        for c in caches:
            c.close()
    summaries = summarize(results)
    config: dict[str, Any] = {
        "datasets": {k: len(v) for k, v in loaded.items()},
        "modes": [m.value for m in mode_list],
        "index": index,
        "embedding_model": SEARCH_INDEX.embedding_model
        if index == "search"
        else "nlpai-lab/KURE-v3 (dense) + BAAI/bge-m3 (sparse)",
        "depth": depth,
        "sample": sample,
        "seed": seed,
        "searched_on": base_date.isoformat(),  # 이날의 현행 법령으로 검색
        "data": data,  # 법령 데이터 상태 (일배치 반영일 · 색인 반영 시각). 다르면 점수 비교에 주의
        "embedding_cache": None if no_cache else str(cache),
    }
    if isinstance(searcher, HybridSearcher):
        config["rrf_k"] = searcher.rrf_k
        config["dense_weight"] = searcher.dense_weight
    if rewrite and cached_llm is not None and service.rewriter is not None:
        inner = cached_llm.inner
        config["rewrite"] = {
            "model": cached_llm.model,
            "n": rewrite_n,
            "extra_weight": getattr(searcher, "extra_weight", None),
            "reasoning_effort": service.rewriter.reasoning_effort,
            "llm_cache": str(llm_cache),
            "cache_hits": cached_llm.hits,
            "new_calls": cached_llm.misses,
            "failures": service.rewriter.failures,
            "input_tokens": getattr(inner, "input_tokens", None),
            "output_tokens": getattr(inner, "output_tokens", None),
        }
        typer.echo(f"질의 바꿔 쓰기: {config['rewrite']}")
    if rerank and rerank_llm is not None and isinstance(service.reranker, LLMReranker):
        inner = rerank_llm.inner
        rr = service.reranker
        config["rerank"] = {
            "model": rerank_llm.model,
            "top": rr.top,
            "max_chars": rr.max_chars,
            "reasoning_effort": rr.reasoning_effort,
            "llm_cache": str(llm_cache),
            "cache_hits": rerank_llm.hits,
            "new_calls": rerank_llm.misses,
            "failures": rr.failures,
            "incomplete": rr.incomplete,
            "input_tokens": getattr(inner, "input_tokens", None),
            "output_tokens": getattr(inner, "output_tokens", None),
        }
        if hasattr(inner, "models"):  # claude-code: 실제로 응답한 모델
            config["rerank"]["served_by"] = sorted(inner.models)
        typer.echo(f"LLM 재정렬: {config['rerank']}")
    if rerank_local and scorer is not None and isinstance(service.reranker, CrossEncoderReranker):
        config["rerank_local"] = {
            "model": scorer.name,
            "top": rerank_top,
            "mix": rerank_mix,
            "threads": threads,
            "cached_pairs": scorer.hit_pairs,
            "new_pairs": scorer.new_pairs,
            "compute_min": round(scorer.compute_ms / 60000, 1),
            "failures": service.reranker.failures,
        }
        typer.echo(f"로컬 재정렬: {config['rerank_local']}")
    report_dir = write_report(results, summaries, out, config)
    typer.echo("\n" + to_markdown(summaries))
    typer.echo(f"\n결과: {report_dir}/report.md")


@app.command("build-expc")
def build_expc(
    raw_dir: Path = typer.Option(None, help="법령해석례 원본 폴더 (기본: data/raw/expc)"),
    min_date: str = typer.Option("20150101", help="이 날짜(YYYYMMDD) 이후 해석례만"),
    output: Path = typer.Option(DATASETS / "expc.jsonl", help="저장 경로"),
) -> None:
    """평가셋 A: 법령해석례 원본으로 만든다. 원본은 먼저 scripts.ingest --target expc 로 받는다."""
    from eval.golden.build_expc import build

    raw = raw_dir or get_settings().raw_dir / "expc"
    if not raw.exists():
        typer.echo(
            f"{raw} 이 없습니다. 먼저: uv run python -m scripts.ingest --target expc --sort ddes --max-pages 5"
        )
        raise typer.Exit(1)
    with get_sessionmaker()() as session:
        catalog = LawCatalog.load(session)
    items, stats = build(raw, catalog, min_date=min_date)
    n = save_jsonl(items, output)
    typer.echo(f"{stats}\n→ {output} ({n}문항 = 해석례 {stats['items']}건 × masked/raw)")


@app.command("build-synth")
def build_synth(
    n: int = typer.Option(300, help="뽑을 조문 수 (조문당 질문 최대 2개)"),
    keep: int = typer.Option(None, help="쓸 수 있는 조문을 표본 순서대로 이만큼만 남김"),
    seed: str = typer.Option("lawlens-eval-v1", help="표본 시드 (같으면 같은 조문)"),
    backend: str = typer.Option(
        "claude",
        help="생성기: claude (Anthropic API, 유료) | codex (Codex CLI) | claude-code (Claude Code CLI, 구독)",
    ),
    model: str = typer.Option(
        None, help="생성 모델 (codex · claude-code. 기본: codex 설정값 / claude-code 는 opus)"
    ),
    workers: int = typer.Option(4, help="동시 요청 수"),
    prefix: str = typer.Option("synth", help="문항 id 앞부분 (다른 생성기 셋과 겹치지 않게)"),
    articles_from: Path = typer.Option(
        None,
        help="표본을 새로 뽑지 않고 이 평가셋의 핵심 정답 조문을 쓴다 (같은 조문으로 생성기만 바꿔 비교)",
    ),
    output: Path = typer.Option(DATASETS / "synth.jsonl", help="저장 경로"),
) -> None:
    """평가셋 B: 현행 조문을 뽑아 질문을 만든다. 정답 seed = 원래 조문 (pool · judge 로 다듬는다).

    조문 본문이 Anthropic API(claude, 유료) 또는 OpenAI(codex, 로그인한 계정 사용량)로 전송된다."""
    from functools import partial

    from eval.golden import build_synth as B

    _quiet_logs()
    if backend == "codex":
        gen = B.generate_codex(model, log_dir=Path(".cache/codex_synth"))
        label = f"codex:{model or 'default'}"
    elif backend == "claude-code":
        cc_model = model or "opus"
        gen = B.generate_claude_code(cc_model, log_dir=Path(".cache/claude_code_synth"))
        label = f"claude-code:{cc_model}"
    elif backend == "claude":
        gen, label = partial(B.generate_one, _anthropic_client()), B.MODEL
    else:
        raise typer.BadParameter(f"backend: {backend}")
    with get_sessionmaker()() as session:
        if articles_from:
            src = load_jsonl(articles_from)
            resolve_law_ids(src, LawCatalog.load(session).law_id)
            want = {
                (g.law_id, g.article_no) for it in src for g in it.gold if g.grade == 2 and g.law_id
            }
            samples = B.load_articles(session, want)
            typer.echo(
                f"{articles_from.name} 핵심 조문 {len(want)}개 중 {len(samples)}개 (현행 본문)"
            )
        else:
            samples = B.sample_articles(session, n, seed)
    typer.echo(f"조문 {len(samples)}개 → {label} 로 질문 생성")
    items, stats = B.build(
        samples,
        gen,
        workers=workers,
        progress=typer.echo,
        keep=keep,
        prefix=prefix,
        generator=label,
    )
    saved = save_jsonl(items, output)
    typer.echo(f"{stats}\n→ {output} ({saved}문항)")


@app.command("rewrite-expc")
def rewrite_expc(
    n: int = typer.Option(50, help="다시 쓸 해석례 수 (해석례당 질의 2개: user · expert)"),
    seed: str = typer.Option("lawlens-rewrite-v1", help="표본 시드 (같으면 같은 해석례)"),
    workers: int = typer.Option(4, help="동시 요청 수"),
    source: Path = typer.Option(DATASETS / "expc.jsonl", help="기존 평가셋 A (정답을 그대로 씀)"),
    output: Path = typer.Option(DATASETS / "expc_rewrite.jsonl", help="저장 경로"),
    answers: Path = typer.Option(
        None, help="API 대신 미리 써 둔 질의 JSON ({해석례 번호: {usable, reason, user, expert}})"
    ),
) -> None:
    """평가셋 A 질의를 Claude 로 다시 쓴다 (유료, 해석례 · 조문 본문이 Anthropic API 로 전송됨).

    --answers 를 주면 API 를 부르지 않고 그 파일의 질의를 같은 유출 검사 · 저장 과정에 넣는다.
    output 옆에 기존 질의와 비교하는 검토 문서(.review.md)도 만든다.
    """
    from functools import partial

    from eval.golden.rewrite_expc import (
        MODEL,
        build,
        from_answers,
        generate_one,
        load_cases,
        review_markdown,
        sample_cases,
    )

    _quiet_logs()
    if answers:
        gen, label = from_answers(answers), str(answers)
    else:
        gen, label = partial(generate_one, _anthropic_client()), MODEL
    raw = get_settings().raw_dir / "expc"
    picked = sample_cases(source, n, seed)
    with get_sessionmaker()() as session:
        cases = load_cases(picked, raw, session)
    typer.echo(f"해석례 {len(cases)}건 → {label} 로 질의 재작성")
    items, review, stats = build(cases, gen, workers=workers, progress=typer.echo)
    saved = save_jsonl(items, output)
    base = output.with_suffix("")
    base.with_suffix(".review.md").write_text(review_markdown(review, stats), "utf-8")
    with base.with_suffix(".review.jsonl").open("w", encoding="utf-8") as f:
        for r in review:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    typer.echo(f"{stats}\n→ {output} ({saved}문항), 검토: {base.with_suffix('.review.md')}")


@app.command()
def scenario(
    per_area: int = typer.Option(6, help="분야마다 만들 상황 수 (분야 15개)"),
    backend: str = typer.Option(
        "codex",
        help="생성기: codex (Codex CLI) | claude-code (Claude Code CLI, 구독 · API 키 안 씀)",
    ),
    model: str = typer.Option(None, help="생성 모델 (기본: codex 설정값 / claude-code 는 opus)"),
    workers: int = typer.Option(3, help="동시 요청 수"),
    prefix: str = typer.Option("scn", help="상황 id 앞부분 (다른 생성기 셋과 겹치지 않게)"),
    output: Path = typer.Option(DATASETS / "scenario.jsonl", help="저장 경로"),
    answers: Path = typer.Option(
        None, help="생성기 대신 저장해 둔 생성 결과 JSON ({분야: [상황...]})"
    ),
) -> None:
    """평가셋 C: 일반인 상황 시나리오를 Codex 로 만든다 (조문을 보여 주지 않음). 정답은 pool · judge 로.

    생성 결과는 <이름>.answers.json 에 저장하고(--answers 로 다시 쓸 수 있음), 법령명 · 조문번호가
    들어간 질의는 빼며, 검토 문서(.review.md)를 만든다."""
    from eval.golden import scenario as S

    _quiet_logs()
    raw = output.with_name(output.name.removesuffix(".jsonl") + ".answers.json")
    if answers:
        gen, label = S.from_answers(answers), str(answers)
    elif backend == "codex":
        gen = S.generate_codex(model, log_dir=Path(".cache/codex_scenario"))
        label = f"codex:{model or 'default'}"
    elif backend == "claude-code":
        cc_model = model or "opus"
        gen = S.generate_claude_code(cc_model, log_dir=Path(".cache/claude_code_scenario"))
        label = f"claude-code:{cc_model}"
    else:
        raise typer.BadParameter(f"backend: {backend}")
    generated = S.generate_all(gen, per_area, workers, typer.echo)
    if not answers:
        raw.write_text(json.dumps(generated, ensure_ascii=False, indent=1) + "\n", "utf-8")
    with get_sessionmaker()() as session:
        names = S.law_names_for_leak(list(LawCatalog.load(session).name_to_id))
    items, stats, review = S.build(generated, names, label, prefix=prefix)
    save_jsonl(items, output)
    md = output.with_name(output.name.removesuffix(".jsonl") + ".review.md")
    md.write_text(S.review_markdown(review, stats), "utf-8")
    typer.echo(f"{stats}\n→ {output}, 생성 결과: {raw}, 검토: {md}")


@app.command()
def pool(
    dataset: Path = typer.Argument(..., help="평가셋 jsonl (질의 + seed 정답)"),
    depth: int = typer.Option(20, help="검색 방식 · 질의마다 상위 몇 개를 모을지"),
    modes: str = typer.Option("hybrid,dense,sparse", help="후보를 모을 검색 방식"),
    need: str = typer.Option(
        "auto", help="정보 요구 설명: expc(해석례 본문) | meta(meta.need) | query(질의) | auto"
    ),
    output: Path = typer.Option(None, help="저장 경로 (기본: <평가셋>.pool.jsonl)"),
    cache: Path = typer.Option(EMBED_CACHE, help="질의 임베딩 캐시 파일"),
) -> None:
    """정답 후보 모으기: 상황마다 여러 검색 방식의 상위 결과 + 기존 정답(seed)을 합친다."""
    from eval.golden import pool as P
    from lawlens.features.search.deps import get_search_service

    _quiet_logs()
    items = load_jsonl(dataset)
    mode_list = [SearchMode(m.strip()) for m in modes.split(",") if m.strip()]
    if need == "auto":
        if all(it.source == "expc" for it in items):
            need = "expc"
        else:
            need = "meta" if all(it.meta.get("need") for it in items) else "query"
    need_fn: P.NeedFn
    if need == "expc":
        need_fn = P.need_from_expc(get_settings().raw_dir / "expc")
    elif need == "meta":
        need_fn = P.need_from_meta
    else:
        need_fn = P.need_from_queries
    out = output or _sibling(dataset, "pool")
    service = get_search_service()
    with get_sessionmaker()() as session:
        resolve_law_ids(items, LawCatalog.load(session).law_id)
        with _embedding_cache(service, cache, False):
            cases, stats = P.build(items, service, session, mode_list, depth, need_fn, typer.echo)
    P.save(cases, out)
    typer.echo(f"{stats}\n→ {out}")


@app.command()
def judge(
    pool_path: Path = typer.Argument(..., help="pool 파일 (*.pool.jsonl)"),
    dataset: Path = typer.Option(None, help="원래 평가셋 (기본: pool 이름에서 .pool 을 뗀 것)"),
    answers: Path = typer.Option(
        None, help='API 대신 미리 판정한 JSON ({상황: {"2": [키], "1": [키]}})'
    ),
    backend: str = typer.Option(
        "claude",
        help="answers 가 없을 때 판정기: claude (Anthropic API, 유료) | codex (Codex CLI)"
        " | claude-code (Claude Code CLI, 구독 · API 키 안 씀)",
    ),
    model: str = typer.Option(None, help="판정 모델 (기본: codex 설정값 / claude-code 는 opus)"),
    tag: str = typer.Option(
        None, help="결과 파일 이름에 붙일 표시 (예: codex → <평가셋>.codex.judgments.jsonl)"
    ),
    workers: int = typer.Option(4, help="동시 요청 수"),
    stop_after: int = typer.Option(
        5, help="연속으로 이만큼 실패하면 멈춘다 (사용량 한도 등). 0 이면 끝까지"
    ),
) -> None:
    """등급 판정 → <평가셋>.judgments.jsonl, .judged.jsonl(새 정답 평가셋), .judge.md(검토 문서).

    answers 가 없으면 backend 로 판정한다. claude 는 Anthropic API (유료), codex 는 로그인한
    Codex CLI 계정의 사용량을 쓴다. 둘 다 상황 설명 · 조문 본문이 외부로 전송된다.
    상황 하나를 판정할 때마다 결과 파일에 저장하고, 이미 판정된 상황은 다시 판정하지 않는다.
    중간에 끊기거나 사용량 한도로 멈추면 같은 명령을 다시 실행해 이어서 한다."""
    from functools import partial

    from eval.golden import judge as J
    from eval.golden.pool import load as load_pool

    _quiet_logs()
    cases = load_pool(pool_path)
    base = _base(pool_path)
    dataset = dataset or base.with_name(base.name + ".jsonl")
    out = base.with_name(f"{base.name}.{tag}") if tag else base
    if answers:
        fn, label = J.from_answers(answers), str(answers)
    elif backend == "codex":
        fn = partial(J.judge_codex, model=model, log_dir=Path(".cache/codex_judge"))
        label = f"codex:{model or 'default'}"
    elif backend == "claude-code":
        cc_model = model or "opus"
        fn = partial(J.judge_claude_code, model=cc_model, log_dir=Path(".cache/claude_code_judge"))
        label = f"claude-code:{cc_model}"
    elif backend == "claude":
        fn, label = partial(J.judge_api, _anthropic_client()), J.MODEL
    else:
        raise typer.BadParameter(f"backend: {backend}")
    jpath = _sibling(out, "judgments")
    done = J.load_judgments(jpath) if jpath.exists() and not answers else {}
    todo = [p for p in cases if p.case not in done]
    n = sum(len(p.candidates) for p in todo)
    typer.echo(f"상황 {len(todo)}개 (이미 판정 {len(done)}개) · 후보 {n}개 → {label} 로 판정")
    saved = dict(done)

    def save(case: str, j: J.Judgments) -> None:
        saved[case] = j
        J.save_judgments(cases, saved, jpath, label)

    judged, jstats = J.judge_all(
        todo, fn, workers=workers, progress=typer.echo, on_judged=save, stop_after=stop_after
    )
    judged = {**done, **judged}
    jstats["cases"], jstats["judged"] = len(cases), len(judged)
    J.save_judgments(cases, judged, jpath, label)
    items = load_jsonl(dataset)
    with get_sessionmaker()() as session:
        resolve_law_ids(items, LawCatalog.load(session).law_id)
    new_items, astats = J.apply(items, cases, judged)
    save_jsonl(new_items, _sibling(out, "judged"))
    md = _sibling(out, "judge").with_suffix(".md")
    md.write_text(J.report_markdown(cases, judged, jstats, astats, label), "utf-8")
    typer.echo(f"{jstats}\n{astats}\n→ {_sibling(out, 'judged')}, 검토: {md}")
    if jstats["errors"]:
        left = len(cases) - len(judged)
        why = "연속 실패로 멈춤" if jstats.get("stopped") else "일부 실패"
        typer.echo(f"{why}: 남은 상황 {left}개. 같은 명령을 다시 실행하면 이어서 판정합니다.")
        raise typer.Exit(1)


@app.command("judge-sample")
def judge_sample(
    pool_path: Path = typer.Argument(..., help="pool 파일"),
    n: int = typer.Option(90, help="표본 수 (판정 등급별로 3분의 1씩)"),
    seed: int = typer.Option(0, help="표본 시드"),
) -> None:
    """사람 판정용 표본 → <평가셋>.human.jsonl. 각 줄의 grade 를 0 · 1 · 2 로 채운 뒤 judge-agree."""
    from eval.golden import judge as J
    from eval.golden.pool import load as load_pool

    base = _base(pool_path)
    rows = J.sample_for_human(
        load_pool(pool_path), J.load_judgments(_sibling(base, "judgments")), n, seed
    )
    out = _sibling(base, "human")
    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    typer.echo(f"{len(rows)}건 → {out}")


@app.command("judge-agree")
def judge_agree(
    human: Path = typer.Argument(..., help="grade 를 채운 *.human.jsonl"),
) -> None:
    """사람 판정과 판정기 판정의 일치도 (정확도 · kappa · 2차 가중 kappa · 관련/무관 kappa)."""
    from eval.golden import judge as J

    base = _base(human)
    rows = [json.loads(ln) for ln in human.open(encoding="utf-8") if ln.strip()]
    result = J.agreement(rows, J.load_judgments(_sibling(base, "judgments")))
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


@app.command("judge-merge")
def judge_merge(
    pool_path: Path = typer.Argument(..., help="pool 파일"),
    a: Path = typer.Option(..., help="판정 A (*.judgments.jsonl). 근거가 얕은 쪽"),
    b: Path = typer.Option(..., help="판정 B (*.judgments.jsonl). 1 차이는 B 를 따른다"),
    overrides: Path = typer.Option(
        None, help="0 ↔ 2 로 갈린 조문을 사람이 정한 JSON ({상황: {키: 등급}})"
    ),
    out: Path = typer.Option(..., help="합친 결과 (answers 형식 JSON). judge --answers 로 넣는다"),
) -> None:
    """두 판정기를 합친다. 같으면 그대로, 1 차이는 seed 면 높은 쪽 · 아니면 B, 0 ↔ 2 는 overrides.

    결과를 judge --answers 로 넣으면 .judgments · .judged · .judge.md 가 만들어진다."""
    from eval.golden import judge as J
    from eval.golden.pool import load as load_pool

    ja, jb = J.load_judgments(a), J.load_judgments(b)
    ov = json.loads(overrides.read_text("utf-8")) if overrides else None
    answers, stats, conflicts = J.merge(load_pool(pool_path), ja, jb, ov)
    out.write_text(json.dumps(answers, ensure_ascii=False, indent=1) + "\n", "utf-8")
    xa = [g for c in sorted(ja.keys() & jb.keys()) for _, g in sorted(ja[c].items())]
    xb = [g for c in sorted(ja.keys() & jb.keys()) for _, g in sorted(jb[c].items())]
    typer.echo(f"kappa(A, B) = {J.kappa(xa, xb):.3f}  가중 = {J.kappa(xa, xb, True):.3f}")
    typer.echo(f"{stats}\n→ {out}")
    unresolved = [c for c in conflicts if c["why"] == "unresolved"]
    for c in unresolved:
        typer.echo(f"미해결 0↔2: {c['case']} {c['key']} {c['law_name']} {c['article_no']}")


@app.command("pool-add")
def pool_add(
    pool_path: Path = typer.Argument(..., help="기존 pool 파일 (*.pool.jsonl.gz)"),
    reports: list[Path] = typer.Option(
        ..., "--report", help="평가 보고서 폴더 (여러 번 줄 수 있음)"
    ),
    final: Path = typer.Option(
        ..., help="기존 최종 판정 (*.judgments.jsonl). 기준점(anchor)을 고를 때만 쓴다"
    ),
    anchors_rel: int = typer.Option(4, help="상황마다 넣을 기준점 중 관련 이상 조문 수"),
    anchors_irr: int = typer.Option(4, help="상황마다 넣을 기준점 중 무관 조문 수"),
    output: Path = typer.Option(..., help="보충 pool 저장 경로 (*.pool.jsonl)"),
) -> None:
    """판정 보충: 보고서 상위 10개 중 pool 에 없던 조문 + 기준점으로 보충 pool 을 만든다.

    보충 pool 을 judge 로 판정한 뒤 pool-combine 으로 기존 pool · 판정과 합친다."""
    from sqlalchemy import text as sql

    from eval.golden import judge as J
    from eval.golden import pool as P
    from eval.golden import supplement as S
    from eval.golden.catalog import article_text

    pool = P.load(pool_path)
    found = S.new_keys(pool, S.report_rows(reports))
    with get_sessionmaker()() as session:
        names: dict[str, str] = dict(session.execute(sql("select law_id, name from law")).all())

        def fetch(law_id: str, article_no: str) -> tuple[str, str] | None:
            t = article_text(session, law_id, article_no)  # 현행 본문
            return (names[law_id], t) if t is not None else None

        cases, stats = S.build_add(
            pool, J.load_judgments(final), found, fetch, anchors_rel, anchors_irr
        )
    P.save(cases, output)
    typer.echo(f"보고서 {len(reports)}개\n{stats}\n→ {output}")


@app.command("pool-combine")
def pool_combine(
    pool_path: Path = typer.Argument(..., help="기존 pool 파일 (*.pool.jsonl.gz)"),
    add: Path = typer.Option(..., help="판정을 마친 보충 pool (pool-add 결과)"),
    tags: list[str] = typer.Option(
        ...,
        "--tag",
        help="합칠 판정기 표시 (예: codex → <기존>.codex.judgments.jsonl + <보충>.codex.judgments.jsonl)",
    ),
    output: Path = typer.Option(..., help="v2 이름 (예: eval/datasets/scenario.v2)"),
) -> None:
    """기존 pool · 판정 + 보충 → <v2>.pool.jsonl(.gz), <v2>.<tag>.judgments.jsonl.

    기존 후보의 등급은 그대로 두고, 기준점을 다시 판정한 결과로 판정 기준이 흔들렸는지 출력한다."""
    import gzip
    import shutil

    from eval.golden import pool as P
    from eval.golden import supplement as S
    from eval.golden.judge import load_judgments

    pool, add_pool = P.load(pool_path), P.load(add)
    old_base, add_base = _base(pool_path), _base(add)
    v2_pool: list[Any] = []
    for tag in tags:
        old_path = old_base.with_name(f"{old_base.name}.{tag}.judgments.jsonl")
        add_path = add_base.with_name(f"{add_base.name}.{tag}.judgments.jsonl")
        v2_pool, v2, anchors = S.combine(
            pool, add_pool, load_judgments(old_path), load_judgments(add_path)
        )
        # 줄마다 원래 판정기 표시(judge)를 남긴다: 기존 후보는 기존 줄, 새 후보는 보충 줄
        rows: dict[tuple[str, str], str] = {}
        for path in (add_path, old_path):  # 기존 줄이 기준점 줄을 덮어쓴다
            for ln in path.open(encoding="utf-8"):
                if ln.strip():
                    r = json.loads(ln)
                    rows[(r["case"], r["key"])] = ln.rstrip("\n")
        out = output.with_name(f"{output.name}.{tag}.judgments.jsonl")
        with out.open("w", encoding="utf-8") as f:
            for p in v2_pool:
                if p.case in v2:
                    for c in p.candidates:
                        f.write(rows[(p.case, c.key)] + "\n")
        n_new = sum(len(j) for j in v2.values()) - sum(
            len(j) for c, j in load_judgments(old_path).items() if c in v2
        )
        typer.echo(f"{tag}: 새 후보 {n_new}개 → {out}")
        typer.echo(f"  기준점: {json.dumps(S.anchor_stats(anchors), ensure_ascii=False)}")
    plain = output.with_name(f"{output.name}.pool.jsonl")
    P.save(v2_pool, plain)
    with plain.open("rb") as src, gzip.open(plain.with_suffix(".jsonl.gz"), "wb") as dst:
        shutil.copyfileobj(src, dst)
    typer.echo(
        f"pool: 상황 {len(v2_pool)}개, 후보 {sum(len(p.candidates) for p in v2_pool)}개 → {plain}(.gz)"
    )


@app.command()
def rescore(
    reports: list[Path] = typer.Argument(..., help="다시 채점할 보고서 폴더"),
    gold: list[Path] = typer.Option(..., "--gold", help="새 정답 평가셋 (*.judged.jsonl, 여러 번)"),
    pools: list[Path] = typer.Option(
        [], "--pool", help="판정된 후보를 알려 줄 pool (주면 상위 10개 중 판정 안 된 비율을 더함)"
    ),
    suffix: str = typer.Option("v2", help="결과 폴더 이름: <보고서>-<suffix>"),
    out: Path = typer.Option(Path("eval/reports"), help="결과 폴더"),
) -> None:
    """저장된 보고서의 상위 10개를 새 정답으로 다시 채점한다. 검색 · LLM 호출을 다시 하지 않는다.

    items.jsonl 에 상위 10개만 있어 recall@20 은 빈칸이다."""
    from eval.golden.pool import load as load_pool
    from eval.scoring.runner import rescore as rescore_rows

    gains: dict[str, dict[str, int]] = {}
    with get_sessionmaker()() as session:
        catalog = LawCatalog.load(session)
    for path in gold:
        items = load_jsonl(path)
        resolve_law_ids(items, catalog.law_id)
        gains.update({it.id: it.gains() for it in items})
    judged: dict[str, set[str]] | None = None
    if pools:
        judged = {}
        for path in pools:
            for p in load_pool(path):
                keys = {c.key for c in p.candidates}
                judged.update({q["id"]: keys for q in p.queries})
    for d in reports:
        rows = [json.loads(ln) for ln in (d / "items.jsonl").open(encoding="utf-8") if ln.strip()]
        results, dropped = rescore_rows(rows, gains, judged)
        config = json.loads((d / "config.json").read_text("utf-8"))
        config = {**config, "rescored_from": str(d), "rescored_gold": [str(g) for g in gold],
                  "rescored_dropped": dropped}  # fmt: skip
        summaries = summarize(results)
        rd = write_report(results, summaries, out, config, name=f"{d.name}-{suffix}")
        typer.echo(f"{d.name}: {len(results)}문항 (정답 없어 뺀 문항 {dropped}) → {rd}")


@app.command()
def split(
    dataset: Path = typer.Argument(..., help="평가셋 jsonl"),
    test: int = typer.Option(60, help="최종 확인용으로 떼어 둘 상황 수"),
    seed: str = typer.Option("lawlens-split-v1", help="분할 시드 (같으면 같은 분할)"),
) -> None:
    """상황 단위로 조정용(.dev)과 최종 확인용(.test)으로 나눈다. user · expert 질의는 같은 쪽에 둔다.

    튜닝(리랭커 등)은 .dev 로만 보고, .test 는 마지막 확인에만 쓴다."""
    import hashlib

    from eval.golden.pool import group_cases

    items = load_jsonl(dataset)
    cases = sorted(
        group_cases(items), key=lambda c: hashlib.md5(f"{seed}:{c}".encode()).hexdigest()
    )
    held = set(cases[:test])
    base = _base(dataset)
    name = dataset.name.removesuffix(".jsonl")
    for part, keep in (("test", True), ("dev", False)):
        out = base.with_name(f"{name}.{part}.jsonl")
        n = save_jsonl([it for it in items if (case_id(it) in held) == keep], out)
        typer.echo(f"{part}: {n}문항 → {out}")


def case_id(item: EvalItem) -> str:
    from eval.golden.pool import case_id as _case_id

    return _case_id(item)


def _base(path: Path) -> Path:
    """eval/datasets/x.pool.jsonl(.gz) → eval/datasets/x"""
    name = path.name.removesuffix(".gz").removesuffix(".jsonl")
    for suffix in (".pool", ".judgments", ".judged", ".human"):
        name = name.removesuffix(suffix)
    return path.with_name(name)


def _sibling(path: Path, kind: str) -> Path:
    """eval/datasets/x(.jsonl) → eval/datasets/x.<kind>.jsonl"""
    base = _base(path)
    return base.with_name(f"{base.name}.{kind}.jsonl")


def _anthropic_client() -> Any:
    import anthropic

    # .env 의 ANTHROPIC_API_KEY 는 SDK 가 직접 읽지 않으므로 설정에서 넘긴다 (없으면 환경변수 · ant 로그인)
    secret = get_settings().anthropic_api_key
    key = secret.get_secret_value() if secret else None
    try:
        return anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    except anthropic.AnthropicError as e:
        typer.echo(
            f"Anthropic 인증 정보가 없습니다 ({e}). .env 에 ANTHROPIC_API_KEY 를 넣어 주세요."
        )
        raise typer.Exit(1) from e


if __name__ == "__main__":
    app()
