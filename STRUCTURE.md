# 폴더 구조와 규칙

LawLens는 기능 단위 구조를 씁니다. API 기능(검색, 답변, Agent)은 `features/<기능>/`에, 수집 · 적재 · 색인은 `batch/`에, 둘이 같이 쓰는 인프라 연결은 `core/`에 둡니다. 전체 트리는 [README 4장](README.md#4-디렉터리-구조)에 있습니다.

## 계층과 의존 방향

```
[API]    main, api  ──►  features/<기능>  ──┐
                                            ├──►  core, domain  ──►  common
[배치]   scripts    ──►  batch/<이름>  ──►  batch/pipeline  ──┘
```

- 화살표 방향으로만 import 합니다. `core`가 `features`를 import 하거나, 기능끼리 서로 import 하는 것은 금지입니다.
- 예외: 답변 · Agent 기능은 검색 기능 위에 올라가므로 `features/answer` · `features/agent` → `features/search`, Agent 는 답변의 인용 검증 · 대화 형식도 쓰므로 `features/agent` → `features/answer` 를 허용합니다 (모두 한 방향). 검색은 이 기능들을, 답변은 Agent 를 import 하지 않습니다.
- **API 쪽(`features`, `api`)과 배치 쪽(`batch`)은 서로 import 하지 않습니다.** 둘이 같이 쓰는 것은 `core`, `domain`, `common`뿐입니다 (Milvus 스키마, 테이블 정의, 설정 등).
- 두 기능이 같은 코드를 쓰게 되면 API 쪽은 `core/`나 `domain/`으로, 배치 쪽은 `batch/pipeline/`으로 올립니다.
- `scripts/`와 `eval/`은 진입점이라 어느 쪽이든 import 할 수 있습니다.
- 위 규칙은 `tests/unit/test_structure.py`가 검사합니다.

| 폴더 | 무엇을 두나 |
|---|---|
| `core/` | 외부와 연결하는 코드: 설정, PostgreSQL, Milvus, 임베딩, LLM, 국가법령정보 API, 로그 설정 |
| `common/` | 외부 연결이 없는 유틸 (날짜, 텍스트 정리) |
| `domain/` | 여러 곳이 같이 쓰는 도메인 모델과 순수 함수 (법령 버전, 조문, 판례, 인용 추출) |
| `api/` | HTTP 공통: 헬스체크, 웹 화면, 공통 오류 응답, 요청 로깅 미들웨어 |
| `features/<기능>/` | API 기능 하나. `router.py`(엔드포인트) · `schemas.py`(요청 · 응답) · `service.py`(로직) · `repository.py`(DB 조회) · `prompts/`(LLM 프롬프트) |
| `core/indexes/<색인>.py` | Milvus 색인 하나의 약속: 컬렉션 이름, 필드, 임베딩 모델. 만드는 쪽(batch)과 읽는 쪽(features)이 같이 봄 |
| `batch/pipeline/` | 배치 공통 부품: 수집, 원본 저장, 파싱, 법령 저장소, 색인 상태 · 반영 흐름, 실행 기록 |
| `batch/<이름>/` | 배치 하나 (`law/sync.py`, `precedent/sync.py`, `reference/build.py` 인용 지도). 실행은 `scripts/sync.py` |
| `batch/<색인>_index/` | 색인 하나 만들기: 청킹, Indexer, `job.py` (`search_index/` = law_chunks(bge-m3), `search_kure_index/` = law_chunks_kure3(KURE-v3)) |

## 법령 데이터와 색인

기능마다 청킹 · 전처리 · 임베딩 모델이 달라질 수 있어서, 색인은 색인마다 나눕니다. 법령 데이터 자체는 나누지 않습니다.

| 단계 | 같이 쓰나 | 위치 |
|---|---|---|
| 수집 · 원본 저장(`raw_document`) · 파싱 · PostgreSQL 저장 · 유효기간 | **모든 기능이 같이** (같은 날짜에 기능마다 다른 조문이 보이면 안 되므로) | `batch/pipeline/`, `batch/law/` |
| 청킹 · 전처리 · 임베딩 모델 · Milvus 컬렉션 | **색인마다 따로** | `core/indexes/<색인>.py`, `batch/<색인>_index/` |
| 색인 상태 (무엇을 반영했나) | **색인마다 따로** (`index_state` 테이블, 색인 이름별) | `batch/pipeline/index_state.py` |
| 차이 반영 흐름 (새 버전 · 변경 · 삭제) | 같이 (흐름만. 무엇을 넣을지는 색인의 Indexer) | `batch/pipeline/indexer.py` |

- 한 색인의 청킹 · 모델을 바꾸면 `scripts.sync index <색인> --rebuild`로 그 색인만 다시 만듭니다. 다른 색인과 법령 데이터는 그대로입니다.
- 모델 · 컬렉션을 바꿀 때는 기존 컬렉션을 덮지 말고 새 색인(새 컬렉션 이름)으로 만든 뒤, 기능이 읽는 색인을 바꿉니다. 다시 만드는 동안에도 검색이 멈추지 않습니다.
- 새 색인: `core/indexes/<색인>.py` → `batch/<색인>_index/`(chunker · indexer · job) → `scripts/sync.py`의 `INDEXES`에 등록.

## 규칙

| 항목 | 규칙 |
|---|---|
| 새 기능 | `features/<기능>/` 폴더를 만들고 `features/__init__.py`의 `ROUTERS`에 등록 |
| 라우터 | `router.py`는 요청을 검증하고 `service` · `repository`를 부르기만 함. 로직을 넣지 않음 |
| 새 배치 | `batch/<이름>/`을 만들고 `scripts/`에 typer 명령을 추가. 공통 부품은 `batch/pipeline/`에 |
| 배치 실행 기록 | `scripts/`에서 배치를 `run_log.record_run()`으로 감싸 `batch_run`에 남김. 관리자 화면의 배치 이름은 `admin.html`의 `JOBS`에 추가 |
| 프롬프트 | 기능의 `prompts/*.md`. 글자 하나만 바뀌어도 평가의 LLM 응답 저장본(`eval/llm_responses.jsonl`)을 못 쓰고 새로 호출(유료)하므로, 검색 프롬프트는 `tests/unit/features/search/test_prompts.py`가 해시로 확인 |
| 비밀값 | `.env`에만 둠. `.env.example`만 커밋 |
| 로그 | `logging.getLogger(__name__)`만 사용. 설정은 `core/logging_setup.py` 한 곳. 요청 · 응답 본문은 남기지 않음 |
| 오류 응답 | 모든 오류는 `{"detail", "request_id"}` JSON. 기능 코드는 예외를 던지거나 `HTTPException`만 쓰고 오류 JSON을 직접 만들지 않음 |
| 웹 화면 | 빌드 없이 `api/static/`의 HTML. 사용자 화면은 `index.html`(`/`, 검색) · `chat.html`(`/chat`, 챗봇), 관리자 화면은 `admin.html`(`/admin`), 같이 쓰는 색 · 머리글 · 조문 보기 창 · 답변 인용 표시 · 대화 기록 저장(`chatStore`)은 `common.css` · `common.js`. 커지면 별도 프론트엔드(`web/`)로 분리 |
| 관리자 기능 | 주소는 `/admin`, API는 `/api/admin/*`(`features/admin/`)에만 둠. 아직 로그인이 없으며, 나중에 이 두 경로에 인증을 붙임 |
| 이름 | 파일 · 폴더는 snake_case 영문. `analyzer_v2.py`처럼 파일 이름에 버전을 붙이지 않음 |
| 평가 | `eval/`(평가셋 만들기 `golden/`, 실행 · 채점 `scoring/`). 회차별 결과는 `eval/eval_result/`에 문서로. 평가셋 · 판정 파일은 다시 채점할 수 있게 커밋 |
| 테스트 | `tests/unit/`은 `src/` 구조를 따라감. 원격 Milvus · PostgreSQL이 필요하면 `tests/integration/`(`@pytest.mark.integration`) |
| 인프라 | Milvus · PostgreSQL은 원격 서버. 이 PC에서 Docker를 켜지 않음 (CLAUDE.md) |

## 로그

설정은 `core/logging_setup.py`의 `setup_logging()` 한 곳에서 합니다. API 서버는 시작할 때(`main.py` lifespan), 배치는 `scripts/sync.py` · `ingest.py`가 부릅니다.

```
logs/
├── api/
│   ├── app-2026-12-11.log       # API 앱 로그 (JSON 한 줄)
│   └── access-2026-12-11.log    # 요청 1건당 1줄 (JSON)
├── batch/
│   └── law_sync-2026-12-11.log  # 배치별 로그 (JSON 한 줄)
└── fastapi.log                  # scripts/fastAPI_start.sh 의 uvicorn 콘솔 출력
```

| 항목 | 내용 |
|---|---|
| 출력 | 콘솔(사람이 읽는 형식) + 파일(JSON 한 줄). access 로그는 파일에만 |
| request_id | 요청마다 생성(`X-Request-ID` 헤더가 있으면 재사용, 영문 · 숫자 · `._-` 64자 이내만). 응답 헤더로 돌려주고 모든 로그 줄에 붙음 |
| access 필드 | method, path, query, status, duration_ms, client |
| 추가 필드 | `logger.info("...", extra={"mode": ...})`로 넘긴 값은 JSON 필드로 들어감 |
| 설정 (.env) | `LOG_DIR`(기본 `logs`), `LOG_LEVEL`(기본 `INFO`) |
| 보관 | 오래된 파일을 지우는 작업은 아직 없음 (배포 · cron을 정할 때 추가) |

## 오류 응답

처리는 `api/errors.py` 한 곳에서 합니다.

```json
{"detail": "요청 형식이 올바르지 않습니다.", "request_id": "6f549643f12f4f05", "errors": [...]}
```

| 상황 | 상태 | detail | 추가 필드 |
|---|---|---|---|
| 없는 경로 / 허용되지 않은 메서드 / `raise HTTPException(...)` | 404 / 405 / 지정값 | 예외 메시지 | — |
| 요청 형식 오류 | 422 | "요청 형식이 올바르지 않습니다." | `errors`: 필드별 `loc` · `msg` · `type` (입력값은 돌려주지 않음) |
| 예상하지 못한 예외 | 500 | 일반 안내 문구만 (내부 메시지 숨김) | — |

- `request_id`는 응답 헤더 `X-Request-ID`와 같고, 로그(app · access)에도 같은 값으로 남습니다.
- 500은 요청 로깅 미들웨어(`api/middleware.py`)가 만듭니다. FastAPI의 `Exception` 핸들러는 미들웨어 바깥에서 실행되어 `request_id`를 알 수 없기 때문입니다.

## 커밋 전 검사

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy src scripts eval && uv run pytest
uv run pytest -m integration    # 원격 Milvus · PostgreSQL 연결 (읽기만)
```

검색 코드를 옮기거나 고쳤을 때는 저장된 응답만 쓰는 평가로 결과가 그대로인지 확인합니다 (`--llm-offline`은 저장된 응답이 없으면 호출하지 않고 오류를 냅니다).

```bash
uv run python -m scripts.eval run eval/datasets/expc_rewrite.v4.judged.dev.jsonl \
  eval/datasets/scenario.v4.judged.dev.jsonl eval/datasets/synth.v4.judged.dev.jsonl \
  --modes hybrid --rewrite --rerank --rerank-model claude-code:sonnet --rerank-top 40 \
  --llm-offline
```

## 실행

```bash
uv run uvicorn lawlens.main:app            # 검색 서버 (http://localhost:8000/)
scripts/fastAPI_start.sh                   # 백그라운드 실행 (종료: scripts/fastAPI_stop.sh)
uv run python -m scripts.sync law daily    # 법령 일배치
uv run python -m scripts.eval --help       # 평가
```
