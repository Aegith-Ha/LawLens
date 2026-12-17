# scripts

명령줄 실행 파일 모음입니다. **프로젝트 루트(`lawlens/`)에서** `uv run python -m scripts.<이름>` 형태로 실행합니다.

모든 명령은 `--help`로 옵션을 볼 수 있습니다.

```bash
uv run python -m scripts.sync --help
```

| 파일 | 용도 | 필요한 것 |
|---|---|---|
| [sync.py](sync.py) | 동기화. `law`: 법령 수집·적재·색인 (전체 배치 / 일배치 / 재색인), `prec`: 판례 (구현 예정) | `.env`의 `LAW_API_OC`, PostgreSQL, Milvus |
| [ingest.py](ingest.py) | 원본(raw) 수집만. 판례, 평가셋용 법령해석례 | `LAW_API_OC`, PostgreSQL(`expc` 제외) |
| [init_milvus.py](init_milvus.py) | Milvus collection 생성 | Milvus |
| [eval.py](eval.py) | 평가셋 만들기 · 검색 평가 | PostgreSQL, Milvus (B 만들기는 `ANTHROPIC_API_KEY`) |

PostgreSQL과 Milvus는 `docker compose up -d`로 띄웁니다.

---

## sync.py — 동기화

대상별로 하위 명령이 나뉩니다. 법령과 판례는 따로 실행되고 진행 상태도 따로 저장되므로, 한쪽이 실패해도 다른 쪽에 영향이 없습니다.

```bash
uv run python -m scripts.sync law --help
uv run python -m scripts.sync prec --help
```

## sync law — 법령 동기화

