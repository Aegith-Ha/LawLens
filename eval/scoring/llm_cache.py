"""LLM 응답 저장소 (평가용).

질의 바꿔 쓰기처럼 검색 중에 부르는 LLM 결과를 eval/llm_responses.jsonl 에 저장해 두고,
다음 평가 때 같은 호출이면 LLM 을 부르지 않고 그대로 쓴다.
- 같은 조건이면 같은 결과로 다시 계산할 수 있고(LLM 출력은 매번 조금씩 다르다), 비용도 한 번만 든다.
- git 에 커밋하는 파일이다. 다른 PC 에서도, 캐시 폴더(eval/cache)를 지워도 같은 응답을 쓴다.
- 한 줄 = 호출 하나. 새 호출은 파일 끝에 덧붙인다. 같은 키가 여러 번 있으면 마지막 줄을 쓴다.
- 키: 모델명 · reasoning effort · max_tokens · 시스템 프롬프트 · 입력. 프롬프트를 고치면 키가 바뀌어
  자동으로 새로 호출한다 (예전 줄은 파일에 남지만 쓰이지 않는다).
- 입력(user)은 앞부분 USER_PREVIEW 자만 사람이 알아보기용으로 남긴다 (찾을 때는 키만 쓴다).
  재정렬 입력은 조문 20~40개를 담아 통째로 저장하면 파일이 커진다. 전체 길이(user_chars)와
  해시(user_sha)를 함께 남긴다. 같은 입력은 같은 검색(기준 날짜 고정)을 다시 돌리면 다시 만들어진다.
- 처음 호출에 걸린 시간(call_ms)도 저장한다. 저장된 응답을 쓴 검색은 took_ms 에 LLM 시간이 빠지므로
  평가 쪽에서 saved_ms 를 더해 실제 서비스 지연시간과 같은 기준으로 맞춘다.
- 모델 이름이 같은데 제공사가 내부 버전을 바꾼 경우는 알 수 없으니 `--refresh-llm-cache` 로 다시 호출한다.
"""

import hashlib
import json
import threading
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import IO

from lawlens.generation.llm import LLM, LLMError

DEFAULT_PATH = Path("eval/llm_responses.jsonl")
USER_PREVIEW = 300  # 저장할 입력 앞부분 글자 수


def preview(user: str) -> dict[str, object]:
    """저장용 입력: 앞부분 · 전체 길이 · 해시."""
    short = user if len(user) <= USER_PREVIEW else user[:USER_PREVIEW] + " …(생략)"
    sha = hashlib.sha256(user.encode()).hexdigest()[:12]
    return {"user": short, "user_chars": len(user), "user_sha": sha}


def make_key(model: str, effort: str | None, max_tokens: int, system: str, user: str) -> str:
    parts = (model, effort, max_tokens, system, user)
    return hashlib.sha256("\x00".join(map(str, parts)).encode()).hexdigest()


class CachedLLM:
    """LLM 을 감싸 complete() 결과를 저장 · 재사용한다. path 가 None 이면 메모리에만 둔다.

    refresh 면 저장된 응답을 읽지 않고 새로 호출해 파일 끝에 덧붙인다 (이후로는 새 응답이 쓰인다).
    offline 이면 저장된 응답이 없을 때 LLM 을 부르지 않고 LLMError 를 낸다 (비용이 들지 않게).
    """

    def __init__(
        self,
        inner: LLM,
        path: Path | None = DEFAULT_PATH,
        refresh: bool = False,
        offline: bool = False,
    ) -> None:
        self.inner = inner
        self.offline = offline
        self.model = inner.model
        self.path = path
        self._mem: dict[str, tuple[str, int]] = {}
        self._lock = threading.Lock()
        self._out: IO[str] | None = None
        if path is not None and path.exists() and not refresh:
            for line in path.read_text("utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    self._mem[row["key"]] = (row["response"], int(row["call_ms"]))
        self.saved_ms = 0
        self.hits = 0
        self.misses = 0

    def has(
        self, system: str, user: str, max_tokens: int = 2048, reasoning_effort: str | None = None
    ) -> bool:
        return make_key(self.model, reasoning_effort, max_tokens, system, user) in self._mem

    def complete(
        self,
        system: str,
        user: str,
        max_tokens: int = 2048,
        reasoning_effort: str | None = None,
    ) -> str:
        key = make_key(self.model, reasoning_effort, max_tokens, system, user)
        with self._lock:
            cached = self._mem.get(key)
            if cached is not None:
                self.hits += 1
                self.saved_ms += cached[1]
                return cached[0]
        if self.offline:
            raise LLMError("저장된 LLM 응답이 없습니다 (offline 이라 새로 호출하지 않음)")
        # 실패(예외)는 저장하지 않는다. 다음 실행 때 다시 호출한다.
        started = time.perf_counter()
        text: str = self.inner.complete(system, user, max_tokens, reasoning_effort)
        ms = round((time.perf_counter() - started) * 1000)
        row = {
            "key": key,
            "model": self.model,
            "reasoning_effort": reasoning_effort,
            "max_tokens": max_tokens,
            "system_sha": hashlib.sha256(system.encode()).hexdigest()[:12],
            **preview(user),
            "response": text,
            "call_ms": ms,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        with self._lock:
            self.misses += 1
            self._mem[key] = (text, ms)
            self._append(row)
        return text

    def _append(self, row: Mapping[str, object]) -> None:
        if self.path is None:
            return
        if self._out is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._out = self.path.open("a", encoding="utf-8")
        self._out.write(json.dumps(row, ensure_ascii=False) + "\n")
        self._out.flush()  # 평가가 중간에 멈춰도 그때까지의 호출은 남는다

    def close(self) -> None:
        if self._out is not None:
            self._out.close()
            self._out = None
