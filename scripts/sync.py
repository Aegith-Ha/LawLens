"""동기화 CLI. 법령 데이터(수집 → PostgreSQL)와 Milvus 색인(색인마다)을 나눠 실행한다.

  uv run python -m scripts.sync law full                 # 현행+시행예정 전체 (최초 1회)
  uv run python -m scripts.sync law daily                # 일배치 (cron 으로 매일)
  uv run python -m scripts.sync law daily --since 20261101 --until 20261110

  uv run python -m scripts.sync law import-raw           # 파일로 받아 둔 원본(data/raw)을 DB 로 옮김
  uv run python -m scripts.sync law fill-raw             # 원본이 없는 버전만 API 로 받아 채움

  uv run python -m scripts.sync reference                # 인용 지도 (조문 → 조문 인용, reference 테이블) 다시 만들기

  uv run python -m scripts.sync index                    # 모든 색인: PostgreSQL ↔ Milvus 차이만 반영
  uv run python -m scripts.sync index search             # 검색 색인 law_chunks (bge-m3)만
  uv run python -m scripts.sync index search_kure        # 검색 색인 law_chunks_kure3 (KURE-v3)만
  uv run python -m scripts.sync index search --rebuild   # 그 색인만 전체 재색인 (청킹 · 모델 변경 시)
  uv run python -m scripts.sync copy-kure                # law_chunks 를 law_chunks_kure3 로 복사 (dense 만 KURE-v3) + 색인 상태 맞춤

  uv run python -m scripts.sync prec full|daily          # 판례 (아직 구현 전)

DB 에는 현행과 시행예정 버전만 둔다. law full · daily 는 효력이 끝나고 30일 지난 버전을 지운다.
law full · daily · fill-raw 는 끝나면 인용 지도를 다시 만들고(PostgreSQL 만, 몇 초), 모든 색인을
이어서 반영한다. --no-index 를 주면 색인은 건너뛰고(인용 지도는 만듦), 나중에 index 로 반영한다. law reindex [--all] 은 예전 명령으로 index [--rebuild] 와 같다.

실행할 때마다 batch_run 테이블에 기록이 남고, 관리자 화면(/admin)의 배치 내역에서 본다.

색인은 INDEXES 에 등록한다. 색인마다 batch/<색인>_index/job.py 에 build_indexer() · run() 이 있다.
"""

import gc
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import ModuleType

import typer

from lawlens.batch.law.sync import LawSync, SyncStats
from lawlens.batch.pipeline.indexer import IndexStats
from lawlens.batch.pipeline.raw_store import DbRawStore, FileRawStore, ImportStats, import_files
from lawlens.batch.pipeline.run_log import record_run
from lawlens.batch.reference.build import REFERENCE_JOB, ReferenceStats, build_references
from lawlens.batch.search_index import job as search_index_job
from lawlens.batch.search_kure_index import job as search_kure_index_job
from lawlens.common.timeutil import parse_yyyymmdd, today_kst
from lawlens.core.config import get_settings
from lawlens.core.database import get_sessionmaker, init_db
from lawlens.core.lawgo.client import LawGoClient
from lawlens.core.lawgo.targets import Target
from lawlens.core.logging_setup import setup_logging

