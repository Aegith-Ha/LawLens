"""동기화 CLI. 법령 데이터(수집 → PostgreSQL)와 Milvus 색인(색인마다)을 나눠 실행한다.

  uv run python -m scripts.sync law full                 # 현행+시행예정 전체 (최초 1회)
  uv run python -m scripts.sync law full --nw 1,2,3      # 연혁까지 전부
  uv run python -m scripts.sync law daily                # 일배치 (cron 으로 매일)
  uv run python -m scripts.sync law daily --since 20261101 --until 20261110

  uv run python -m scripts.sync index                    # 모든 색인: PostgreSQL ↔ Milvus 차이만 반영
  uv run python -m scripts.sync index search             # 검색 색인(law_chunks)만
  uv run python -m scripts.sync index search --rebuild   # 검색 색인만 전체 재색인 (청킹 · 모델 변경 시)

  uv run python -m scripts.sync prec full|daily          # 판례 (아직 구현 전)

law full · daily 는 끝나면 모든 색인을 이어서 반영한다. --no-index 를 주면 PostgreSQL 까지만
반영하고, 나중에 index 로 반영한다. law reindex [--all] 은 예전 명령으로 index [--rebuild] 와 같다.

색인은 INDEXES 에 등록한다. 색인마다 batch/<색인>_index/job.py 에 build_indexer() · run() 이 있다.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from types import ModuleType

import typer

from lawlens.batch.law.sync import LawSync
from lawlens.batch.pipeline.raw_store import RawStore
from lawlens.batch.search_index import job as search_index_job
from lawlens.common.timeutil import parse_yyyymmdd
from lawlens.core.config import get_settings
from lawlens.core.database import get_sessionmaker, init_db
from lawlens.core.lawgo.client import LawGoClient
from lawlens.core.logging_setup import setup_logging

# 색인 이름 → 그 색인의 job 모듈 (build_indexer, run)
INDEXES: dict[str, ModuleType] = {
    search_index_job.NAME: search_index_job,
}

app = typer.Typer(add_completion=False, no_args_is_help=True)
law_app = typer.Typer(no_args_is_help=True, help="법령 (eflaw) 수집 → PostgreSQL")
prec_app = typer.Typer(no_args_is_help=True, help="판례 (prec) - 아직 구현 전")
app.add_typer(law_app, name="law")
app.add_typer(prec_app, name="prec")


def _setup_logging() -> None:
    # 콘솔 + logs/batch/law_sync-YYYY-MM-DD.log (JSON 한 줄)
    setup_logging("batch", name="law_sync")
    # httpx 는 요청 URL 전체(OC 키 포함)를 INFO 로 남기므로 끈다
    logging.getLogger("httpx").setLevel(logging.WARNING)


@contextmanager
def _law_sync() -> Iterator[LawSync]:
    _setup_logging()
    settings = get_settings()
    init_db()
    with get_sessionmaker()() as session, LawGoClient(settings) as client:
        yield LawSync(client, RawStore(settings.raw_dir), session)


def _run_indexes(names: list[str] | None = None, rebuild: bool = False) -> None:
    """색인마다 따로 반영한다. 한 색인이 실패해도 다른 색인은 계속한다."""
    from lawlens.core.milvus import get_milvus_client

    unknown = set(names or []) - INDEXES.keys()
    if unknown:
        raise typer.BadParameter(f"없는 색인: {sorted(unknown)} (있는 색인: {sorted(INDEXES)})")
    _setup_logging()
    settings = get_settings()
    init_db()
    client = get_milvus_client(settings)
    store = RawStore(settings.raw_dir)
    failed = []
    for name in names or list(INDEXES):
        job = INDEXES[name]
        try:
            indexer = job.build_indexer(client)
            with get_sessionmaker()() as session:
                stats = job.run(session, store, indexer, rebuild=rebuild)
            typer.echo(f"색인 {name}: {stats}")
        except Exception:
            logging.getLogger("lawlens.batch").exception("색인 %s 실패", name)
            failed.append(name)
    if failed:
        raise typer.Exit(1)


def _parse_date(value: str | None, name: str) -> date | None:
    if value is None:
        return None
    d = parse_yyyymmdd(value)
    if d is None:
        raise typer.BadParameter(f"{name} 는 YYYYMMDD 형식이어야 합니다: {value}")
    return d


@law_app.command()
def full(
    nw: str = typer.Option("2,3", help="1: 연혁, 2: 시행예정, 3: 현행 (쉼표로 조합)"),
    query: str | None = typer.Option(None, help="법령명 검색어 (테스트용, 없으면 전체)"),
    max_pages: int | None = typer.Option(None, help="최대 페이지 수 (테스트용)"),
    refetch: bool = typer.Option(False, help="DB 에 있는 버전도 다시 조회"),
    no_index: bool = typer.Option(False, help="Milvus 색인 반영 생략"),
) -> None:
    """전체 배치. 끝나면 모든 색인을 반영한다."""
    with _law_sync() as sync:
        typer.echo(sync.full(nw=nw, query=query, max_pages=max_pages, refetch=refetch))
    if not no_index:
        _run_indexes()


@law_app.command()
def daily(
    since: str | None = typer.Option(None, help="시작일 YYYYMMDD (기본: 마지막 성공일 - 겹침)"),
    until: str | None = typer.Option(None, help="종료일 YYYYMMDD (기본: 오늘)"),
    overlap_days: int = typer.Option(3, help="마지막 성공일 이전 며칠을 다시 확인할지"),
    no_index: bool = typer.Option(False, help="Milvus 색인 반영 생략"),
) -> None:
    """일배치: 법령 변경이력(lsHstInf) + 삭제 데이터(delHst) 반영. 끝나면 모든 색인을 반영한다."""
    with _law_sync() as sync:
        typer.echo(
            sync.daily(
                since=_parse_date(since, "since"),
                until=_parse_date(until, "until"),
                overlap_days=overlap_days,
            )
        )
    if not no_index:
        _run_indexes()


@law_app.command()
def reindex(
    all_: bool = typer.Option(False, "--all", help="모든 색인 전체 재색인"),
) -> None:
    """예전 명령. index [--rebuild] 와 같다 (모든 색인)."""
    _run_indexes(rebuild=all_)


@app.command()
def index(
    names: list[str] | None = typer.Argument(None, help="색인 이름 (없으면 전부). 예: search"),
    rebuild: bool = typer.Option(False, help="그 색인만 전체 재색인 (청킹 · 모델 변경 시)"),
) -> None:
    """PostgreSQL ↔ Milvus 색인 차이 반영 (색인마다 따로). API 는 호출하지 않는다."""
    _run_indexes(names, rebuild=rebuild)


def _not_implemented() -> None:
    typer.echo(
        "판례 동기화는 아직 구현되지 않았습니다. 원본만 받으려면 scripts.ingest --target prec"
    )
    raise typer.Exit(1)


@prec_app.command("full")
def prec_full() -> None:
    """판례 전체 배치 (구현 예정)."""
    _not_implemented()


@prec_app.command("daily")
def prec_daily() -> None:
    """판례 일배치 (구현 예정)."""
    _not_implemented()


if __name__ == "__main__":
    app()
