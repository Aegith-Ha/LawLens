"""Milvus collection 생성 (색인마다).

예) uv run python -m scripts.init_milvus [--drop]
"""

import typer

from lawlens.core.indexes import search, search_kure
from lawlens.core.milvus import get_milvus_client

app = typer.Typer(add_completion=False)


@app.command()
def main(drop: bool = typer.Option(False, help="기존 collection 삭제 후 재생성")) -> None:
    client = get_milvus_client()
    typer.echo(f"Milvus server: {client.get_server_version()}")
    for spec in (search.SPEC, search_kure.SPEC):
        created = search.ensure_collection(client, drop=drop, spec=spec)
        typer.echo(f"{spec.collection}: {'created' if created else 'already exists'}")


if __name__ == "__main__":
    app()
