# LawLens

[국가법령정보 공동활용 Open API](https://open.law.go.kr/LSO/openApi/guideList.do)로 받은 법령·판례 데이터를 바탕으로 만드는 **법률 검색 RAG 시스템**입니다. 이후 단계에서 **법률 리서치 Agent**로 확장합니다.

> 이 문서는 프로젝트의 목표 구조와 설계 방향을 정리한 문서입니다. 아직 구현 전이며, 단계마다 내용을 업데이트합니다.

---

## 1. 목표

| 단계 | 목표 | 결과물 |
|---|---|---|
| **Phase 1. 데이터 수집** | Open API에서 법령·판례 등을 수집해 정규화된 형태로 저장 | 원본 저장소, 정규화 DB, 증분 동기화 |
| **Phase 2. 검색 (RAG)** | 조문 단위 하이브리드 검색과 출처가 달린 답변 생성 | 검색 API, 답변 API, 평가셋 |
| **Phase 3. Agent** | 여러 번 검색하고, 인용 조문을 따라가고, 판례를 교차 확인하는 리서치 Agent | Tool 기반 Agent, 대화 UI |

**원칙**
- **출처를 반드시 단다.** 모든 답변은 `법령명 + 조문번호 + 시행일자` 또는 `사건번호 + 선고일자`로 근거를 표시합니다.
- **현행만 다룬다.** 검색은 오늘 시행 중인 조문으로만 합니다. 과거 시점 검색은 하지 않으므로 효력이 끝난 버전은 30일 뒤에 지우고, 시행예정 버전만 시행일까지 함께 둡니다.
- **원문을 보존한다.** 수집한 원본(XML/JSON)을 그대로 남겨 두어, 파싱 로직이 바뀌어도 다시 수집하지 않고 재처리할 수 있게 합니다.

---

## 2. 데이터 소스

Open API는 크게 **목록 조회**(`lawSearch.do`)와 **본문 조회**(`lawService.do`) 두 가지 엔드포인트를 제공하고, `target` 파라미터로 데이터 종류를 고릅니다. 호출하려면 신청 후 발급받는 `OC`(사용자 ID) 값이 필요합니다.

| 우선순위 | 데이터 | `target` (참고) | 활용 |
|---|---|---|---|
| ★★★ | 법령 (시행일 기준: 현행·시행예정) | `eflaw` | 핵심 검색 대상 (조문 단위). 목록 `nw=2,3`(연혁은 받지 않음), 본문은 `MST`+`efYd` 필수 |
| ★★★ | 판례 | `prec` | 법령 해석·적용 사례. 국세청 출처 판례는 본문이 HTML만 제공됨 |
| ★★ | 헌재결정례 | `detc` | 위헌·헌법불합치 여부 |
| ★★ | 법령해석례 | `expc` | 법제처 유권해석 |
| ★★ | 법령용어 | `lstrm` | 동의어 사전, 쿼리 확장 |
| ★ | 행정규칙 / 자치법규 | `admrul`, `ordin` | 범위 확장 (데이터량이 많음) |
| ★ | 행정심판례, 조약, 별표·서식 등 | `decc`, `trty`, … | 필요 시 추가 |

> `target` 값, 요청·응답 필드는 [가이드 페이지](https://open.law.go.kr/LSO/openApi/guideList.do)를 기준으로 구현할 때 다시 확인합니다.

**Phase 1 범위:** 현행법령(법률·대통령령·부령) + 판례로 시작하고, 이후 헌재결정례와 법령해석례를 추가합니다.

---

## 3. 전체 아키텍처

```
                 ┌─────────────────────────────────────────────┐
                 │           open.law.go.kr Open API           │
                 └───────────────┬─────────────────────────────┘
                                 │ lawSearch.do / lawService.do
                                 ▼
┌──────────────────────── Ingestion (Phase 1) ─────────────────────────┐
│  Collector ──▶ Raw Store ──▶ Parser/Normalizer ──▶ Metadata DB       │
│  (rate limit,   (원본 XML/    (법령→편/장/절/조/항/   (PostgreSQL)    │
│   retry, 증분)    JSON 보관)     호/목, 판례→섹션)                     │
└──────────────────────────────────────┬───────────────────────────────┘
                                       ▼
┌──────────────────────── Indexing (Phase 2) ──────────────────────────┐
│  Chunker ──▶ Encoder ──────────▶ Milvus Standalone                   │
│  (조문 단위,   (dense + sparse     collection: law_chunks,            │
│   계층 컨텍스트)  벡터 생성)          precedent_chunks                  │
│                                  (dense/sparse 벡터 + 스칼라 메타데이터) │
└──────────────────────────────────────┬───────────────────────────────┘
                                       ▼
┌──────────────────────── Retrieval & Generation ──────────────────────┐
│  Query 분석 ─▶ Milvus hybrid_search ─▶ Rerank ─▶ Context ─▶ LLM 답변  │
│  (용어 정규화,   (dense+sparse, RRF,    (cross-   (인용 조문·  (출처 인용) │
│   법령명 인식)    시행일 필터)           encoder)  판례 확장)             │
└──────────────────────────────────────┬───────────────────────────────┘
                                       ▼
┌──────────────────────── Agent (Phase 3) ─────────────────────────────┐
│  Planner/LLM ◀──▶ Tools: search_law, get_article, search_precedent,  │
│                          follow_reference, get_history, live_api ... │
└──────────────────────────────────────┬───────────────────────────────┘
                                       ▼
                         FastAPI (REST/SSE)  ──▶  Web UI
```

---

## 4. 디렉터리 구조

폴더 규칙(의존 방향, 새 기능 · 배치 추가 방법, 로그, 오류 응답)은 [STRUCTURE.md](STRUCTURE.md)에 있습니다.

```
lawlens/
├── README.md
├── STRUCTURE.md                # 폴더 구조와 규칙
├── CLAUDE.md                   # 작업 규칙 (이 PC 에서 Docker 를 켜지 않음 등)
├── pyproject.toml              # uv로 의존성 관리
├── .env.example                # LAW_API_OC, DATABASE_URL, MILVUS_URI, LLM API KEY, LOG_DIR 등
├── docker-compose.yml          # 인프라를 새로 구성할 때만: milvus standalone, attu, milvus-backup, postgres
├── docker/milvus-backup/       # milvus-backup 설정 (backup.yaml)
│
├── src/lawlens/
│   ├── main.py                 # FastAPI 앱 생성 · 라우터 등록 · 검색 모델 미리 불러오기
│   │
│   ├── core/                   # 인프라 연결 (API · 배치 공통)
│   │   ├── config.py           # pydantic-settings 기반 설정 (.env)
│   │   ├── database.py         # SQLAlchemy 엔진 · 세션, init_db
│   │   ├── db_schema.py        # 테이블 정의 (law, law_version, article, index_state, sync_state …)
│   │   ├── milvus.py           # Milvus 클라이언트
│   │   ├── indexes/            # Milvus 색인 정의. 색인 하나 = 파일 하나
│   │   │   ├── search.py       # 검색 색인: 컬렉션 law_chunks, 필드, 임베딩 모델(bge-m3)
│   │   │   └── search_kure.py  # 검색 색인: law_chunks_kure3 (KURE-v3 dense + bge-m3 sparse, SEARCH_INDEX 로 선택)
│   │   ├── encoder.py          # dense + sparse 벡터 생성 (bge-m3), KURE-v3 dense
│   │   ├── llm.py              # LLM 클라이언트 추상화 (OpenAI · Anthropic)
│   │   ├── lawgo/              # 국가법령정보 Open API 클라이언트 (rate limit, retry)
│   │   └── logging_setup.py    # 로그 설정 (콘솔 + 날짜별 JSON 파일, request_id)
│   ├── common/                 # 외부 연결 없는 유틸: timeutil.py, text.py(개정 표시 정리)
│   ├── domain/                 # 도메인 모델: statute.py, precedent.py, citation.py,
│   │                           #   references.py ("제12조제1항", "같은 법 시행령" 인용 추출 · 해석)
│   │
│   ├── api/                    # HTTP 공통
│   │   ├── health.py           # /health (검색 모델 준비 상태 포함)
│   │   ├── web.py              # 화면: / → static/index.html (검색), /chat → static/chat.html (챗봇), /admin → static/admin.html (관리자). 빌드 없음
│   │   ├── errors.py           # 공통 오류 응답 {"detail", "request_id"}
│   │   └── middleware.py       # request_id, access 로그
│   │
│   ├── features/               # API 기능. 기능 하나 = 폴더 하나 (__init__.py 의 ROUTERS 에 등록)
│   │   ├── search/             # ── Phase 2: 검색
│   │   │   ├── router.py       # /api/search, /api/articles/{id}, /api/related/…, /api/meta, /api/parse
│   │   │   ├── schemas.py      # 요청 스키마
│   │   │   ├── service.py      # 검색 서비스: 조문 바로가기 + 결과를 조문 단위로 묶기
│   │   │   ├── hybrid.py       # Milvus dense + sparse 검색, 가중 RRF, 현행 · 종류 필터
│   │   │   ├── repository.py   # 조문 전체 본문 · 버전, 연결 조문(인용 지도) 조회 (PostgreSQL)
│   │   │   ├── query.py        # 쿼리 분석: 법령명 · 조문번호 · 사건번호 인식
│   │   │   ├── rewrite.py      # 질의 바꿔 쓰기 (LLM)
│   │   │   ├── rerank.py       # 재정렬 (LLM listwise · cross-encoder)
│   │   │   ├── expand.py       # 인용 조문 · 하위법령 · 판례로 컨텍스트 확장 (예정)
│   │   │   ├── deps.py         # Milvus · 임베딩 모델(SEARCH_INDEX) · LLM 을 묶은 검색 서비스 (프로세스당 1개)
│   │   │   └── prompts/        # rewrite.md, rerank.md
│   │   ├── admin/              # 관리자: 접속량 · 에러 로그(로그 파일) · 배치 내역(batch_run) (/api/admin/*)
│   │   ├── answer/             # ── Phase 2: 인용 포함 답변 POST /api/answer · 대화 POST /api/chat (검색 기능을 그대로 씀)
│   │   │   ├── sources.py      # 근거: 검색 상위 조문 + 정의 조항 + 인용하는 조문, 번호 붙이기
│   │   │   ├── service.py      # 검색 → 근거 → LLM 답변 → [n] 인용 검증, 대화: 후속 질문 바꿔 쓰기 + 직전 인용 조문 이어 붙이기
│   │   │   └── prompts/        # answer.md, chat.md (대화 덧붙임), condense.md (후속 질문 → 검색 질의)
│   │   └── agent/              # ── Phase 3: 에이전트 POST /api/agent (Claude Code CLI 가 도구를 여러 번 부름)
│   │       ├── tools.py        # 도구: search_law · get_article · follow_references, 실행마다 조문 [번호]
│   │       ├── mcp.py          # 도구를 MCP 로 내보내는 POST /mcp (에이전트 CLI 가 붙는 곳)
│   │       ├── loop.py         # claude -p 실행 · 진행 단계 스트림 · 인용 검증
│   │       └── prompts/        # agent.md
│   │
│   └── batch/                  # ── Phase 1: 수집 · 적재 · 색인 (API 쪽과 서로 import 하지 않음)
│       ├── pipeline/           # 배치 공통 부품 (법령 데이터는 모든 기능이 같이 씀)
│       │   ├── collector.py    # 목록 조회 → 본문 조회 → 원본 저장
│       │   ├── raw_store.py    # 원본 저장 · 조회: PostgreSQL raw_document (평가용 해석례만 data/raw/expc/ 파일)
│       │   ├── run_log.py      # 배치 실행 기록 (batch_run 테이블)
│       │   ├── statute_parser.py   # 법령 → 조/항/호/목 트리
│       │   ├── precedent_parser.py # 판례 → 판시사항/판결요지/참조조문/전문 (예정)
│       │   ├── repositories.py # 버전 저장 · 삭제, 유효기간 계산
│       │   ├── index_state.py  # 색인 상태 (index_state 테이블, 색인 이름별)
│       │   └── indexer.py      # Indexer 인터페이스 + 색인 반영 흐름 (reconcile)
│       ├── law/sync.py         # 법령 전체 배치 · 일배치 → PostgreSQL (6장)
│       ├── precedent/sync.py   # 판례 전체 배치 · 일배치 (예정)
│       ├── reference/build.py  # 인용 지도: 현행 조문의 인용 → reference 테이블 (매일 다시 만듦)
│       ├── search_index/       # 검색 색인 만들기 (색인마다 폴더 하나)
│       │   ├── chunker.py      # 조문 단위 청크 + 계층 헤더
│       │   ├── indexer.py      # SearchIndexer: 청킹 → bge-m3 → law_chunks
│       │   └── job.py          # PostgreSQL ↔ 이 색인 차이 반영
│       └── search_kure_index/  # KURE-v3 색인 (청킹 · Indexer 는 search_index 와 같음)
│           ├── job.py          # PostgreSQL ↔ 이 색인 차이 반영 (KURE-v3 + bge-m3)
│           └── copy.py         # 처음 만들 때: law_chunks 복사 + dense 만 KURE-v3, 색인 상태도 옮김
│
├── scripts/                    # CLI 진입점 (typer)
│   ├── sync.py                 # 동기화: law full|daily, index [색인] [--rebuild], copy-kure, prec full|daily
│   ├── ingest.py               # raw 수집만 (판례 등): --target prec --query 손해배상
│   ├── init_milvus.py          # collection 생성 · 인덱스 빌드
│   ├── eval.py                 # 평가셋 만들기 · 판정 · 평가 실행 · 다시 채점
│   └── fastAPI_start/stop/show.sh  # 검색 서버 백그라운드 실행 · 종료 · 로그
│
├── eval/                       # 평가 (10장)
│   ├── README.md               # 평가 실행 방법 · 옵션 · 지표
│   ├── dataset.py              # 평가셋 형식 · 불러오기 (golden · scoring 공통)
│   ├── golden/                 # 평가셋(질의 + 정답) 만들기 · LLM 판정 · 판정 보충
│   ├── scoring/                # 검색 실행 · 지표 · 리포트, 임베딩 · LLM 응답 · 리랭커 점수 캐시
│   ├── datasets/               # 평가셋 · 판정 파일 (v1 ~ v6, 지금 기준 v6)
│   ├── eval_result/            # 회차별 평가 결과 문서
│   ├── llm_responses.jsonl     # LLM 응답 저장본 (같은 호출은 다시 쓴다)
│   ├── reports/                # (git ignore) 실행 결과 report.md · items.jsonl
│   └── cache/                  # (git ignore) 질의 임베딩 캐시
│
├── docs/                       # eval_datasets.xlsx (평가셋을 엑셀로)
├── data/                       # (git ignore) raw/expc (평가셋용 해석례 원본)
├── logs/                       # (git ignore) api/app · access-YYYY-MM-DD.log, batch/<배치>-YYYY-MM-DD.log
├── notebooks/                  # 탐색용
├── web/                        # (Phase 3) 프론트엔드
└── tests/
    ├── fixtures/               # 실제 API 응답 샘플 (난민법 eflaw 본문)
    ├── unit/                   # src 구조를 따라감: core/, domain/, api/, features/search/, batch/, eval/
    │                           #   test_structure.py: 폴더 사이 import 방향 검사
    └── integration/            # 원격 Milvus · PostgreSQL 연결 (uv run pytest -m integration)
```

**의존 방향:** `main · api → features/<기능> → core · domain → common`, `scripts → batch → core · domain → common`. API 쪽(`features`, `api`)과 배치(`batch`)는 서로 import 하지 않고, 기능끼리도 import 하지 않습니다 (`tests/unit/test_structure.py`가 검사). Agent는 검색을 **Tool로 감싸서** 쓰기 때문에, Phase 2 코드를 고치지 않고 Phase 3을 올릴 수 있습니다.

---

## 5. 데이터 모델

법령은 **"법령(정체성)"과 "법령 버전(특정 시행일의 본문)"을 분리**해서 저장합니다.

```
Law              (law_id[법령ID], 법령명, 법령구분[법률/대통령령/부령…], 소관부처)
 └─ LawVersion   (version_key = {법령일련번호}_{시행일자}, law_id, 공포일자, 시행일자, 제·개정구분,
                  valid_from, valid_to, content_hash)
     └─ Article  (article_id = {version_key}:{조문번호}, 조문제목, 편/장/절 경로, 본문(항·호·목 포함), 삭제 여부)

Precedent        (prec_id, 사건번호, 사건명, 법원명, 선고일자, 사건종류, 판시사항, 판결요지, 전문)
RawDocument      (target, doc_id, body, fetched_at)       # API 응답 원본 JSON (eflaw 의 doc_id = version_key)
BatchRun         (job, status, started_at, finished_at, host, params, stats, error)   # 배치 실행 기록
Reference        (from_type, from_id, to_type, to_id, raw_text)   # 조문↔조문, 판례→참조조문
IndexState       (index_name, version_key, content_hash, valid_from, valid_to)   # Milvus 색인마다의 반영 상태
Term             (용어, 정의, 동의어)                                 # 법령용어 사전
```

- `Reference` 테이블이 있으면 "이 조문을 인용한 판례", "이 법률의 위임을 받은 시행령 조문"을 그래프처럼 따라갈 수 있습니다. Agent에서 특히 유용합니다. 지금은 조문 → 조문 인용(인용 지도)을 `scripts.sync reference`가 채웁니다. 조문 키는 버전과 무관한 `{law_id}:{조문번호}`이고, 오늘의 현행 조문만 담습니다.
- **버전 식별자는 (법령일련번호, 시행일자) 쌍입니다.** 한 법령일련번호에 시행일자가 여러 개인 경우가 실제로 있습니다(부칙으로 일부 조문의 시행일을 늦춘 경우).
- **유효기간 `[valid_from, valid_to)`**: `valid_from`은 시행일자, `valid_to`는 같은 법령의 다음 버전 시행일자입니다. 다음 버전이 없으면 `9999-12-31`이고, 폐지 버전은 `valid_from`과 같아 빈 구간이 됩니다.
  - 검색은 항상 현행만: `valid_from <= 오늘 < valid_to` (과거 시점 검색은 하지 않음)
  - 시행예정 버전이 들어오는 순간 직전 버전의 `valid_to`가 정해지므로, **시행일이 지나면 아무 작업 없이 검색 결과가 바뀝니다.**
  - 효력이 끝나고 30일이 지난 버전(`valid_to <= 오늘 - 30일`)은 배치가 원본 · 조문 · 색인까지 지웁니다. DB에는 현행과 시행예정 버전(그리고 효력이 끝난 지 30일이 안 된 버전)만 남습니다. 검색은 유효기간으로 바로 거르므로 결과는 같고, 30일은 시행예정 버전의 시행일 연기 · 취소처럼 잘못 끝난 것으로 처리된 버전을 API를 다시 부르지 않고 되살리기 위한 여유입니다.

**역할 분담:** PostgreSQL은 원문·관계·버전 정보의 기준 저장소(source of truth)이고, Milvus는 검색용 인덱스입니다. Milvus 데이터는 언제든 PostgreSQL에서 다시 만들 수 있게 합니다. API 응답 원본도 PostgreSQL(`raw_document`)에 두므로 **PostgreSQL만 백업하면 전부 복구할 수 있습니다** (Milvus 백업은 다시 임베딩하는 시간을 줄이는 용도).

### Milvus collection 스키마 (초안)

`law_chunks` (판례는 같은 구조의 `precedent_chunks`)

| 필드 | 타입 | 용도 |
|---|---|---|
| `chunk_id` | VARCHAR (PK) | `{version_key}:{article_no}:{seq}` 형태 |
| `version_key` | VARCHAR | `{법령일련번호}_{시행일자}`. 버전 단위 삭제·유효기간 갱신에 사용 |
| `law_id`, `mst`, `article_id` | VARCHAR | PostgreSQL 원문 조회용 |
| `law_name` | VARCHAR | 표시·필터 |
| `law_type` | VARCHAR | 법률 / 대통령령 / 부령 … 필터 (partition key 후보) |
| `article_no` | VARCHAR | 조문번호 (가지번호 포함, 예: `3의2`) |
| `valid_from` | INT64 | 시행일자 `YYYYMMDD` |
| `valid_to` | INT64 | 다음 버전 시행일자 `YYYYMMDD` (없으면 `99991231`) |
| `text` | VARCHAR | 계층 헤더가 붙은 청크 본문 |
| `dense_vector` | FLOAT_VECTOR | 의미 검색 (HNSW, COSINE) |
| `sparse_vector` | SPARSE_FLOAT_VECTOR | 키워드 검색 (SPARSE_INVERTED_INDEX, IP) |

- `valid_from`, `valid_to`, `version_key`, `law_type`, `law_id`에 스칼라 인덱스를 겁니다.
- 내용이 바뀐 버전은 청크를 지우고 다시 넣습니다(재임베딩). 유효기간만 바뀐 버전은 `partial_update`로 `valid_from`/`valid_to`만 갱신합니다(재임베딩 없음).
- 효력이 끝나고 30일 지난 버전은 PostgreSQL에서 지워지고, 다음 색인 반영 때 Milvus에서도 지워집니다.

---

## 6. 데이터 동기화 (전체 배치 · 일배치)

### 법이 바뀌는 경우와 처리

| 경우 | 감지 방법 | 처리 |
|---|---|---|
| 개정·제정 공포 (새 버전) | `lsHstInf`(법령 변경이력) `regDt=날짜` | 새 버전 저장 → 직전 버전 `valid_to` 확정 |
| 시행일 도래 (시행예정 → 현행) | 이벤트 없음 | 유효기간 필터로 자동 반영. 효력이 끝난 직전 버전은 30일 뒤 배치에서 삭제 |
| 기존 버전 데이터 정정 | `lsHstInf`에 옛 버전도 나옴 | 원본 해시가 바뀌었으면 재저장·재색인 |
| 데이터 삭제 | `delHst`(삭제 데이터) `knd=1&delDt=날짜` | 해당 법령일련번호의 버전 삭제 |
| 폐지 | 개정과 같음 (제·개정구분 "폐지") | 폐지 버전은 빈 유효기간 → 시행일이 지나면 법령째 삭제 |
| 연혁 (이미 효력이 끝난 버전) | `lsHstInf` 항목의 `현행연혁코드`가 "연혁" | 본문을 받지 않고 건너뜀 |

실제 호출해 보니 `lsHstInf`는 하루에 150~300건 정도의 버전을 돌려줍니다. 이 중 상당수는 연혁이라 건너뜁니다(2026-11~12 한 달 치에서 새로 저장된 2,840개 중 2,463개가 시행일이 이미 지난 버전이었음).

### 처리 흐름 (버전 하나)

```
본문 조회(eflaw, MST+efYd) → 원본 해시 비교 ─(같음)→ 건너뜀
                                └─(다름)→ 파싱 → 원본 · 조문을 함께 PostgreSQL 저장
→ 영향받은 법령의 유효기간 재계산
                    (여기까지가 모든 기능이 같이 쓰는 법령 데이터)
→ 색인마다 따로 Milvus 반영 (scripts.sync index, 지금은 검색 색인 search 하나)
     · 내용이 바뀐 버전: 청크 삭제 후 다시 넣기 (재임베딩)
     · 유효기간만 바뀐 버전: valid_from/valid_to 만 partial update
     · PostgreSQL 에서 지워진 버전: 색인에서 삭제
```

색인마다 반영 상태를 `index_state` 테이블에 색인 이름별로 따로 저장합니다. 그래서 반영이 중간에 실패해도 `index`로 차이만 다시 맞출 수 있고, 한 색인을 다시 만들어도(`--rebuild`) 다른 색인은 그대로입니다. 색인마다 청킹 · 임베딩 모델 · 컬렉션이 다를 수 있습니다(`core/indexes/<색인>.py`, `batch/<색인>_index/`).

예전에는 `law_version`의 `indexed_hash` · `indexed_valid_*` 컬럼에 색인 하나의 상태를 저장했습니다. 검색 색인을 처음 반영할 때 이 값을 `index_state`로 옮기므로 다시 색인하지 않습니다(옛 컬럼은 그 뒤로 쓰지 않음).

원본(`raw_document`)은 조문과 한 트랜잭션으로 저장합니다. API에서 삭제된 법령의 원본은 남기고, 효력이 끝나 지운 버전의 원본은 함께 지웁니다. 배치를 실행할 때마다 `batch_run`에 시작 · 종료 시각, 상태, 처리 건수, 오류가 남고 관리자 화면(`/admin`)의 배치 내역에서 볼 수 있습니다. 배치 내역은 배치 종류 · 상태 · 기간 · 검색어(오류 내용 · 실행한 컴퓨터)로 찾고 20건씩 넘겨 봅니다. 검색 조건은 주소(`/admin#batch?job=law_daily&status=failed&page=2`)에 남아 새로고침이나 링크 공유에도 유지됩니다.

### 배치 종류

| 명령 | 용도 | 동작 |
|---|---|---|
| `scripts.sync law full` | 최초 적재, 가끔 점검 | `eflaw` 목록(`nw=2,3`: 시행예정+현행)을 받습니다. DB에 이미 있는 버전은 건너뜁니다. `--refetch`를 주면 모두 다시 받아, 변경이력에 나오지 않아 일배치가 놓친 정정까지 잡습니다(실행 기록의 "정정" 건수). 내용이 같은 버전은 다시 임베딩하지 않습니다. 끝나면 효력이 끝나고 30일 지난 버전을 지웁니다. |
| `scripts.sync law daily` | 매일 (cron) | 마지막 성공일 3일 전부터 오늘까지 하루씩 `lsHstInf` + `delHst`를 반영합니다. 연혁 버전은 받지 않습니다. 하루가 끝날 때마다 진행 상태(`sync_state`)를 저장하므로 실패해도 그 날짜부터 이어서 합니다. 끝나면 효력이 끝나고 30일 지난 버전을 지웁니다. |
| `scripts.sync law import-raw` | 파일로 받아 둔 원본을 DB로 (한 번) | `data/raw`의 법령 · 판례 JSON을 `raw_document`로 옮깁니다. API를 부르지 않습니다. DB의 버전과 내용이 다른 파일은 옮기지 않습니다. |
| `scripts.sync law fill-raw` | 원본이 없는 버전 채우기 (한 번) | 원본이 없는 법령 버전만 API로 다시 받습니다. 그사이 정정된 버전은 조문도 새 내용으로 바뀌고 색인에 반영됩니다. |
| `scripts.sync reference` | 인용 지도 (매일, 자동) | 현행 조문 본문의 인용("법 제29조", "「민법」 제750조", "같은 법 시행령 제5조")을 조문으로 해석해 `reference` 테이블을 통째로 다시 만듭니다. PostgreSQL만 쓰고 30~40초 걸립니다. `law full · daily · fill-raw`가 끝나면 색인보다 먼저 자동으로 실행됩니다(`--no-index`여도 실행). |
| `scripts.sync index [색인]` | Milvus 반영 · 복구 | API 호출 없이 PostgreSQL ↔ 색인 차이만 반영합니다. 색인을 주지 않으면 전부, `--rebuild`면 그 색인만 전체 재색인(청킹 · 임베딩 모델 변경 시). `law full · daily`가 끝나면 자동으로 실행됩니다. 예전 명령 `law reindex [--all]`도 그대로 됩니다. |

- 모든 단계가 **멱등**이라 같은 날짜를 다시 돌려도 결과가 같습니다. 늦게 등록되는 데이터를 놓치지 않도록 일배치는 최근 3일을 겹쳐서 다시 확인합니다(`--overlap-days`).
- `--no-index`를 주면 PostgreSQL까지만 반영합니다(인용 지도 포함). Milvus는 나중에 `index`로 한꺼번에 반영합니다.
- 법령과 판례는 **실행 단위와 진행 상태(`sync_state`의 `law_daily` / `prec_daily`)를 분리**합니다. 한쪽이 실패해도 다른 쪽은 영향이 없고, 주기도 따로 정할 수 있습니다. API 클라이언트·DB·Milvus 연결 같은 인프라만 같이 씁니다.
- 판례의 참조조문은 "법령명 + 조문번호"로 저장하고 검색 시 현행 조문과 연결하므로, 두 배치의 실행 순서에 의존하지 않습니다. 선고 당시 조문 본문은 판례 원문에만 있습니다.
- 판례 동기화(`scripts.sync prec full|daily`)는 명령만 있고 아직 구현 전입니다(판례 목록의 날짜 필터 파라미터 확인 후 추가 예정).

---

## 7. 검색(RAG) 설계 포인트

| 항목 | 방향 | 이유 |
|---|---|---|
| **청크 단위** | 기본 **조(條)** 단위. 너무 길면 항 단위로 나누고, 모든 청크 앞에 `「법령명」 제N장 > 제M조(제목)` 헤더를 붙임 | 법률 질의의 답은 대부분 특정 조문이고, 인용도 조문 단위로 함 |
| **판례 청크** | 판시사항·판결요지를 별도 청크로 만들고, 전문은 길이 기준으로 분할 | 요지만으로 검색되는 경우가 많음 |
| **하이브리드 검색** | Milvus `hybrid_search`로 dense + sparse 두 필드를 동시에 검색하고 `RRFRanker`로 결합 | 법률 용어나 조문번호는 정확히 일치해야 하는 경우가 많아 dense만으로는 부족. 별도 검색엔진 없이 Milvus 하나로 처리 |
| **Sparse 벡터** | ① `bge-m3`의 sparse 출력을 그대로 사용하거나 ② Kiwi 형태소 분석 기반 BM25 가중치를 직접 계산해 넣는 방식 중 평가로 결정 | 조사·어미 때문에 공백 기준 토큰화는 품질이 낮음. Milvus 내장 BM25 함수는 한국어 analyzer 지원 여부를 확인한 뒤 검토 |
| **임베딩** | 다국어/한국어 지원 모델(예: `bge-m3`, dense+sparse 동시 생성)로 시작하고 평가 후 교체 | `encoder.py` 추상화로 교체 비용을 낮춤 |
| **구조화 쿼리 우선** | "민법 제750조", "2019다12345" 같은 패턴은 정규식으로 인식해 DB에서 직접 조회 | 검색보다 빠르고 정확함 |
| **용어 확장** | 법령용어 사전으로 일상어 → 법률용어 확장 (예: "월세" → "차임") | 일반 사용자 질의와 법률 문언 사이의 차이를 메움 |
| **컨텍스트 확장** | 검색된 조문이 인용하는 조문, 정의 조항(제2조), 관련 판례 요지를 추가 | 조문 하나만으로는 해석이 불완전한 경우가 많음 |
| **답변 검증** | 답변에 나온 인용이 실제 컨텍스트에 있는지 후처리로 확인 | 존재하지 않는 조문을 만들어내는 문제 방지 |

---

## 8. Agent 확장 계획 (Phase 3)

Phase 2의 기능을 **Tool**로 노출하고, LLM이 여러 단계로 조사하게 합니다.

| Tool | 설명 |
|---|---|
| `search_law(query)` | 현행 조문 하이브리드 검색 |
| `get_article(law_name, article_no)` | 현행 조문 원문 조회 |
| `search_precedent(query, court?, date_range?)` | 판례 검색 |
| `get_precedent(case_no)` | 판례 상세 (판시사항, 요지, 참조조문) |
| `follow_references(article_id)` | 인용·위임 관계 탐색 (법률 → 시행령 → 시행규칙) |
| `lookup_term(term)` | 법령용어 정의 |
| `live_law_api(...)` | 색인에 없는 최신 자료를 Open API에서 실시간 조회 (fallback) |

**예상 흐름:** 질문 분석 → 관련 법령 탐색 → 조문 원문 확인 → 하위법령·정의 조항 확인 → 판례로 해석 확인 → 근거를 인용하며 답변.

**구현 방식:** API 키를 쓰지 않으려고 도구 호출 반복은 Claude Code CLI(`claude -p`, 구독)에 맡깁니다. 도구는 API 서버 안의 MCP 엔드포인트(`POST /mcp`)로 내보내고, CLI 는 `--mcp-config` 로 여기에 붙습니다(내장 도구는 끄고 lawlens 도구만 허용). 이미 올라간 검색 모델을 그대로 쓰고, 다른 MCP 클라이언트에서도 같은 도구를 쓸 수 있습니다. 지금 도구는 `search_law` · `get_article` · `follow_references` 세 개이고, 판례 · 용어 · 실시간 조회 도구는 데이터가 준비되면 추가합니다(판례 · 용어 테이블은 아직 비어 있음).

---

## 9. 기술 스택 (초안)

| 영역 | 선택 | 비고 |
|---|---|---|
| 언어 | **Python 3.14**, `uv` | 버그 수정 지원 중(~2030-10). pymilvus 3.0.3·torch 2.15·kiwipiepy 0.24.1·sentence-transformers 6.2 모두 3.14 지원 확인 (2026-11 기준). 3.15는 pymilvus 지원 목록에 아직 없음 |
| API 서버 | FastAPI | 답변 스트리밍은 SSE |
| 메타데이터 DB | PostgreSQL | |
| 벡터 DB | **Milvus Standalone v3.0.5** (`milvusdb/milvus:v3.0.5`, Docker Compose: etcd + MinIO + milvus) | dense·sparse 하이브리드 검색과 스칼라 필터를 한 곳에서 처리. 관리 UI는 Attu |
| Milvus 클라이언트 | **`pymilvus>=3.0.2,<3.1`** | Milvus 3.0.5 릴리스 노트의 호환 Python SDK가 3.0.2. 2.6.x 클라이언트와 섞어 쓰지 않음 |
| 키워드 검색 | Milvus sparse 벡터 (bge-m3 sparse 또는 Kiwi 기반 BM25) | 별도 검색엔진을 두지 않음 |
| 임베딩 / 리랭커 | `bge-m3` (KURE-v3 dense 색인도 유지, 4차 평가에서 더 정확하지만 메모리 약 3배. `SEARCH_INDEX`) / Sonnet 재정렬 | 평가 결과로 결정 |
| LLM | Claude 등, 설정으로 교체 가능 | `core/llm.py`에서 추상화 |
| 작업 실행 | 처음에는 CLI 스크립트 + cron → 필요 시 Prefect 등 | |
| 테스트 / 품질 | pytest, ruff, mypy | |

---

## 10. 평가

검색 품질을 숫자로 보지 않으면 개선 방향을 정하기 어렵기 때문에 평가셋을 먼저 만들고, 검색을 바꿀 때마다 같은 평가셋으로 비교합니다.

**정답 단위는 조문**(법령 ID + 조문번호)입니다. 청크나 버전 ID는 재색인·개정 때 바뀌어 평가셋이 깨지기 때문입니다.

| 평가셋 | 만드는 방법 | 특징 |
|---|---|---|
| **A. 법령해석례** (`expc.jsonl` → 질의를 다시 쓴 `expc_rewrite`) | 법제처 법령해석례의 질의요지 → 안건명·회답·질의요지에 인용된 조문 | 실제 질의 + 공식 근거라 정답 품질이 좋음. 질의요지에 정답이 적혀 있어 법령명·조문번호를 가린 `expc_masked`(주 지표)와 원문 `expc_raw`로 나눔. 안건명·회답의 조문 = 핵심(2), 질의요지에만 나온 조문 = 관련(1) |
| **B. 조문→질문(합성)** (`synth.jsonl`) | 현행 조문을 법령 종류별 비율로 뽑아 Claude 가 일반인 질문(`situation`)·용어 질문(`term`)을 생성. 정답 = 원래 조문 | 법령 전체에 고르게 퍼짐. 법령명·조문번호·원문 구절이 들어간 질문은 걸러 냄 |
| **C. 일반인 상황** (`scenario.jsonl`) | 생활 분야 15개의 상황을 조문을 보여 주지 않고 Codex 가 생성. 정답은 검색 후보를 모아 판정해서 붙임 | 일상어로 쓴 질의(상황 설명 `scenario_user` · 짧은 검색어 `scenario_short`)라 실제 일반인 질의에 가까움 |

전체 점수는 A 0.6 · C 0.3 · B 0.1 로 가중 평균합니다. 만드는 방법과 정답 판정은 [eval/golden/README.md](eval/golden/README.md)에 있습니다.

- **검색 지표:** Recall@5/10/20, Hit@10, MRR@10, nDCG@10, Hit@1, 지연시간 p50/p95 — 데이터셋 · 질의 유형 · 검색 방식(hybrid/dense/sparse)별로 집계
- **한계:** 정답이 불완전합니다(평가셋에 없는 조문도 실제로는 관련 있을 수 있음). 절대값보다 **같은 평가셋에서의 비교**에 쓰고, 오답은 `items.jsonl`로 확인합니다.
- **답변 지표(예정):** 인용 정확도(인용한 조문이 실제로 존재하고 근거가 되는지), 근거 충실도(faithfulness)
- **회귀 방지:** 청킹·임베딩·리랭커를 바꿀 때마다 `scripts.eval run` 실행 (실행 방법 · 옵션은 [eval/README.md](eval/README.md))

---

## 11. 로드맵

- [ ] **Phase 1 – 수집**
  - [x] Open API `OC` 발급, `.env` 설정
  - [x] `lawgo` 클라이언트 (목록/본문, 페이지네이션, rate limit)
  - [x] 법령 파서 (조/항/호/목)
  - [x] PostgreSQL 스키마 + 유효기간 모델
  - [x] 전체 배치 · 일배치 (개정·정정·삭제·폐지 반영)
  - [x] Docker 환경에서 PostgreSQL · Milvus 연동 확인
  - [x] 현행법령 전체 적재 (백업 복원: 6,636개 버전, 청크 298,560건)
  - [ ] 일배치 cron 등록
  - [ ] 판례 파서 · 판례 일배치
- [ ] **Phase 2 – RAG**
  - [ ] 평가셋 초안
  - [x] Milvus Standalone 구성 + collection 스키마 생성
  - [x] 조문 청킹 + dense/sparse 인코딩 + Milvus 적재
  - [x] Milvus hybrid_search + 유효기간 필터 + 법령 종류 필터
  - [x] 구조화 쿼리 처리 ("법령명 제N조" → 조문 바로가기)
  - [x] `/api/search` + 검색 화면
  - [x] 인용 지도 + 검색 결과의 연결 조문 (인용하는 조문 · 정의 조항 · 인용받는 조문)
  - [ ] 리랭커
  - [x] 인용 포함 답변 생성 + 인용 검증 (인용 번호가 근거에 있는지까지)
  - [x] `/api/answer` API (한 번 묻고 답하기)
  - [x] 검색 화면 답변 카드, 챗봇 화면(`/chat`, 후속 질문 · 기록은 브라우저에 저장)
  - [ ] 답변 평가 (법령해석례 회답 · 인용 조문 기준), 스트리밍
- [ ] **Phase 3 – Agent**
  - [x] Tool 정의(법령 검색 · 조문 보기 · 연결 조문) 및 Agent 루프 (Claude Code CLI + MCP)
  - [x] 참조 그래프 탐색 (`follow_references`: 인용 · 위임 · 정의 조항 · 인용받는 조문)
  - [x] 웹 UI (챗봇 화면의 에이전트 켜기, 진행 단계 · 근거 조문 표시)
  - [x] MCP 서버로 Tool 노출 (`POST /mcp`, 에이전트 실행 안에서만 도구 호출)
  - [ ] 판례 · 용어 도구 (데이터 수집 후), 답변 평가로 챗봇과 비교

---

## 12. 시작하기

```bash
# 1. uv 설치 (최초 1회)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. 의존성 설치 — Python 3.14 는 uv 가 자동으로 받음
uv sync                       # 기본 (API·수집·Milvus 클라이언트)
uv sync --extra ml            # + 임베딩/형태소 (torch, FlagEmbedding, kiwipiepy) — 수 GB

# 3. 환경 변수
cp .env.example .env          # LAW_API_OC=<발급받은 OC 값>

# 4. 인프라 (Milvus standalone + etcd + MinIO + Attu + milvus-backup + PostgreSQL)
docker compose up -d          # Attu: http://localhost:3000, milvus-backup: http://localhost:8080
                              # DB 데이터는 named volume(lawlens_*), Milvus 백업은 ./volumes/milvus-backup
                              # 주의: docker compose down -v 는 named volume(모든 DB 데이터)을 삭제한다
                              # Tailscale 로도 열려면 docker-compose.override.yml(커밋 안 함)에 포트를 더하고
                              # scripts/start.sh 로 올린다 (Tailscale 연결 확인 후 compose up, 포트 점검)

# 5. 법령 적재 · 색인 (6장 참고)
uv run python -m scripts.init_milvus
uv run python -m scripts.sync law full --query 난민법      # 소량으로 먼저 확인
uv run python -m scripts.sync law full                    # 현행+시행예정 약 6,700건 (API만 40분 내외, 임베딩 별도)
uv run python -m scripts.sync law daily                   # 이후 매일 (cron)

# 6. 검색 서버 (ml extra 필요, bge-m3 를 처음 한 번 내려받음 약 2.3GB)
uv run uvicorn lawlens.main:app           # 검색 화면 http://localhost:8000/ , API 문서 /docs
                                              # 시작 후 15초 정도 모델을 불러온다 (/health 의 model: ready)
```

### 검색 화면 보기 (적재를 마친 뒤 매번)

법령 적재 · 색인(위 5단계)을 한 번 끝냈다면, 이후에는 인프라를 켜고 검색 서버만 띄우면 됩니다.

```bash
docker compose up -d                   # Milvus · PostgreSQL 등 켜기 (PC 재시작 후에는 꺼져 있음)
docker compose ps                      # milvus-standalone 이 healthy 인지 확인
uv run uvicorn lawlens.main:app    # 검색 서버
```

| 주소 | 내용 |
|---|---|
| http://localhost:8000/ | 검색 화면 (사용자) |
| http://localhost:8000/admin | 관리자 화면: 접속량 · 에러 로그 · 배치 내역 |
| http://localhost:8000/docs | API 문서 |
| http://localhost:8000/health | 서버 상태. `"model": "ready"` 가 나오면 검색 가능 |

- 검색 결과 카드의 **연결 조문 N**을 누르면 그 조문이 인용하는 조문, 같은 법령(시행령 · 시행규칙이면 상위 법률)의 정의 조항, 그 조문을 인용하는 조문(같은 법령 → 시행령 · 시행규칙 → 다른 법령 순, 30개까지)이 펼쳐집니다. 검색 결과에도 있는 조문은 "검색 결과 N위"로 표시합니다. 인용 지도(`scripts.sync reference`)를 만든 뒤에 나옵니다. API: `POST /api/related/counts`(조문 키별 수), `GET /api/related/{law_id}/{조문번호}`.
- **답변 API** `POST /api/answer` `{"question": "..."}`: 검색 상위 조문(기본 6개, `ANSWER_SOURCES`)에 정의 조항과 인용하는 조문을 붙여 LLM(`ANSWER_MODEL`, 비우면 `LLM_MODEL`)에 보내고, 문장마다 `[n]`으로 근거를 단 답변을 돌려줍니다. 근거에 없는 번호는 지우고 `invalid_citations`로 알리며, 인용이 하나도 없으면 `found: false`입니다. 질문마다 답변 LLM 1회에 검색 설정의 바꿔 쓰기 · 재정렬 호출이 더해집니다(Sonnet 재정렬 + 답변 기준 10~20초). 이미 검색한 결과의 조문 키(`keys`)를 주면 검색 없이 답변 LLM만 부르고, 없으면 검색해서 검색 결과 목록(`search`)도 함께 돌려줍니다.
- 검색 화면은 검색하면 결과를 먼저 보여 주고, 그 상위 조문 키로 답변을 이어서 받아 결과 위에 답변 카드를 채웁니다(재정렬을 두 번 하지 않음). 답변의 인용 번호나 근거 목록을 누르면 조문 전체가 열립니다. 서버 `.env`에 `ANSWER_MODEL`을 정해 두세요(비우면 `LLM_MODEL`).
- **대화 API** `POST /api/chat` `{"messages": [{"role": "user"|"assistant", "content": "...", "keys": [...]}, ...]}`: 마지막 메시지가 이번 질문입니다. 대화 기록은 서버에 저장하지 않고 화면(브라우저 localStorage, 최대 50개 대화)이 갖고 있다가 최근 대화를 매번 함께 보냅니다. 이전 대화가 있으면 LLM으로 질문을 대화 없이도 통하는 검색 질의로 바꿔 써서 검색하고(`search_query`), 직전 답변이 인용한 조문(`keys`, 앞 3개)을 근거에 이어 붙입니다. 후속 질문은 LLM 2회라 15~25초 걸립니다.
- **에이전트 API** `POST /api/agent` (요청은 `/api/chat` 과 같음): Claude Code CLI(`AGENT_MODEL`, 기본 sonnet, 구독)가 도구(법령 검색 · 조문 보기 · 연결 조문 따라가기)를 필요한 만큼 부르며 조사한 뒤 답합니다. 응답은 NDJSON 스트림으로, 도구를 부를 때마다 `{"type": "step", "label": "검색: …"}`, 마지막에 `{"type": "done", "result": {…}}`(실패하면 `error`)를 보냅니다. 답변의 `[n]` 은 도구 결과에 매긴 조문 번호이고 인용 검증은 답변 API 와 같습니다. 도구 호출은 질문당 `AGENT_MAX_TOOLS`(12)번, 전체 `AGENT_TIMEOUT`(240)초까지입니다. 시험해 본 질문은 도구 2~4번, 10~15초였습니다. 도구마다 검색 설정의 재정렬 LLM 이 더해집니다.
- 챗봇 화면 `/chat` (상단 메뉴 **챗봇**): 지난 대화 목록 · 새 대화 · 지우기, 답변의 인용 번호를 누르면 조문 전체가 열립니다. 검색 화면 답변 카드의 **챗봇으로 이어 묻기**로 그 질문과 답변을 챗봇으로 옮길 수 있습니다. 입력창 아래 **에이전트**를 켜면 `/api/agent` 로 답하고, 조사 단계가 실시간으로 보이며 답변에 "찾아본 과정"이 남습니다.
- 서버가 뜬 직후에는 bge-m3 모델을 불러오느라 검색이 바로 되지 않습니다. `/health` 에서 `ready` 를 확인하고 검색합니다.
- WSL2 에서 띄우면 Windows 브라우저에서 `localhost:8000` 으로 바로 열립니다. 안 열리면 `--host 0.0.0.0` 을 붙여 실행합니다. 이때는 같은 네트워크의 누구나 관리자 화면(접속 IP · 에러 내용)까지 볼 수 있습니다. 아직 로그인이 없으므로 외부에 공개하기 전에 `/admin` 과 `/api/admin` 에 인증을 붙여야 합니다.
- `milvus-standalone` 이 계속 꺼지거나 unhealthy 면 `docker logs milvus-standalone` 으로 원인을 확인합니다.
- 끌 때는 서버를 `Ctrl+C` 로 멈추고 `docker compose stop` 을 실행합니다. `docker compose down -v` 는 DB 데이터까지 지우므로 쓰지 않습니다.

**개발 명령**

```bash
uv run pytest          # 테스트
uv run ruff check .    # 린트
uv run ruff format .   # 포맷
uv run mypy src scripts  # 타입 체크
```

---

## 고지

LawLens는 법령 정보 검색을 돕는 도구이며 **법률 자문을 제공하지 않습니다.** 답변에는 항상 근거 조문과 시행일자를 함께 표시하고, 중요한 판단은 원문과 전문가 확인을 거치도록 안내합니다. 데이터의 출처는 법제처 국가법령정보센터이며, Open API 이용약관을 따릅니다.
