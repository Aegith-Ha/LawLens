"""환경 변수(.env) 기반 설정."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 국가법령정보 Open API
    law_api_oc: str = ""
    law_api_base_url: str = "https://www.law.go.kr/DRF"
    law_api_timeout: float = 30.0
    law_api_min_interval: float = 0.2

    # 저장소
    database_url: str = "postgresql+psycopg://lawlens:lawlens@localhost:5432/lawlens"
    data_dir: Path = Path("data")

    # Milvus
    milvus_uri: str = "http://localhost:19530"
    milvus_token: str = ""
    milvus_db_name: str = "default"

    # 임베딩 모델 · 차원은 색인마다 core/indexes/<색인>.py 의 SPEC 에 있다
    # 검색 서비스가 읽는 색인: search = law_chunks (bge-m3, 기본),
    # search_kure = law_chunks_kure3 (KURE-v3 dense + bge-m3 sparse, 메모리 약 7.5GB).
    # 일배치는 둘 다 반영하므로 바꾼 뒤 서버만 다시 띄우면 된다.
    search_index: Literal["search", "search_kure"] = "search"

    # LLM
    llm_provider: str = (
        "openai"  # openai | anthropic (API 키) | claude-code (구독 CLI, LLM_MODEL=sonnet)
    )
    llm_model: str = "gpt-5.4-mini"
    llm_reasoning_effort: str | None = None  # none|minimal|low|medium|high, 비우면 모델 기본값
    anthropic_api_key: SecretStr | None = None
    # 검색할 때 질의를 법률 용어로 바꿔 쓴 검색어도 함께 쓴다 (검색마다 LLM 1회 호출)
    search_rewrite: bool = False
    # 검색 상위 search_rerank_top 개를 LLM 으로 다시 줄 세운다 (검색마다 LLM 1회 추가 호출)
    search_rerank: bool = False
    # 재정렬 모델. 비우면 LLM_MODEL. claude-code:sonnet = Claude Code CLI (구독, API 키 안 씀),
    # claude-sonnet-5-5 = Anthropic API (유료)
    search_rerank_model: str | None = None
    search_rerank_top: int = 20
    # 답변(/api/answer) 모델. 비우면 LLM_MODEL. claude-code:sonnet = Claude Code CLI (구독, API 키 안 씀)
    answer_model: str | None = None
    answer_sources: int = 6  # 답변 근거로 쓸 검색 결과 조문 수 (+ 정의 조항 · 인용 조문)
    # 에이전트(/api/agent): Claude Code CLI(구독, API 키 안 씀)가 도구(검색 · 조문 보기 · 연결 조문)를
    # 여러 번 부르며 조사한다. 모델은 CLI 모델 이름 (sonnet, opus 등)
    agent_model: str = "sonnet"
    agent_effort: str = "low"  # low | medium | high
    agent_max_tools: int = 12  # 한 질문의 도구 호출 한도
    agent_timeout: int = 240  # 한 질문의 제한 시간(초)
    # 에이전트가 붙을 도구 서버(MCP) 주소. 비우면 요청을 받은 서버 자신 (http://127.0.0.1:<포트>/mcp)
    agent_mcp_url: str | None = None
    openai_api_key: SecretStr | None = None

    # 로그 (core/logging_setup.py). logs/api/app · access-YYYY-MM-DD.log, logs/batch/<배치>-YYYY-MM-DD.log
    log_dir: Path = Path("logs")
    log_level: str = "INFO"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"


@lru_cache
def get_settings() -> Settings:
    return Settings()
