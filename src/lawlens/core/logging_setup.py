"""로깅 설정. API 서버와 배치가 시작할 때 setup_logging() 을 한 번 호출한다.

각 모듈은 logging.getLogger(__name__) 만 사용한다.

파일 구조 (날짜별 파일에 바로 쓴다. 파일 이름을 바꾸는 회전이 없어 여러 프로세스가 같이 써도 안전)
  logs/api/app-YYYY-MM-DD.log       API 앱 로그 (JSON 한 줄)
  logs/api/access-YYYY-MM-DD.log    요청 1건당 1줄 (JSON)
  logs/batch/<배치>-YYYY-MM-DD.log   배치 로그 (JSON 한 줄)

오래된 로그를 지우는 작업은 아직 없다 (배포 · cron 을 정할 때 추가).
"""

import json
import logging
from contextvars import ContextVar
from datetime import date, datetime
from pathlib import Path
from typing import TextIO

from lawlens.core.config import get_settings

APP_LOGGER = "lawlens"
ACCESS_LOGGER = "lawlens.access"

# 요청 단위 ID. api/middleware.py 가 요청마다 설정하고, 모든 로그 줄에 붙는다.
request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_MARK = "_lawlens_handler"
_STD_ATTRS = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime"}


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """한 줄 JSON. logger.info(..., extra={...}) 로 넘긴 값도 필드로 들어간다."""

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": datetime.fromtimestamp(record.created)
            .astimezone()
            .isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "msg": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STD_ATTRS and key not in data:
                data[key] = value
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


class DailyFileHandler(logging.Handler):
    """<directory>/<prefix>-YYYY-MM-DD.log 에 이어 쓰고, 날짜가 바뀌면 새 파일로 전환한다."""

    def __init__(self, directory: Path, prefix: str) -> None:
        super().__init__()
        self.directory = Path(directory)
        self.prefix = prefix
        self._day: date | None = None
        self._stream: TextIO | None = None

    def _today(self) -> date:
        return date.today()

    def path_for(self, day: date) -> Path:
        return self.directory / f"{self.prefix}-{day.isoformat()}.log"

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            day = self._today()
            stream = self._stream
            if day != self._day or stream is None:
                self._close_stream()
                self.directory.mkdir(parents=True, exist_ok=True)
                # 핸들러가 살아 있는 동안 파일을 열어 두고 close() 에서 닫는다.
                stream = open(self.path_for(day), "a", encoding="utf-8")  # noqa: SIM115
                self._stream = stream
                self._day = day
            stream.write(msg + "\n")
            stream.flush()
        except Exception:  # noqa: BLE001 - 로깅 실패가 앱을 멈추지 않게 (표준 Handler 관례)
            self.handleError(record)

    def _close_stream(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def close(self) -> None:
        self.acquire()
        try:
            self._close_stream()
        finally:
            self.release()
        super().close()


def reset_logging() -> None:
    """setup_logging() 이 붙인 핸들러를 모두 떼어낸다 (재설정·테스트용)."""
    for name in (APP_LOGGER, ACCESS_LOGGER):
        lg = logging.getLogger(name)
        for h in [h for h in lg.handlers if getattr(h, _MARK, False)]:
            lg.removeHandler(h)
            h.close()


def setup_logging(
    component: str, name: str | None = None, log_dir: str | Path | None = None
) -> None:
    """component: "api" 또는 "batch". batch 는 name(배치 이름)이 파일 이름이 된다."""
    if component not in ("api", "batch"):
        raise ValueError(f"component 는 api 또는 batch: {component}")
    if component == "batch" and not name:
        raise ValueError("batch 로깅에는 배치 이름(name)이 필요합니다.")

    reset_logging()
    settings = get_settings()
    base = Path(log_dir or settings.log_dir) / component
    level = getattr(logging, settings.log_level.upper(), logging.INFO)

    app_logger = logging.getLogger(APP_LOGGER)
    app_logger.setLevel(level)
    app_logger.propagate = False

    console = logging.StreamHandler()
    console.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s")
    )
    app_file = DailyFileHandler(base, "app" if component == "api" else str(name))
    app_file.setFormatter(JsonFormatter())
    pairs = [(app_logger, console), (app_logger, app_file)]

    if component == "api":
        access_logger = logging.getLogger(ACCESS_LOGGER)
        access_logger.setLevel(logging.INFO)
        access_logger.propagate = False  # access 는 별도 파일에만 (콘솔은 uvicorn 이 출력)
        access_file = DailyFileHandler(base, "access")
        access_file.setFormatter(JsonFormatter())
        pairs.append((access_logger, access_file))

    rid = RequestIdFilter()
    for lg, handler in pairs:
        handler.addFilter(rid)
        setattr(handler, _MARK, True)
        lg.addHandler(handler)
