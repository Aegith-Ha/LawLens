"""원본 수집. 법령 · 판례는 PostgreSQL(raw_document)에, 평가셋용 법령해석례(expc)는 data/raw/expc/ 에 저장한다.

예)
  uv run python -m scripts.ingest --query 민법 --max-pages 1          # 현행 법령 (eflaw, nw=3)
  uv run python -m scripts.ingest --query 민법 --nw 1,2,3             # 연혁 · 시행예정 포함
  uv run python -m scripts.ingest --target prec --query 손해배상 --max-pages 1
  uv run python -m scripts.ingest --target expc --sort ddes --max-pages 5   # 최근 법령해석례 500건
"""

import logging

import typer

from lawlens.batch.pipeline.collector import CollectStats, collect
from lawlens.batch.pipeline.raw_store import DbRawStore, FileRawStore, RawStore
from lawlens.core.config import get_settings
from lawlens.core.database import get_sessionmaker, init_db
from lawlens.core.lawgo.client import LawGoClient
from lawlens.core.lawgo.targets import Target
from lawlens.core.logging_setup import setup_logging

app = typer.Typer(add_completion=False)


@app.command()
def main(
    target: Target = typer.Option(Target.EFLAW, help="수집 대상"),
    query: str | None = typer.Option(None, help="검색어 (없으면 전체)"),
    nw: str = typer.Option(
        "3", help="eflaw 전용. 1: 연혁, 2: 시행예정, 3: 현행 (쉼표로 조합, 예: 1,2,3)"
    ),
    sort: str | None = typer.Option(
        None, help="목록 정렬 (lasc/ldes: 이름, dasc/ddes: 날짜, nasc/ndes: 번호)"
    ),
    max_pages: int | None = typer.Option(None, help="최대 페이지 수 (테스트용)"),
    overwrite: bool = typer.Option(False, help="이미 받은 문서도 다시 받기"),
) -> None:
    # 콘솔 + logs/batch/ingest-YYYY-MM-DD.log (JSON 한 줄)
    setup_logging("batch", name="ingest")
    # httpx 는 요청 URL 전체(OC 키 포함)를 INFO 로 남기므로 끈다
    logging.getLogger("httpx").setLevel(logging.WARNING)

    search_params = {"nw": nw} if target is Target.EFLAW else {}
    if sort:
        search_params["sort"] = sort
    settings = get_settings()

    def run(store: RawStore) -> CollectStats:
        with LawGoClient(settings) as client:
            return collect(
                client,
                store,
                target,
                query=query,
                max_pages=max_pages,
                overwrite=overwrite,
                **search_params,
            )

    if target is Target.EXPC:  # 평가 코드(eval/golden)가 파일을 직접 읽는다
        stats = run(FileRawStore(settings.raw_dir))
    else:
        init_db()
        with get_sessionmaker()() as session:
            stats = run(DbRawStore(session, autocommit=True))
    typer.echo(f"{target}: {stats}")


if __name__ == "__main__":
    app()