# 색인 이름 → 그 색인의 job 모듈 (build_indexer, run)
INDEXES: dict[str, ModuleType] = {
    search_index_job.NAME: search_index_job,
    search_kure_index_job.NAME: search_kure_index_job,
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
        yield LawSync(client, DbRawStore(session), session)


def _run_indexes(names: list[str] | None = None, rebuild: bool = False) -> None:
    """색인마다 따로 반영한다. 한 색인이 실패해도 다른 색인은 계속한다."""
    from lawlens.core.milvus import get_milvus_client

    unknown = set(names or []) - INDEXES.keys()
    if unknown:
        raise typer.BadParameter(f"없는 색인: {sorted(unknown)} (있는 색인: {sorted(INDEXES)})")
    _setup_logging()
    init_db()
    maker = get_sessionmaker()
    client = get_milvus_client(get_settings())
    failed = []
    for name in names or list(INDEXES):
        job = INDEXES[name]
        stats = IndexStats()
        indexer = None
        try:
            with record_run(maker, f"index_{name}", {"rebuild": rebuild}) as run:
                run.stats = stats
                indexer = job.build_indexer(client)
                with maker() as session:
                    job.run(session, DbRawStore(session), indexer, rebuild=rebuild, stats=stats)
            typer.echo(f"색인 {name}: {stats}")
        except Exception:  # 로그와 실행 기록은 record_run 이 남긴다
            typer.echo(f"색인 {name} 실패 (logs/batch 또는 관리자 화면의 배치 내역 참고)", err=True)
            failed.append(name)
        finally:
            # 다음 색인의 모델을 올리기 전에 이 색인의 모델을 내린다 (색인마다 수 GB)
            del indexer
            gc.collect()
    if failed:
        raise typer.Exit(1)


def _run_reference() -> bool:
    """인용 지도를 다시 만든다. 실패하면 False (로그와 실행 기록은 record_run 이 남긴다)."""
    _setup_logging()
    init_db()
    maker = get_sessionmaker()
    stats = ReferenceStats()
    try:
        with record_run(maker, REFERENCE_JOB) as run, maker() as session:
            run.stats = stats
            build_references(session, today_kst(), stats)
    except Exception:
        typer.echo("인용 지도 실패 (logs/batch 또는 관리자 화면의 배치 내역 참고)", err=True)
        return False
    typer.echo(f"인용 지도: {stats}")
    return True


def _after_sync(no_index: bool) -> None:
    """법령을 PostgreSQL 에 반영한 뒤: 인용 지도 → 색인. 인용 지도가 실패해도 색인은 반영한다."""
    ok = _run_reference()
    if not no_index:
        _run_indexes()
    if not ok:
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
    query: str | None = typer.Option(None, help="법령명 검색어 (테스트용, 없으면 전체)"),
    max_pages: int | None = typer.Option(None, help="최대 페이지 수 (테스트용)"),
    refetch: bool = typer.Option(False, help="DB 에 있는 버전도 다시 조회"),
    no_index: bool = typer.Option(False, help="Milvus 색인 반영 생략"),
) -> None:
    """전체 배치 (현행 + 시행예정). 끝나면 인용 지도와 모든 색인을 반영한다."""
    stats = SyncStats()
    params = {"query": query, "max_pages": max_pages, "refetch": refetch}
    with _law_sync() as sync, record_run(get_sessionmaker(), "law_full", params) as run:
        run.stats = stats
        sync.full(query=query, max_pages=max_pages, refetch=refetch, stats=stats)
        typer.echo(stats)
    _after_sync(no_index)


@law_app.command()
def daily(
    since: str | None = typer.Option(None, help="시작일 YYYYMMDD (기본: 마지막 성공일 - 겹침)"),
    until: str | None = typer.Option(None, help="종료일 YYYYMMDD (기본: 오늘)"),
    overlap_days: int = typer.Option(3, help="마지막 성공일 이전 며칠을 다시 확인할지"),
    no_index: bool = typer.Option(False, help="Milvus 색인 반영 생략"),
) -> None:
    """일배치: 법령 변경이력(lsHstInf) + 삭제 데이터(delHst) 반영. 끝나면 인용 지도와 모든 색인을 반영한다."""
    stats = SyncStats()
    first, last = _parse_date(since, "since"), _parse_date(until, "until")
    with _law_sync() as sync:
        start, end = sync.daily_period(first, last, overlap_days)
        params = {"since": start.isoformat(), "until": end.isoformat()}
        with record_run(get_sessionmaker(), "law_daily", params) as run:
            run.stats = stats
            sync.daily(since=start, until=end, stats=stats)
        typer.echo(stats)
    _after_sync(no_index)


