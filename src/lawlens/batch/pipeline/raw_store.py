"""원본 응답 보관소.

파서가 바뀌어도 API 를 다시 호출하지 않고 재처리할 수 있도록 원본을 그대로 저장한다.

- DbRawStore: PostgreSQL raw_document. 법령 · 판례는 여기에 둔다 (DB 백업만으로 전부 복구).
- FileRawStore: data/raw/{target}/{id}.json. 평가셋을 만들 때만 쓰는 법령해석례(expc)와,
  예전에 파일로 받아 둔 원본을 DB 로 옮길 때 쓴다.
"""

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from lawlens.common.timeutil import now_kst
from lawlens.core.db_schema import LawVersionRow, RawDocumentRow
from lawlens.core.lawgo.targets import Target


class RawMissingError(LookupError):
    """저장된 원본이 없다."""

    def __init__(self, target: Target, doc_id: str) -> None:
        super().__init__(
            f"원본이 없습니다: {target.value} {doc_id} (scripts.sync law fill-raw 로 채웁니다)"
        )


class RawStore(Protocol):
    def exists(self, target: Target, doc_id: str) -> bool: ...
    def save(self, target: Target, doc_id: str, data: dict[str, Any]) -> None: ...
    def load(self, target: Target, doc_id: str) -> dict[str, Any]: ...
    def iter_ids(self, target: Target) -> Iterator[str]: ...


def content_hash(raw: dict[str, Any]) -> str:
    data = json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


class DbRawStore:
    """autocommit=False 면 커밋은 부르는 쪽이 한다 (원본과 파싱 결과를 한 트랜잭션으로 저장)."""

    def __init__(self, session: Session, autocommit: bool = False) -> None:
        self.s = session
        self.autocommit = autocommit

    def exists(self, target: Target, doc_id: str) -> bool:
        q = select(RawDocumentRow.doc_id).where(
            RawDocumentRow.target == target.value, RawDocumentRow.doc_id == doc_id
        )
        return self.s.scalar(q) is not None

    def save(self, target: Target, doc_id: str, data: dict[str, Any]) -> None:
        row = RawDocumentRow(target=target.value, doc_id=doc_id, body=data, fetched_at=now_kst())
        row = self.s.merge(row)
        self.s.flush()
        self.s.expunge(row)  # 원본은 커서 세션에 쌓아 두지 않는다
        if self.autocommit:
            self.s.commit()

    def load(self, target: Target, doc_id: str) -> dict[str, Any]:
        q = select(RawDocumentRow.body).where(
            RawDocumentRow.target == target.value, RawDocumentRow.doc_id == doc_id
        )
        body: dict[str, Any] | None = self.s.scalar(q)
        if body is None:
            raise RawMissingError(target, doc_id)
        return body

    def iter_ids(self, target: Target) -> Iterator[str]:
        q = select(RawDocumentRow.doc_id).where(RawDocumentRow.target == target.value)
        yield from self.s.scalars(q.order_by(RawDocumentRow.doc_id))


class FileRawStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, target: Target, doc_id: str) -> Path:
        return self.root / target.value / f"{doc_id}.json"

    def exists(self, target: Target, doc_id: str) -> bool:
        return self.path(target, doc_id).exists()

    def save(self, target: Target, doc_id: str, data: dict[str, Any]) -> None:
        p = self.path(target, doc_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)

    def load(self, target: Target, doc_id: str) -> dict[str, Any]:
        if not self.exists(target, doc_id):
            raise RawMissingError(target, doc_id)
        data: dict[str, Any] = json.loads(self.path(target, doc_id).read_text(encoding="utf-8"))
        return data

    def iter_ids(self, target: Target) -> Iterator[str]:
        d = self.root / target.value
        if d.exists():
            for p in sorted(d.glob("*.json")):
                yield p.stem


@dataclass
class ImportStats:
    listed: int = 0
    saved: int = 0
    skipped: int = 0  # DB 에 이미 있음
    mismatched: int = 0  # DB 의 법령 버전과 내용이 다름 (옮기지 않음)


def import_files(
    files: FileRawStore, session: Session, target: Target, stats: ImportStats | None = None
) -> ImportStats:
    """파일로 받아 둔 원본을 DB 로 옮긴다. 파일은 지우지 않는다.

    법령은 지금 DB 에 있는 버전의 해시와 비교해, 다른 시점에 받은 파일이면 옮기지 않는다
    (원본과 조문이 서로 다른 내용이 되는 것을 막는다).
    """
    stats = stats or ImportStats()
    store = DbRawStore(session, autocommit=True)
    have = set(store.iter_ids(target))
    for doc_id in files.iter_ids(target):
        stats.listed += 1
        if doc_id in have:
            stats.skipped += 1
            continue
        raw = files.load(target, doc_id)
        if target is Target.EFLAW:
            q = select(LawVersionRow.content_hash).where(LawVersionRow.version_key == doc_id)
            expected = session.scalar(q)
            if expected is not None and expected != content_hash(raw):
                stats.mismatched += 1
                continue
        store.save(target, doc_id, raw)
        stats.saved += 1
    return stats