API에서 법령(`eflaw`)을 받아 **파싱 → PostgreSQL(원본 · 조문) → Milvus** 순서로 반영합니다. 테이블은 처음 실행할 때 자동으로 만들어집니다. 처리 방식은 [README 6장](../README.md#6-데이터-동기화-전체-배치--일배치)에 있습니다.

### law full — 전체 배치

최초 적재할 때 씁니다. 현행과 시행예정 버전만 받고(연혁은 받지 않음), DB에 이미 있는 버전은 건너뜁니다. 끝나면 효력이 끝나고 30일 지난 버전을 지웁니다.

```bash
uv run python -m scripts.sync law full --query 난민법   # 일부만 (동작 확인용)
uv run python -m scripts.sync law full                 # 현행 + 시행예정 전체 (약 6,700건)
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--query` | 없음 (전체) | 법령명 검색어 |
| `--max-pages` | 없음 | 최대 페이지 수 (1페이지 = 100건) |
| `--refetch` | 끔 | DB에 있는 버전도 다시 조회 |
| `--no-index` | 끔 | Milvus 반영 생략 (PostgreSQL까지만) |

### law daily — 일배치

매일 cron으로 실행합니다. 마지막 성공일 3일 전부터 오늘까지 하루씩 **법령 변경이력**과 **삭제 데이터**를 반영합니다. 변경이력에 섞여 나오는 연혁 버전은 받지 않고, 끝나면 효력이 끝나고 30일 지난 버전(개정이 시행된 직전 버전, 폐지된 법령)을 원본 · 조문까지 지웁니다. 중간에 실패해도 다음 실행 때 이어서 합니다.

```bash
uv run python -m scripts.sync law daily
uv run python -m scripts.sync law daily --since 20261101 --until 20261110   # 기간 지정
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--since` | 마지막 성공일 − 겹침 일수 | 시작일 `YYYYMMDD` |
| `--until` | 오늘 | 종료일 `YYYYMMDD` |
| `--overlap-days` | `3` | 마지막 성공일 이전 며칠을 다시 확인할지 |
| `--no-index` | 끔 | Milvus 반영 생략 (인용 지도는 만듦) |

cron 예시 (매일 새벽 3시):

```cron
0 3 * * * cd /home/<사용자>/lawlens && ~/.local/bin/uv run python -m scripts.sync law daily >> logs/sync_law.log 2>&1
```

### law import-raw · fill-raw — 원본 채우기

API 응답 원본은 PostgreSQL의 `raw_document`에 저장합니다. 원본을 파일(`data/raw/`)로 두던 때 적재한 버전은 DB에 원본이 없으므로 한 번 채워야 합니다. 원본이 모두 있어야 전체 재색인(`index --rebuild`)을 할 수 있습니다.

```bash
uv run python -m scripts.sync law import-raw                       # data/raw 의 법령 · 판례 파일을 DB 로 (API 호출 없음)
uv run python -m scripts.sync law import-raw --raw-dir /백업/raw    # 다른 폴더에서
uv run python -m scripts.sync law fill-raw --limit 10              # 남은 것만 API 로, 10건 시험
uv run python -m scripts.sync law fill-raw                         # 남은 것 전부
```

- `import-raw`는 DB에 있는 버전과 내용(해시)이 다른 파일은 옮기지 않습니다. 파일은 지우지 않습니다.
- `fill-raw`는 그사이 정정된 버전의 **조문도 새 내용으로 바꾸고** 색인에 반영합니다. 평가 도중에는 실행하지 않습니다.
- 중간에 멈춰도 다시 실행하면 남은 것만 이어서 합니다.

### 실행 기록

`sync` 명령을 실행할 때마다 `batch_run`에 기록이 남습니다(수집과 색인은 따로). 법령 수집은 **새 버전**(DB에 없던 버전), **정정**(이미 있던 버전의 내용이 바뀜), 변경 없음을 나눠 셉니다. 정정된 법령 이름은 `logs/batch/law_sync-날짜.log`에 남습니다. 관리자 화면 http://localhost:8000/admin#batch 에서 봅니다.

## sync reference — 인용 지도

현행 조문 본문의 인용을 해석해 `reference` 테이블(조문 → 조문)을 통째로 다시 만듭니다. PostgreSQL만 쓰고(약 20만 조문, 30~40초) API · Milvus는 쓰지 않습니다. `law full · daily · fill-raw`가 끝나면 색인보다 먼저 자동으로 실행되므로(`--no-index`여도), 해석 규칙을 바꿨을 때만 직접 돌립니다.

```bash
uv run python -m scripts.sync reference
```

| 저장 | 내용 |
|---|---|
| `from_id` · `to_id` | 조문 키 `{law_id}:{조문번호}` (예: `001774:15`, `002115:31의2`). `from_type` · `to_type`은 `article` |
| `to_id`가 비어 있음 | 어느 법령인지 정하지 못했거나(다른 법 개정법률의 부칙, DB에 없는 법령명) 그 조문이 현행 법령에 없음. `raw_text`에 인용 표현이 남음 |
| `raw_text` | 인용 표현 그대로 (`법 제29조제1항`, `「민법」 제750조`) |

해석 규칙 (`domain/references.py`의 `resolve_citations`):

- 법령이 정의한 줄임말을 먼저 씁니다: `「가사소송법」(이하 "법"이라 한다)` → 이 법령의 "법 제N조"는 가사소송법.
- 줄임말이 없으면 "법 제N조"는 같은 이름의 법률(시행령 · 시행규칙에서), "영 제N조"는 시행령입니다. 법률이 아닌 법령에서 상위법을 모르면 자기 자신으로 잇지 않고 비워 둡니다.
- 「」 없이 쓴 법령명(`민법 제750조`, `건축법시행령 제5조`), "같은 법" · "동법"(바로 앞에 이름으로 인용한 법령), "제3조 및 제5조"처럼 이어지는 인용을 처리합니다.
- 이름 없이 쓴 인용이 해석한 법령에 없는 조문이면, 앞에서 이름으로 인용한 법령 → 이 법령 중 그 조문이 있는 쪽으로 봅니다.
- 실행 기록의 건수: 조문, 인용(본문의 인용 표현), 연결(저장한 조문 → 조문), 법령 모름, 조문 없음.

## sync index — Milvus 색인 반영 (색인마다)

API를 호출하지 않고 PostgreSQL과 각 색인의 차이만 맞춥니다. `law full · daily`가 끝나면 자동으로 실행되고, `--no-index`로 적재했거나 반영이 실패했을 때 직접 씁니다. 색인마다 반영 상태를 따로 저장하므로(`index_state`), 한 색인을 다시 만들어도 다른 색인에는 영향이 없습니다.

```bash
uv run python -m scripts.sync index                    # 모든 색인, 차이만
uv run python -m scripts.sync index search             # law_chunks (bge-m3)만
uv run python -m scripts.sync index search_kure        # law_chunks_kure3 (KURE-v3 + bge-m3 sparse)만
uv run python -m scripts.sync index search --rebuild   # 그 색인만 전체 재색인 (청킹 · 임베딩 모델 변경 시)
```

색인은 두 개이고(`search`, `search_kure`), 검색 서비스는 `.env`의 `SEARCH_INDEX`(기본 `search` = bge-m3)로 하나를 읽습니다. 일배치는 둘 다 반영하므로, 설정만 바꾸고 서버를 다시 띄우면 다른 모델로 바꿀 수 있습니다.

- 색인마다 모델을 차례로 올렸다가 내립니다. `search_kure`는 KURE-v3와 bge-m3를 함께 올려 약 7.5GB가 필요합니다.
- 새로 바뀐 청크는 두 색인에 따로 임베딩합니다 (CPU 에서 KURE-v3 는 bge-m3 보다 느림).
- `search_kure`는 색인 상태가 하나도 없으면 반영하지 않고 실패합니다. 상태 없이 반영하면 모든 버전을 다시 임베딩하기 때문입니다. 처음에는 `copy-kure`로 만들고, 일부러 처음부터 만들 때만 `index search_kure --rebuild`를 씁니다.

예전 명령 `law reindex`(= `index`), `law reindex --all`(= `index --rebuild`, 모든 색인)도 그대로 됩니다.

재색인은 PostgreSQL의 원본(`raw_document`)을 다시 파싱합니다. 원본이 없는 버전이 하나라도 있으면 `--rebuild`는 시작하지 않고 멈춥니다. 먼저 `law import-raw` · `fill-raw`로 채웁니다.

새 색인 추가: `core/indexes/<색인>.py`(컬렉션 · 필드 · 모델), `batch/<색인>_index/`(청킹 · Indexer · `job.py`의 `build_indexer` · `run`)를 만들고 `scripts/sync.py`의 `INDEXES`에 등록합니다.

## sync copy-kure — KURE 색인 처음 만들기

`law_chunks`를 `law_chunks_kure3`로 복사하면서 dense 벡터만 KURE-v3(`nlpai-lab/KURE-v3`, 앞 1,024차원)로 다시 만듭니다. 다시 청킹하지 않고, 청크 · 필드 · sparse(bge-m3)는 그대로라 평가 차이가 dense 모델에서만 나옵니다. `law_chunks`는 읽기만 합니다.

```bash
uv run python -m scripts.sync copy-kure --limit 2000   # 시험: 2,000개만
uv run python -m scripts.sync copy-kure                # 전체 (RTX 5070 에서 약 70분). 멈추면 다시 실행하면 이어서
uv run python -m scripts.sync copy-kure --recreate     # 지우고 처음부터
```

- 이미 넣은 청크는 다시 임베딩하지 않고(유효기간이 다르면 유효기간만 맞춤), 끝까지 돌면 원본에 없는 청크를 지웁니다.
- 끝까지 돌면(`--limit` 없음) 두 컬렉션이 같아지므로 `search_kure`의 색인 상태를 `search`의 상태로 맞춥니다. 그 뒤로는 일배치(`index`)가 두 색인을 따로 반영합니다. 일배치와 동시에 돌리지 않습니다.
- 질의의 sparse 벡터는 bge-m3로 만들어야 합니다 (KURE-v3는 dense만 냄). 약속은 `core/indexes/search_kure.py`에 있습니다.
- 모델 파일(약 2.2GB)은 처음 실행할 때 Hugging Face 캐시로 받습니다.
- 평가: `scripts.eval run`은 기본으로 `SEARCH_INDEX`의 색인을 씁니다. KURE 색인은 `--index search_kure` (질의 sparse 는 두 색인이 같은 bge-m3 질의 임베딩 캐시를 씀). `--depth 40` 을 주면 재정렬 후보 40개 안의 recall@40 도 잽니다 (`eval/README.md`).

## sync prec — 판례 동기화 (구현 예정)

`full`, `daily` 명령 자리만 있습니다. 지금은 실행하면 안내 문구를 출력하고 종료합니다. 판례 원본만 받아 두려면 아래 `ingest.py`를 씁니다.

---

## ingest.py — 원본 수집

API 응답 원본을 저장만 합니다(파싱 · 색인 없음). 법령 · 판례는 PostgreSQL `raw_document`에, 평가셋용 법령해석례(`expc`)는 `data/raw/expc/`에 JSON 파일로 저장합니다. 이미 받은 문서는 건너뜁니다. 법령은 `sync law`를 쓰고, 이 파일은 판례처럼 아직 파서가 없는 데이터를 미리 받아 둘 때 씁니다.

```bash
uv run python -m scripts.ingest --target prec --query 손해배상 --max-pages 1
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--target` | `eflaw` | `prec`(판례), `eflaw`(법령) 등 |
| `--query` | 없음 (전체) | 검색어 |
| `--max-pages` | 없음 | 최대 페이지 수 |
| `--overwrite` | 끔 | 이미 받은 문서도 다시 받기 |

국세청 출처 판례는 API가 본문을 HTML로만 제공해서 실패로 집계됩니다(정상).

---

## init_milvus.py — Milvus collection 생성

`law_chunks` · `law_chunks_kure3` collection과 인덱스를 만듭니다. `sync.py`도 실행할 때 없으면 자동으로 만들기 때문에, 보통은 스키마를 바꿨을 때만 `--drop`과 함께 씁니다.

```bash
uv run python -m scripts.init_milvus
uv run python -m scripts.init_milvus --drop   # 두 collection 모두 삭제 후 재생성 → 이후 sync index search --rebuild, copy-kure (원본이 모두 있어야 함)
```

---

## eval.py — 검색 평가

평가셋으로 검색해 Recall@k · Hit@k · MRR · nDCG · 지연시간을 계산합니다. **실행 방법, 옵션, 지표 읽는 법은 [eval/README.md](../eval/README.md)에 있습니다.**

```bash
uv run python -m scripts.eval run eval/datasets/expc.jsonl --sample 300   # 평가 실행 → eval/reports/<시각>/report.md
uv run python -m scripts.eval build-expc                                  # 평가셋 A: 법령해석례
uv run python -m scripts.eval build-synth --n 300                         # 평가셋 B: 조문→질문 (유료, ANTHROPIC_API_KEY)
```
