"""법령 동기화: 전체 배치 · 일배치. (판례는 batch/precedent/sync.py)

처리 단위는 법령 버전 (MST, 시행일자). 한 버전은 다음 순서로 처리된다.

    본문 조회(eflaw) → 원본 해시 비교 → 파싱 → 원본 · 조문을 한 트랜잭션으로 DB 저장
    → 영향받은 법령의 유효기간 재계산

여기까지가 모든 기능이 같이 쓰는 "법령 데이터"다. Milvus 색인은 색인마다 따로 반영한다
(batch/<색인>_index/job.py, index_state 테이블). 그래서 색인을 바꿔도 이 코드와 다른 색인은 그대로다.

DB 에는 현행과 시행예정 버전만 둔다. 효력이 끝나고 EXPIRE_AFTER_DAYS(30일)가 지난 버전은
배치가 끝날 때 원본 · 조문까지 지운다 (과거 시점 검색은 하지 않는다). 검색은 유효기간 조건으로
효력이 끝난 버전을 바로 거르므로, 늦게 지워도 결과는 같다. 30일을 두는 것은 잘못 끝난 것으로
처리된 버전(시행예정 버전의 시행일 연기 · 취소 등)을 API 를 다시 부르지 않고 되살릴 수 있게 하려는 것이다. 시행예정 버전은 시행일이 오면
이벤트 없이 현행이 되어야 하므로 남긴다.

법이 바뀌는 경우별 처리
    1. 개정·제정 공포      lsHstInf(regDt) 에 새 버전이 나옴 → 저장, 직전 버전 valid_to 확정
    2. 시행일 도래          이벤트 없음. 유효기간 [valid_from, valid_to) 필터로 자동 반영하고,
                           효력이 끝난 직전 버전은 30일 뒤 배치에서 지운다
    3. 기존 버전 데이터 정정 lsHstInf 에 버전이 다시 나옴 → 해시가 바뀌었으면 재저장 (색인이 재색인)
    4. 데이터 삭제          delHst(knd=1, delDt) → 해당 MST 의 버전 삭제
    5. 폐지                1 과 같음. 폐지 버전은 빈 유효기간이라 시행일이 지나면 법령째 지워진다
    lsHstInf 에는 연혁(이미 효력이 끝난 버전)도 섞여 나온다. 이런 버전은 본문을 받지 않는다.

모든 단계가 멱등이라 같은 날짜를 다시 돌려도 결과가 같다. 일배치는 늦게 등록되는 데이터를
놓치지 않도록 마지막 성공일 이전 며칠(overlap_days)을 겹쳐서 다시 확인한다.
"""

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy.orm import Session

from lawlens.batch.pipeline.raw_store import RawStore, content_hash
from lawlens.batch.pipeline.repositories import LawRepository, SyncStateRepository
from lawlens.batch.pipeline.statute_parser import parse_law
from lawlens.common.timeutil import date_range, parse_yyyymmdd, today_kst
from lawlens.core.lawgo.client import LawGoClient
from lawlens.core.lawgo.targets import SPECS, Target
from lawlens.domain.statute import make_version_key

log = logging.getLogger(__name__)

LAW_DAILY_JOB = "law_daily"
LAW_KIND = 1  # delHst knd: 법령
FULL_NW = "2,3"  # eflaw 목록 nw: 2 시행예정, 3 현행 (1 연혁은 받지 않는다)
PAST_CODE = "연혁"  # lsHstInf 항목의 현행연혁코드: 현행 · 연혁 · 시행예정
EXPIRE_AFTER_DAYS = 30  # 효력이 끝나고 이만큼 지난 버전을 지운다


@dataclass
class SyncStats:
    listed: int = 0
    skipped: int = 0  # 이미 DB 에 있어 본문 조회 생략 (전체 배치)
    fetched: int = 0
    unchanged: int = 0  # 조회했지만 내용이 같음
    added: int = 0  # DB 에 없던 버전 (제정 · 개정 등)
    corrected: int = 0  # 이미 있던 버전의 내용이 바뀜 (새 내용으로 덮어씀)
    deleted: int = 0  # API 에서 삭제된 버전 (delHst)
    past: int = 0  # 이미 효력이 끝난 버전(연혁)이라 받지 않음
    expired: int = 0  # 효력이 끝나고 30일이 지나 DB 에서 지운 버전
    failed: int = 0

    @property
    def saved(self) -> int:
        return self.added + self.corrected


