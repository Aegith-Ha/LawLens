"""cross-encoder 점수 캐시 (평가용).

로컬 리랭커는 CPU 에서 질의당 약 50초라 dev · test 전체에 8시간 넘게 걸린다. 질의마다 점수를
SQLite 에 바로 저장해서, 중간에 멈춰도 같은 명령을 다시 돌리면 끝난 질의는 건너뛴다.

- 키: scorer.name(모델 · max_length) · 질의 · 지문. 설정이나 후보 본문이 바뀌면 새로 계산한다.
- 처음 계산에 걸린 시간도 쌍마다 나눠 저장한다. 캐시를 쓴 검색은 took_ms 에 재정렬 시간이 빠지므로
  평가 쪽에서 saved_ms 를 더해 실제 지연시간과 같은 기준으로 맞춘다.
- 파일은 eval/cache/ 아래라 git 에 올리지 않는다.
"""

import hashlib
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from lawlens.features.search.rerank import PairScorer

DEFAULT_PATH = Path("eval/cache/rerank_scores.sqlite")


class CachedScorer:
    def __init__(self, inner: PairScorer, path: Path | None = DEFAULT_PATH) -> None:
        self.inner = inner
        self.name = inner.name
        self._mem: dict[str, tuple[float, float]] = {}
        self._db: sqlite3.Connection | None = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(path)
            self._db.execute(
                "create table if not exists pair_score ("
                " key text primary key, scorer text, score real, ms real, created_at text)"
            )
        self.saved_ms = 0  # 평가 쪽이 검색마다 0 으로 되돌린다
        self.hit_pairs = 0
        self.new_pairs = 0
        self.compute_ms = 0.0

    def _key(self, query: str, passage: str) -> str:
        return hashlib.sha256(f"{self.name}\x00{query}\x00{passage}".encode()).hexdigest()

    def _get(self, key: str) -> tuple[float, float] | None:
        if key in self._mem:
            return self._mem[key]
        if self._db is None:
            return None
        row = self._db.execute("select score, ms from pair_score where key = ?", (key,)).fetchone()
        return (float(row[0]), float(row[1])) if row else None

    def score(self, query: str, passages: list[str]) -> list[float]:
        keys = [self._key(query, p) for p in passages]
        found = [self._get(k) for k in keys]
        todo = [i for i, f in enumerate(found) if f is None]
        out = [f[0] if f else 0.0 for f in found]
        for f in found:
            if f is not None:
                self.hit_pairs += 1
                self.saved_ms += round(f[1])
        if todo:
            started = time.perf_counter()
            new = self.inner.score(query, [passages[i] for i in todo])
            ms = (time.perf_counter() - started) * 1000
            self.compute_ms += ms
            self.new_pairs += len(todo)
            now = datetime.now().isoformat(timespec="seconds")
            rows = []
            for i, s in zip(todo, new, strict=True):
                out[i] = s
                self._mem[keys[i]] = (s, ms / len(todo))
                rows.append((keys[i], self.name, s, ms / len(todo), now))
            if self._db is not None:
                self._db.executemany("insert or replace into pair_score values (?,?,?,?,?)", rows)
                self._db.commit()  # 중간에 멈춰도 여기까지는 남는다
        return out

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None
