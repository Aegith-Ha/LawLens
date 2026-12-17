"""전체 배치 · 일배치 시나리오와 색인 반영 테스트 (가짜 API + SQLite + 가짜 Indexer).

법령 동기화(LawSync)는 PostgreSQL 까지만, 색인은 색인마다 reconcile 로 따로 반영한다.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session

from lawlens.batch.law.sync import LAW_DAILY_JOB, LawSync
from lawlens.batch.pipeline.index_state import IndexStateRepository
from lawlens.batch.pipeline.indexer import IndexStats, reconcile
from lawlens.batch.pipeline.raw_store import DbRawStore, FileRawStore, RawStore, import_files
from lawlens.batch.pipeline.repositories import LawRepository, SyncStateRepository
from lawlens.batch.search_index import job as search_job
from lawlens.batch.search_kure_index import job as kure_job
from lawlens.common.timeutil import MAX_DATE
from lawlens.core.config import Settings
from lawlens.core.database import get_sessionmaker, init_db
from lawlens.core.db_schema import LawRow, RawDocumentRow
from lawlens.core.lawgo.client import LawGoClient
from lawlens.core.lawgo.targets import Target
from lawlens.domain.statute import LawVersion

LAW_ID = "000001"


def law_raw(efyd: str, body: str, rev: str = "일부개정") -> dict[str, Any]:
    return {
        "법령": {
            "기본정보": {
                "법령ID": LAW_ID,
                "법령명_한글": "테스트법",
                "법종구분": {"content": "법률"},
                "시행일자": efyd,
                "공포일자": efyd,
                "제개정구분": rev,
            },
            "조문": {
                "조문단위": [
                    {"조문여부": "조문", "조문번호": "1", "조문내용": f"제1조(목적) {body}"}
                ]
            },
        }
    }


@dataclass
class FakeLawApi:
    """lawSearch.do (eflaw / lsHstInf / delHst) 와 lawService.do (eflaw) 흉내."""

    versions: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    changes: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # regDt → 버전
    deletions: dict[str, list[str]] = field(default_factory=dict)  # delDt → MST
    codes: dict[tuple[str, str], str] = field(default_factory=dict)  # 버전 → 현행연혁코드
    detail_calls: int = 0

    def put(
        self,
        mst: str,
        efyd: str,
        body: str,
        reg_dt: str,
        rev: str = "일부개정",
        code: str | None = None,
    ) -> None:
        self.versions[(mst, efyd)] = law_raw(efyd, body, rev)
        if code:
            self.codes[(mst, efyd)] = code
        self.changes.setdefault(reg_dt, []).append((mst, efyd))

    def delete(self, mst: str, del_dt: str) -> None:
        self.versions = {k: v for k, v in self.versions.items() if k[0] != mst}
        self.deletions.setdefault(del_dt, []).append(mst)

    def handler(self, req: httpx.Request) -> httpx.Response:
        p = req.url.params
        if req.url.path.endswith("lawService.do"):
            self.detail_calls += 1
            raw = self.versions.get((p["MST"], p["efYd"]))
            return httpx.Response(200, json=raw or {"Law": "일치하는 법령이 없습니다."})

        target = p["target"]
        if target == "eflaw":
            keys = list(self.versions)
        elif target == "lsHstInf":
            keys = self.changes.get(p["regDt"], [])
        elif target == "delHst":
            items = [{"일련번호": m, "구분명": "법령"} for m in self.deletions.get(p["delDt"], [])]
            return _list(target, items)
        else:
            raise AssertionError(target)
        items = [{"법령일련번호": m, "시행일자": e} for m, e in keys]
        for it, k in zip(items, keys, strict=True):
            if k in self.codes:
                it["현행연혁코드"] = self.codes[k]
        return _list(target, items)


def _list(target: str, items: list[dict[str, str]]) -> httpx.Response:
    root = {"target": target, "totalCnt": str(len(items)), "law": items}
    return httpx.Response(200, json={"LawSearch": root})


@dataclass
class FakeIndexer:
    calls: list[tuple[Any, ...]] = field(default_factory=list)

    def index_version(self, version: LawVersion, valid_from: date, valid_to: date) -> int:
        self.calls.append(("index", version.version_key, valid_from, valid_to))
        return len(version.articles)

    def update_validity(self, version_key: str, valid_from: date, valid_to: date) -> None:
        self.calls.append(("validity", version_key, valid_from, valid_to))

    def delete_version(self, version_key: str) -> None:
        self.calls.append(("delete", version_key))

    def take(self) -> list[tuple[Any, ...]]:
        out, self.calls = self.calls, []
        return sorted(out, key=str)


@dataclass
class Env:
    api: FakeLawApi
    indexer: FakeIndexer
    session: Session
    sync: LawSync
    store: RawStore

    def index(self, name: str = "search", indexer: FakeIndexer | None = None) -> IndexStats:
        state = IndexStateRepository(self.session, name)
        return reconcile(self.session, self.store, state, indexer or self.indexer)

    def validity(self) -> dict[str, tuple[date, date]]:
        rows = LawRepository(self.session).versions_of_law(LAW_ID)
        return {r.version_key: (r.valid_from, r.valid_to) for r in rows}


@pytest.fixture
def env(tmp_path: Path) -> Iterator[Env]:
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(engine)
    api = FakeLawApi()
    indexer = FakeIndexer()
    settings = Settings(law_api_oc="test", law_api_min_interval=0)
    with (
        get_sessionmaker(engine)() as session,
        LawGoClient(settings, transport=httpx.MockTransport(api.handler)) as client,
    ):
        store = DbRawStore(session)
        sync = LawSync(client, store, session, today=date(2026, 11, 3))
        yield Env(api, indexer, session, sync, store)


def test_daily_handles_amendment_correction_and_deletion(env: Env) -> None:
    api, sync, idx = env.api, env.sync, env.indexer
    d = date

    # 1) 현행 버전 등록
    api.put("1", "20250101", "v1", reg_dt="20261101")
    sync.daily(since=d(2026, 11, 1))
    env.index()
    assert env.validity() == {"1_20250101": (d(2025, 1, 1), MAX_DATE)}
    assert idx.take() == [("index", "1_20250101", d(2025, 1, 1), MAX_DATE)]
    assert SyncStateRepository(env.session).get(LAW_DAILY_JOB) == d(2026, 11, 3)

    # 2) 시행예정 개정 공포 → 직전 버전 valid_to 확정 (재임베딩 없이 유효기간만 갱신)
    api.put("2", "20270101", "v2", reg_dt="20261104")
    sync.today = d(2026, 11, 4)
    stats = sync.daily()
    env.index()  # 마지막 성공일 11/3 - 3일 = 10/31 부터 다시 확인
    assert stats.unchanged == 1  # 11/1 의 버전 1 은 다시 받았지만 그대로
    assert (stats.added, stats.corrected) == (1, 0)
    assert env.validity() == {
        "1_20250101": (d(2025, 1, 1), d(2027, 1, 1)),
        "2_20270101": (d(2027, 1, 1), MAX_DATE),
    }
    assert idx.take() == [
        ("index", "2_20270101", d(2027, 1, 1), MAX_DATE),
        ("validity", "1_20250101", d(2025, 1, 1), d(2027, 1, 1)),
    ]

    # 3) 같은 날 다시 돌려도 아무 변화 없음 (멱등)
    sync.daily()
    env.index()
    assert idx.take() == []

    # 4) 기존 버전 데이터 정정 → 재색인
    api.put("1", "20250101", "v1-정정", reg_dt="20261105")
    sync.today = d(2026, 11, 5)
    stats = sync.daily()
    assert (stats.added, stats.corrected, stats.saved) == (0, 1, 1)
    env.index()
    assert idx.take() == [("index", "1_20250101", d(2025, 1, 1), d(2027, 1, 1))]

    # 5) 시행예정 버전 삭제 → 색인에서도 삭제, 버전 1 은 다시 현행 끝까지 유효
    api.delete("2", del_dt="20261106")
    sync.today = d(2026, 11, 6)
    sync.daily()
    env.index()
    assert env.validity() == {"1_20250101": (d(2025, 1, 1), MAX_DATE)}
    assert idx.take() == [
        ("delete", "2_20270101"),
        ("validity", "1_20250101", d(2025, 1, 1), MAX_DATE),
    ]


def test_daily_repeal(env: Env) -> None:
    env.api.put("1", "20200101", "v1", reg_dt="20261101")
    env.api.put("2", "20261201", "", reg_dt="20261102", rev="폐지")
    env.sync.daily(since=date(2026, 11, 1))
    assert env.validity() == {
        "1_20200101": (date(2020, 1, 1), date(2026, 12, 1)),
        "2_20261201": (date(2026, 12, 1), date(2026, 12, 1)),  # 폐지 이후 현행 없음
    }

    # 폐지 시행일이 지나도 30일 동안은 둔다 (검색은 유효기간으로 거른다)
    env.sync.today = date(2026, 12, 30)
    assert env.sync.daily().expired == 0
    assert env.session.get(LawRow, LAW_ID) is not None

    # 30일이 지나면 법령째 지운다
    env.sync.today = date(2026, 12, 31)
    stats = env.sync.daily()
    assert stats.expired == 2
    assert env.validity() == {}
    assert env.session.get(LawRow, LAW_ID) is None


def test_daily_deletes_versions_whose_validity_ended(env: Env) -> None:
    api, sync, idx = env.api, env.sync, env.indexer
    api.put("1", "20250101", "v1", reg_dt="20261101")
    api.put("2", "20261201", "v2", reg_dt="20261102")  # 시행예정 개정
    sync.daily(since=date(2026, 11, 1))
    env.index()
    idx.take()
    assert set(env.validity()) == {"1_20250101", "2_20261201"}  # 시행예정 버전은 남긴다

    # 개정이 시행된 날: 직전 버전은 효력이 끝났지만 30일 동안은 원본 · 조문 · 색인을 둔다
    sync.today = date(2026, 12, 1)
    assert sync.daily().expired == 0
    assert env.store.exists(Target.EFLAW, "1_20250101")
    env.index()
    assert idx.take() == []

    # 30일이 지나면 원본 · 조문 · 색인까지 지운다
    sync.today = date(2026, 12, 31)
    stats = sync.daily()
    assert stats.expired == 1
    assert env.validity() == {"2_20261201": (date(2026, 12, 1), MAX_DATE)}
    assert not env.store.exists(Target.EFLAW, "1_20250101")
    assert LawRepository(env.session).articles_of_version("1_20250101") == []
    env.index()
    assert idx.take() == [("delete", "1_20250101")]


def test_daily_skips_past_versions(env: Env) -> None:
    """변경이력에 섞여 나오는 연혁(이미 효력이 끝난 버전)은 본문을 받지 않는다."""
    env.api.put("1", "20100101", "옛 버전", reg_dt="20261101", code="연혁")
    env.api.put("2", "20250101", "v2", reg_dt="20261101", code="현행")
    stats = env.sync.daily(since=date(2026, 11, 1))
    assert (stats.past, stats.added) == (1, 1)
    assert env.api.detail_calls == 1
    assert set(env.validity()) == {"2_20250101"}


def test_full_skips_existing_versions(env: Env) -> None:
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.api.put("2", "20270101", "v2", reg_dt="20261101")

    first = env.sync.full()
    assert first.saved == 2
    assert env.index().indexed == 2
    assert SyncStateRepository(env.session).get(LAW_DAILY_JOB) == date(2026, 11, 3)

    calls_before = env.api.detail_calls
    second = env.sync.full()
    assert second.skipped == 2
    assert env.api.detail_calls == calls_before  # 본문 재조회 없음


def test_refetch_finds_correction_missing_from_history(env: Env) -> None:
    """변경이력에 없는 정정은 일배치가 놓치고, 전체를 다시 받으면 잡힌다."""
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.api.put("2", "20270101", "v2", reg_dt="20261101")
    env.sync.full()
    env.index()
    env.indexer.take()
    env.api.changes.clear()
    env.api.versions[("2", "20270101")] = law_raw("20270101", "v2-정정")

    assert env.sync.daily().corrected == 0
    stats = env.sync.full(refetch=True)
    assert (stats.added, stats.corrected, stats.unchanged) == (0, 1, 1)
    env.index()
    assert [c[:2] for c in env.indexer.take()] == [("index", "2_20270101")]  # 같은 버전은 그대로


def test_law_sync_does_not_touch_indexes(env: Env) -> None:
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.sync.full()
    assert env.indexer.calls == []  # 동기화는 PostgreSQL 까지만

    stats = env.index()  # raw 를 다시 파싱해서 색인
    assert stats.indexed == 1
    assert env.indexer.take() == [("index", "1_20250101", date(2025, 1, 1), MAX_DATE)]


def test_indexes_keep_separate_state(env: Env) -> None:
    """한 색인을 반영 · 재색인해도 다른 색인의 상태는 그대로다."""
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.sync.daily(since=date(2026, 11, 1))
    other = FakeIndexer()

    env.index("search")
    assert env.indexer.take() == [("index", "1_20250101", date(2025, 1, 1), MAX_DATE)]
    # 다른 색인은 아직 아무것도 반영하지 않았다
    assert env.index("other", other).indexed == 1
    assert env.index("search").indexed == 0

    # search 만 전체 재색인
    IndexStateRepository(env.session, "search").reset()
    assert env.index("search").indexed == 1
    assert env.index("other", other).indexed == 0


def test_migrate_legacy_state_avoids_reindex(env: Env) -> None:
    """이전 방식(law_version.indexed_*)으로 색인된 버전은 옮겨 온 뒤 다시 색인하지 않는다."""
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.api.put("2", "20270101", "v2", reg_dt="20261101")
    env.sync.daily(since=date(2026, 11, 1))
    repo = LawRepository(env.session)
    for row in repo.versions_of_law(LAW_ID):
        row.indexed_hash = row.content_hash
        row.indexed_valid_from = row.valid_from
        row.indexed_valid_to = row.valid_to if row.version_key == "1_20250101" else None
    env.session.commit()

    state = IndexStateRepository(env.session, "search")
    assert state.migrate_legacy() == 2
    assert state.migrate_legacy() == 0  # 처음 한 번만
    stats = env.index()
    # 유효기간이 비어 있던 버전 2 만 유효기간 갱신, 재임베딩은 없음
    assert (stats.indexed, stats.validity_updated) == (0, 1)
    assert env.indexer.take() == [("validity", "2_20270101", date(2027, 1, 1), MAX_DATE)]


# ── 원본 (raw_document) ─────────────────────────────────


def drop_raw(env: Env) -> None:
    """원본을 파일로 두던 때처럼, 버전은 있고 DB 에 원본은 없는 상태로 만든다."""
    env.session.execute(delete(RawDocumentRow))
    env.session.commit()


def two_versions(env: Env) -> None:
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.api.put("2", "20270101", "v2", reg_dt="20261101")
    env.sync.full()


def test_raw_is_saved_with_version_and_kept_after_deletion(env: Env) -> None:
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.sync.daily(since=date(2026, 11, 1))
    assert env.store.load(Target.EFLAW, "1_20250101") == law_raw("20250101", "v1")

    env.api.delete("1", del_dt="20261103")
    env.sync.daily()
    assert env.validity() == {}
    assert env.store.exists(Target.EFLAW, "1_20250101")  # 원본은 남긴다


def test_parse_failure_does_not_replace_good_raw(env: Env) -> None:
    two_versions(env)
    env.api.versions[("1", "20250101")] = {"법령": {"이상한": "응답"}}
    env.api.versions[("3", "20280101")] = {"법령": {"이상한": "응답"}}
    stats = env.sync.full(refetch=True)
    assert stats.failed == 2
    assert env.store.load(Target.EFLAW, "1_20250101") == law_raw("20250101", "v1")
    assert env.store.load(Target.EFLAW, "3_20280101") == {
        "법령": {"이상한": "응답"}
    }  # 새 문서는 남겨 둠


def test_fill_raw_fetches_only_missing_and_applies_corrections(env: Env) -> None:
    two_versions(env)
    env.index()
    env.indexer.take()
    drop_raw(env)
    env.api.versions[("2", "20270101")] = law_raw("20270101", "v2-정정")

    assert env.sync.fill_raw(limit=1).unchanged == 1  # 내용이 같으면 원본만 저장
    calls = env.api.detail_calls
    assert env.sync.fill_raw().saved == 1
    assert env.api.detail_calls == calls + 1  # 이미 채운 버전은 다시 받지 않는다
    assert env.sync.versions_without_raw() == []
    env.index()
    assert [c[:2] for c in env.indexer.take()] == [("index", "2_20270101")]


def test_daily_fills_missing_raw_of_unchanged_version(env: Env) -> None:
    two_versions(env)
    drop_raw(env)
    assert env.sync.daily(since=date(2026, 11, 1)).unchanged == 2
    assert env.sync.versions_without_raw() == []


def test_rebuild_refuses_to_start_without_all_raw(env: Env) -> None:
    two_versions(env)
    search_job.run(env.session, env.store, env.indexer)
    env.indexer.take()
    drop_raw(env)
    with pytest.raises(RuntimeError, match="2개"):
        search_job.run(env.session, env.store, env.indexer, rebuild=True)
    assert IndexStateRepository(env.session, "search").count() == 2  # 색인 상태는 그대로
    assert env.indexer.take() == []

    env.sync.fill_raw()
    assert search_job.run(env.session, env.store, env.indexer, rebuild=True).indexed == 2


def test_import_files_skips_existing_and_mismatched(env: Env, tmp_path: Path) -> None:
    two_versions(env)
    drop_raw(env)
    files = FileRawStore(tmp_path / "raw")
    files.save(Target.EFLAW, "1_20250101", law_raw("20250101", "v1"))
    files.save(Target.EFLAW, "2_20270101", law_raw("20270101", "예전에 받은 내용"))
    files.save(Target.EFLAW, "9_20200101", law_raw("20200101", "DB 에 없는 버전"))

    stats = import_files(files, env.session, Target.EFLAW)
    assert (stats.listed, stats.saved, stats.mismatched) == (3, 2, 1)
    assert env.sync.versions_without_raw() == ["2_20270101"]
    assert import_files(files, env.session, Target.EFLAW).skipped == 2
    assert files.exists(Target.EFLAW, "1_20250101")  # 파일은 지우지 않는다


def test_kure_index_refuses_to_start_without_state(env: Env) -> None:
    """search_kure 는 상태가 없으면 반영하지 않는다 (모든 버전을 다시 임베딩하게 되므로)."""
    two_versions(env)
    with pytest.raises(RuntimeError, match="copy-kure"):
        kure_job.run(env.session, env.store, env.indexer)
    assert env.indexer.take() == []
    # 일부러 처음부터 만들 때는 --rebuild
    assert kure_job.run(env.session, env.store, env.indexer, rebuild=True).indexed == 2


def test_copied_index_adopts_source_state_and_then_follows_changes(env: Env) -> None:
    """copy-kure 가 끝나면 search 의 상태를 옮겨 와, 다시 임베딩하지 않고 그 뒤 차이만 반영한다."""
    env.api.put("1", "20250101", "v1", reg_dt="20261101")
    env.sync.daily(since=date(2026, 11, 1))
    search_job.run(env.session, env.store, env.indexer)
    env.indexer.take()

    kure = IndexStateRepository(env.session, kure_job.NAME)
    assert kure.copy_from(search_job.NAME) == 1
    env.session.commit()
    assert kure_job.run(env.session, env.store, env.indexer).indexed == 0
    assert env.indexer.take() == []

    # 시행예정 개정 → 두 색인 모두 새 버전 반영 · 직전 버전 유효기간 갱신
    env.api.put("2", "20270101", "v2", reg_dt="20261102")
    env.sync.daily(since=date(2026, 11, 2))
    for job in (search_job, kure_job):
        stats = job.run(env.session, env.store, env.indexer)
        assert (stats.indexed, stats.validity_updated) == (1, 1)