class LawSync:
    def __init__(
        self,
        client: LawGoClient | None,
        store: RawStore,
        session: Session,
        today: date | None = None,
        expire_after_days: int = EXPIRE_AFTER_DAYS,
    ) -> None:
        self.client = client
        self.store = store
        self.session = session
        self.repo = LawRepository(session)
        self.state = SyncStateRepository(session)
        self.today = today or today_kst()
        self.expire_after_days = expire_after_days
        self.spec = SPECS[Target.EFLAW]

    # ── 전체 배치 ───────────────────────────────────────
    def full(
        self,
        query: str | None = None,
        max_pages: int | None = None,
        refetch: bool = False,
        stats: SyncStats | None = None,
    ) -> SyncStats:
        """eflaw 목록(현행 + 시행예정) 전체를 받아 저장한다.

        refetch=False 면 DB 에 이미 있는 버전은 본문 조회를 건너뛴다 (변경은 일배치가 잡음).
        refetch=True 면 모두 다시 받아, 변경이력에 나오지 않아 일배치가 놓친 정정까지 잡는다
        (corrected 건수). 내용이 같은 버전도 다시 파싱해 저장하지만 unchanged 로 센다.

        목록에 없는 버전을 지우는 정리 작업은 하지 않는다. 현행만 받는 경우 개정 전 버전이
        목록에서 빠지는 것이 정상이기 때문이다. 삭제는 delHst(일배치)로만 반영한다.
        """
        stats = stats or SyncStats()
        affected: set[str] = set()
        existing = set() if refetch else self.repo.all_version_keys()

        for item in self._api.iter_search(
            Target.EFLAW, query=query, max_pages=max_pages, nw=FULL_NW
        ):
            params = self.spec.service_params(item)
            eff = parse_yyyymmdd(params.get("efYd"))
            if params and eff and make_version_key(params["MST"], eff) in existing:
                stats.listed += 1
                stats.skipped += 1
                continue
            self._process_item(item, stats, affected, force=refetch)

        self._finalize(affected)
        self._delete_expired(stats)
        # 전체 범위를 받았다면 일배치는 오늘부터 이어서 하면 된다
        if query is None and max_pages is None and self.state.get(LAW_DAILY_JOB) is None:
            self.state.set(LAW_DAILY_JOB, self.today)
            self.session.commit()
        return stats

    # ── 원본 채우기 ─────────────────────────────────────
    def versions_without_raw(self) -> list[str]:
        """DB 에 법령 버전은 있는데 원본이 없는 version_key."""
        return sorted(self.repo.all_version_keys() - set(self.store.iter_ids(Target.EFLAW)))

    def fill_raw(self, limit: int | None = None, stats: SyncStats | None = None) -> SyncStats:
        """원본이 없는 버전만 API 로 다시 받아 채운다. 중간에 멈춰도 다시 돌리면 이어서 한다.

        받은 내용이 DB 와 같으면 원본만 저장하고, 그사이 정정됐으면 조문도 새 내용으로 바꾼다.
        """
        stats = stats or SyncStats()
        affected: set[str] = set()
        for key in self.versions_without_raw()[:limit]:
            mst, efyd = key.split("_")
            self._process_item({"법령일련번호": mst, "시행일자": efyd}, stats, affected)
        self._finalize(affected)
        return stats

    # ── 일배치 ──────────────────────────────────────────
    def daily_period(
        self, since: date | None = None, until: date | None = None, overlap_days: int = 3
    ) -> tuple[date, date]:
        """일배치가 확인할 기간. since 가 없으면 (마지막 성공일 - overlap_days) 부터,
        성공 기록도 없으면 (until - overlap_days) 부터."""
        end = until or self.today
        last = self.state.get(LAW_DAILY_JOB)
        return since or ((last or end) - timedelta(days=overlap_days)), end

    def daily(
        self,
        since: date | None = None,
        until: date | None = None,
        overlap_days: int = 3,
        stats: SyncStats | None = None,
    ) -> SyncStats:
        """daily_period() 의 변경을 하루씩 반영한다.

        하루가 끝날 때마다 진행 상태를 저장하므로
        중간에 실패해도 다음 실행 때 그 날짜부터 다시 한다.
        """
        start, end = self.daily_period(since, until, overlap_days)
        last = self.state.get(LAW_DAILY_JOB)
        stats = stats or SyncStats()
        for d in date_range(start, end):
            ds = f"{d:%Y%m%d}"
            affected: set[str] = set()
            log.info("일배치 %s", ds)

            for item in self._api.iter_search(Target.LS_HST_INF, regDt=ds):
                if item.get("현행연혁코드") == PAST_CODE:
                    stats.listed += 1
                    stats.past += 1
                    continue
                self._process_item(item, stats, affected)

            for item in self._api.iter_search(Target.DEL_HST, knd=LAW_KIND, delDt=ds):
                mst = str(item.get("일련번호") or "").strip()
                if mst:
                    self._delete_mst(mst, stats, affected)

            self._finalize(affected)
            if last is None or d > last:
                self.state.set(LAW_DAILY_JOB, d)
                last = d
            self.session.commit()
        self._delete_expired(stats)
        return stats

    # ── 내부 ────────────────────────────────────────────
    @property
    def _api(self) -> LawGoClient:
        if self.client is None:
            raise RuntimeError("API 클라이언트 없이 생성된 LawSync 입니다")
        return self.client

    def _process_item(
        self,
        item: dict[str, Any],
        stats: SyncStats,
        affected: set[str],
        force: bool = False,
    ) -> None:
        stats.listed += 1
        params = self.spec.service_params(item)
        eff = parse_yyyymmdd(params.get("efYd"))
        if not params or eff is None:
            log.warning("본문 조회 파라미터 부족: %s", item)
            stats.failed += 1
            return
        mst = params["MST"]
        key = make_version_key(mst, eff)

        try:
            raw = self._api.get(Target.EFLAW, **params)
        except Exception:
            log.exception("본문 조회 실패: %s", key)
            stats.failed += 1
            return
        stats.fetched += 1

        h = content_hash(raw)
        old = self.repo.get_content_hash(key)
        if not force and old == h:
            stats.unchanged += 1
            if not self.store.exists(Target.EFLAW, key):  # 원본을 파일로 두던 때 저장한 버전
                self.store.save(Target.EFLAW, key, raw)
                self.session.commit()
            return

        try:
            version = parse_law(raw, mst=mst, effective_date=eff)
        except Exception:
            stats.failed += 1
            if old is None:
                log.exception("파싱 실패: %s (원본은 저장됨)", key)
                self.store.save(Target.EFLAW, key, raw)
                self.session.commit()
            else:  # 이미 저장된 조문과 짝이 맞는 원본을 덮어쓰지 않는다
                log.exception("파싱 실패: %s (기존 원본 · 조문을 그대로 둠)", key)
            return

        self.store.save(Target.EFLAW, key, raw)
        self.repo.save_version(version, h)
        self.session.commit()
        affected.add(version.law.law_id)
        if old is None:
            stats.added += 1
        elif old != h:
            stats.corrected += 1
            log.info("정정: %s %s", key, version.law.name)
        else:
            stats.unchanged += 1

    def _delete_mst(self, mst: str, stats: SyncStats, affected: set[str]) -> None:
        for _key, law_id in self.repo.delete_by_mst(mst):
            affected.add(law_id)
            stats.deleted += 1
        self.session.commit()

    def _delete_expired(self, stats: SyncStats) -> None:
        """효력이 끝나고 expire_after_days 가 지난 버전을 지운다 (색인에서는 index 가 이어서 지운다)."""
        keys = self.repo.delete_expired(self.today - timedelta(days=self.expire_after_days))
        self.session.commit()
        stats.expired += len(keys)
        if keys:
            log.info("효력이 끝나고 %d일 지난 버전 %d개 삭제", self.expire_after_days, len(keys))

    def _finalize(self, affected: set[str]) -> None:
        for law_id in affected:
            self.repo.recompute_validity(law_id)
        self.session.commit()