@law_app.command("import-raw")
def import_raw(
    raw_dir: Path | None = typer.Option(None, help="원본 폴더 (기본: data/raw)"),
) -> None:
    """파일로 받아 둔 법령 · 판례 원본(JSON)을 DB 로 옮긴다. API 를 부르지 않고, 파일은 지우지 않는다."""
    _setup_logging()
    init_db()
    maker = get_sessionmaker()
    files = FileRawStore(raw_dir or get_settings().raw_dir)
    stats = ImportStats()
    with record_run(maker, "raw_import") as run, maker() as session:
        run.stats = stats
        for target in (Target.EFLAW, Target.PREC):
            import_files(files, session, target, stats)
    typer.echo(stats)


@law_app.command("fill-raw")
def fill_raw(
    limit: int | None = typer.Option(None, help="이만큼만 (시험용)"),
    no_index: bool = typer.Option(False, help="Milvus 색인 반영 생략"),
) -> None:
    """원본이 없는 법령 버전만 API 로 받아 채운다. 그사이 정정된 버전은 조문도 새 내용으로 바뀐다."""
    stats = SyncStats()
    with (
        _law_sync() as sync,
        record_run(get_sessionmaker(), "law_fill_raw", {"limit": limit}) as run,
    ):
        run.stats = stats
        typer.echo(f"원본이 없는 버전: {len(sync.versions_without_raw())}개")
        sync.fill_raw(limit, stats)
        typer.echo(stats)
    if stats.saved:
        _after_sync(no_index)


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


@app.command()
def reference() -> None:
    """인용 지도: 현행 조문 본문의 인용을 해석해 reference 테이블을 다시 만든다 (PostgreSQL 만)."""
    if not _run_reference():
        raise typer.Exit(1)


@app.command("copy-kure")
def copy_kure(
    limit: int | None = typer.Option(None, help="이만큼만 새로 넣고 멈춤 (시험용)"),
    recreate: bool = typer.Option(False, help="law_chunks_kure3 를 지우고 처음부터"),
    batch_size: int = typer.Option(1000, help="원본에서 한 번에 읽을 청크 수"),
) -> None:
    """law_chunks 를 law_chunks_kure3 로 복사하고 dense 만 KURE-v3 로 다시 임베딩한다.

    다시 청킹하지 않고 search_kure 색인을 처음 만들 때 쓴다. 중간에 멈추면 같은 명령으로 이어서 한다.
    끝까지 돌면(--limit 없음) 두 컬렉션이 같아지므로, search_kure 의 색인 상태를 search 의 상태로
    맞춘다. 그 뒤로는 일배치(index)가 두 색인을 따로 반영한다. 일배치와 동시에 돌리지 않는다.
    """
    from lawlens.batch.pipeline.index_state import IndexStateRepository
    from lawlens.batch.search_kure_index.copy import CopyStats, copy_with_dense
    from lawlens.core.encoder import KUREDenseEncoder
    from lawlens.core.indexes.search_kure import SOURCE, SPEC
    from lawlens.core.milvus import get_milvus_client

    setup_logging("batch", name="index_search_kure")
    init_db()
    stats = CopyStats()
    params = {"limit": limit, "recreate": recreate}
    with record_run(get_sessionmaker(), f"index_{SPEC.name}", params) as run:
        run.stats = stats
        encoder = KUREDenseEncoder(
            SPEC.embedding_model, dim=SPEC.dense_dim, max_length=SPEC.max_length
        )
        copy_with_dense(
            get_milvus_client(get_settings()),
            encoder,
            batch_size=batch_size,
            limit=limit,
            recreate=recreate,
            stats=stats,
        )
        if limit is None:
            with get_sessionmaker()() as session:
                adopted = IndexStateRepository(session, SPEC.name).copy_from(SOURCE.name)
                session.commit()
            stats.state_adopted = adopted
            typer.echo(f"색인 상태: {SOURCE.name} 의 {adopted}개 버전을 {SPEC.name} 로 옮김")
    typer.echo(stats)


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
