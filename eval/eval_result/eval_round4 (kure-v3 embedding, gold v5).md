# 4차: 임베딩 모델 비교 (bge-m3 → KURE-v3), 정답 v5 · v6 (2026-12-16 ~ 17)

지금 검색에서 정답을 가장 많이 잃는 곳은 1차 검색입니다. Sonnet 재정렬 결과를 보면 정답 조문의 70%는 최종 상위 10개에 들지만, 3~4%만 후보 11~40위에 있고 18~26%는 후보 40개 안에 들지 못합니다(v4, dev · test). 재정렬은 할 만큼 하고 있으므로, dense 임베딩 모델을 바꿔 후보 안에 정답이 더 들어오는지 먼저 재정렬 없이 쟀고, 마지막에 Sonnet 재정렬까지 포함해 비교했습니다(8절). Sonnet이 올린 조문까지 판정한 **정답 v6**이 최종 기준입니다(9절).

## 요약

- **Sonnet 재정렬 40개까지 거친 최종 점수도 오릅니다.** 가중 nDCG@10이 dev 0.775 → 0.822, test 0.770 → 0.799입니다(정답 v6). 1위 정확도(hit@1)는 0.94~0.96으로 거의 그대로이고, 상위 10개 안의 정답(recall@10)이 5~6%p 늘었습니다.
- **정답 v6:** Sonnet이 상위 10개로 올린 판정 안 된 조문 656개를 같은 Codex로 판정해 정답 36개(5.5%)를 더했습니다. KURE 점수는 거의 그대로이고 bge-m3 점수가 조금 내려가, 차이는 v5보다 조금 커졌습니다.
- **KURE-v3가 bge-m3보다 모든 지표에서 좋습니다.** 재정렬 없는 hybrid, 가중 nDCG@10이 dev 0.558 → 0.622, test 0.571 → 0.608입니다(v5). 재정렬 후보 40개 안의 정답(recall@40)은 dev 0.718 → 0.781, test 0.725 → 0.782입니다.
- **편향 없는 기준에서도 같습니다.** 법제처가 인용한 조문(seed) recall@10이 dev 0.571 → 0.659, test 0.595 → 0.631입니다.
- **dense 비중은 0.6을 그대로 둡니다.** 비중을 높이면 상위 10개는 조금 좋아지지만(dev nDCG 0.622 → 0.635), recall@40은 0.6이 가장 높습니다. 서비스는 상위 40개를 재정렬하므로 recall@40을 따릅니다.
- **KURE가 새로 가져온 조문은 대부분 무관했습니다.** 판정 안 된 조문 960개를 판정했더니 정답은 23개(2.4%)였습니다. 이를 더한 **정답 v5**로 다시 채점해도 점수와 결론은 그대로입니다.
- **검색 시간은 질의당 약 0.9초 늘어납니다**(재정렬 없을 때 중앙값 2.3초 → 3.2초, CPU). 키워드 벡터 때문에 bge-m3도 함께 돌려야 합니다.
- **API는 쓰지 않았습니다.** 바꿔 쓰기는 저장된 응답만 썼고, 판정은 Codex(ChatGPT 로그인), 재정렬은 Claude Code(구독)로 했습니다.

## 1. 실험 조건

| 항목 | bge-m3 (기준) | KURE-v3 |
|---|---|---|
| 색인 | `law_chunks` | `law_chunks_kure3` (`scripts.sync copy-kure`) |
| 청크 · 필드 · sparse | 같음 (복사) | 같음 |
| dense | bge-m3, 1,024차원, 최대 1,024토큰 | `nlpai-lab/KURE-v3` 앞 1,024차원(Matryoshka), 최대 2,048토큰, `query:` / `passage:` |
| 질의 sparse | bge-m3 | bge-m3 (같은 질의 임베딩 캐시) |
| 문서 임베딩 | | 282,490개, RTX 5070 에서 68분 |

- 평가: `*.v4.judged.{dev,test}.jsonl`(나중에 v5로 다시 채점), 바꿔 쓰기 1개(gpt-5.4-mini 저장본), 재정렬 없음, `--depth 40`, dense 비중 0.6, RRF k 30.
- 법령 데이터: 일배치 2026-12-14 반영분. 두 컬렉션의 청크(chunk_id)가 모두 같은 것을 확인했습니다.
- `--depth 40`은 검색 후보 수를 늘리므로 상위 10개도 조금 달라집니다. 그래서 기준선도 같은 조건으로 다시 쟀습니다(예전 기준선 dev 0.553 → 이번 0.562, v4).

## 2. 결과 (v4 정답, 처음 잰 값)

hybrid, 그룹 가중(A 0.6 · C 0.3 · B 0.1):

| 지표 | dev bge-m3 | dev KURE | test bge-m3 | test KURE |
|---|---|---|---|---|
| nDCG@10 | 0.562 | **0.623** | 0.572 | **0.608** |
| recall@10 | 0.513 | 0.570 | 0.550 | 0.582 |
| recall@20 | 0.612 | 0.688 | 0.643 | 0.689 |
| **recall@40** | 0.718 | **0.781** | 0.725 | **0.782** |
| hit@1 | 0.667 | 0.730 | 0.680 | 0.715 |
| 문항별 nDCG 승 / 패 | | 223 / 118 | | 101 / 68 |
| seed recall@10 (A) | 0.571 | 0.659 | 0.595 | 0.631 |
| 판정 안 된 조문@10 | 0.6% | 8.4% | 1.6% | 11.7% |

- dense만 비교하면 차이가 더 큽니다: nDCG@10 dev 0.496 → 0.626, test 0.514 → 0.610.
- 정답이 bge-m3 검색 후보로 만들어져, KURE 상위 10개 중 8~12%는 판정받지 않은 조문이었습니다(채점에서는 오답). 그래서 3절에서 판정했습니다.

## 3. 판정 보충 (정답 v5)

KURE 결과(dense 비중 0.5~0.9 포함, hybrid만)의 상위 10개 중 pool에 없던 조문을 모아, v4와 같은 Codex(`gpt-6.1-sol`)로 판정했습니다. 이미 판정된 기준점(관련 이상 최대 4 · 무관 최대 4)을 섞었습니다.

| | A | C | B | 합계 |
|---|---|---|---|---|
| 상황 | 142 | 80 | 26 | 248 |
| 새로 판정한 조문 | 508 | 346 | 106 | 960 |
| 새 정답 (관련 / 핵심) | 17 / 1 | 2 / 1 | 1 / 0 | **23** |
| 기준점 일치율 | 93.5% | 91.5% | 95.6% | |

- A는 v4 최종 등급(`v4.merged_answers.json`)에 새 조문의 Codex 등급만 더했습니다(`v5.merged_answers.json`). C · B는 Codex 판정 그대로입니다(v4와 같은 방식).
- 기존 정답의 등급, 질의, dev/test 분할은 바뀌지 않았습니다.
- 판정에 걸린 시간은 약 19분, 오류는 없었습니다.

## 4. 점수 (v5로 다시 채점)

hybrid, 그룹 가중 nDCG@10. 저장된 상위 10개만 다시 채점했으므로 recall@40은 없습니다(새 정답이 23개라 거의 그대로일 것입니다).

| 설정 | dev v4 | **dev v5** | dev hit@1 | test v4 | **test v5** |
|---|---|---|---|---|---|
| bge-m3 0.6 | 0.562 | **0.558** | 0.667 | 0.572 | **0.571** |
| KURE 0.5 | 0.608 | 0.606 | 0.703 | | |
| **KURE 0.6** | 0.623 | **0.622** | 0.730 | 0.608 | **0.608** |
| KURE 0.7 | 0.628 | 0.626 | 0.740 | | |
| KURE 0.8 | 0.635 | 0.633 | 0.757 | | |
| KURE 0.9 | 0.636 | 0.635 | 0.767 | | |

- v5에서 상위 10개 중 판정 안 된 조문은 모든 설정에서 0%입니다.
- 판정 전에는 "KURE 점수가 낮게 나왔을 것"으로 예상했지만, 새 조문 대부분이 무관해서 처음 잰 점수가 맞았습니다.

## 5. dense 비중 (dev, v4 정답, depth 40)

| 비중 | nDCG@10 | recall@10 | recall@40 | hit@1 | seed recall@10 |
|---|---|---|---|---|---|
| 0.5 | 0.608 | 0.565 | 0.776 | 0.703 | 0.641 |
| **0.6** | 0.623 | 0.570 | **0.781** | 0.730 | 0.659 |
| 0.7 | 0.628 | 0.570 | 0.777 | 0.740 | 0.660 |
| 0.8 | 0.635 | 0.568 | 0.771 | 0.757 | 0.662 |
| 0.9 | 0.636 | 0.564 | 0.768 | 0.767 | 0.660 |

- 비중을 높이면 상위 몇 개는 좋아지고, 키워드가 찾아 주던 정답이 후보 40개에서 빠집니다.
- 재정렬 없이 검색만 쓰는 경우에는 0.7~0.8이 조금 낫습니다(nDCG +0.005~0.012). test에는 비중을 바꿔 돌리지 않았습니다.

## 6. 속도

| | bge-m3 | KURE-v3 |
|---|---|---|
| 질의 임베딩 (이 PC CPU, 질의 1개) | | float32 약 450ms, bf16 약 550ms |
| 검색 시간 중앙값 (hybrid, 바꿔 쓰기 포함, 재정렬 없음) | 2.3초 | 3.2초 |

- 원문과 바꿔 쓴 질의 2개를 KURE로 인코딩하는 시간이 늘어납니다. sparse는 여전히 bge-m3로 만듭니다.
- CPU에서는 float32가 bf16보다 빨라 `KUREDenseEncoder`를 CPU에서 float32로 올리게 했습니다(벡터 코사인 0.999 이상).
- KURE 지연시간은 첫 실행에서 bge-m3 sparse를 캐시에서 가져온 시간을 더해 쟀습니다.

## 7. 한계

- 판정기는 v4와 같은 Codex 하나입니다. 이번에는 Claude 교차 검사를 하지 않았습니다(새 정답 23개).
- `law_chunks_kure3`는 일배치가 갱신하지 않습니다. 비교 전에는 `copy-kure`로 맞춥니다.
- 서비스에 쓰려면 두 모델(bge-m3 sparse, KURE dense)을 함께 올려야 합니다(CPU float32 기준 약 7GB).

## 8. Sonnet 재정렬 포함 최종 비교

KURE + Sonnet 재정렬 40개를 새로 돌리고(dev 400회 · test 200회 호출, 실패 0), 12/15 bge-m3 + Sonnet 40개 기준선(`eval/reports/20261215-134003`, `-135614`)을 v5로 다시 채점해 비교했습니다. 설정은 같습니다: hybrid, 기본 깊이, dense 비중 0.6, 바꿔 쓰기 저장본, `claude-code:sonnet`, 본문 600자.

| 지표 | dev bge-m3 | **dev KURE** | test bge-m3 | **test KURE** |
|---|---|---|---|---|
| **nDCG@10** | 0.780 | **0.822** | 0.774 | **0.802** |
| recall@10 | 0.672 | 0.729 | 0.689 | 0.741 |
| hit@1 | 0.950 | 0.955 | 0.935 | 0.935 |
| mrr@10 | 0.964 | 0.973 | 0.956 | 0.955 |
| seed recall@10 (A) | 0.682 | 0.744 | 0.711 | 0.731 |
| 문항별 nDCG 승 / 패 | | 200 / 108 | | 88 / 61 |
| 판정 안 된 조문@10 | 2.6% | 7.8% | 4.1% | 10.5% |
| 검색 시간 중앙값 | 5.3초 | 5.7초 | 5.2초 | 5.5초 |
| 순서 응답이 일부 빠진 문항 | 25 | 26 | 12 | 17 |

- 향상은 정답을 더 많이 찾는 데서 옵니다. 1위는 이미 대부분 맞히고 있어 hit@1은 그대로입니다.
- 향상폭(+0.03~0.04)은 Sonnet 실행마다의 차이(±0.005~0.01)보다 큽니다.
- 검색 시간은 재정렬이 대부분이라 +0.3~0.4초입니다.

**기준선을 오늘 다시 돌리지 않은 이유:** 법령 데이터와 색인 반영 시각이 12/15와 같은데도, bge-m3 1차 검색 상위 10개가 60문항 중 10문항에서 12/15와 달랐습니다(지금 두 번 돌리면 같음). Milvus 내부(세그먼트 병합 등)로 근사 검색 결과가 조금 바뀐 것으로 보이며, 원인은 확정하지 못했습니다. 그래서 저장된 bge-m3 Sonnet 응답은 절반쯤만 다시 쓸 수 있습니다(dev 232 · test 127개 불일치). 차이가 Sonnet 잡음보다 커서 12/15 결과로 비교했습니다.

위 표는 v5 정답 기준입니다. 판정 안 된 조문을 판정해 다시 채점한 결과는 9절에 있습니다.

## 9. 판정 보충 (정답 v6)

Sonnet 결과 상위 10개의 판정 안 된 조문(KURE 491개 + 기준선 쪽)을 3절과 같은 방식으로 판정했습니다: `pool-add`(v5 pool 기준, 기준 조문 포함) → Codex(`gpt-6.1-sol`) → `pool-combine` → 정답 → `split` → `rescore`.

| 세트 | 사례 | 새 판정 | 새 정답 (관련 / 핵심) | 기준 조문 일치율 |
|---|---|---|---|---|
| A expc_rewrite | 138 | 382 | 18 / 3 | 93.7% (κ 0.89) |
| C scenario | 73 | 181 | 10 / 0 | 92.7% (κ 0.88) |
| B synth | 26 | 93 | 5 / 0 | 96.1% (κ 0.93) |
| 합계 | 237 | 656 | **36 (5.5%)** | |

- Sonnet이 질문과 관련 있다고 보고 올린 조문이라, 재정렬 없는 결과를 판정했던 3절(2.4%)보다 정답 비율이 높습니다.
- v5 정답이 빠지거나 등급이 바뀐 것은 없습니다. dev/test 문항 구성도 v5와 같습니다.
- 중간에 Codex 사용량 한도(사례 87개 판정 후)와 원격 DB 연결 끊김이 있었지만, 판정은 사례마다 저장돼 이어서 마쳤습니다. 판정 오류는 없습니다.

**v6 점수** (그룹 가중, 판정 안 된 조문@10은 모두 0)

| 지표 | dev bge-m3 | **dev KURE** | test bge-m3 | **test KURE** |
|---|---|---|---|---|
| **nDCG@10 (Sonnet 40)** | 0.775 | **0.822** | 0.770 | **0.799** |
| recall@10 (Sonnet 40) | 0.664 | 0.726 | 0.681 | 0.734 |
| hit@1 (Sonnet 40) | 0.950 | 0.957 | 0.935 | 0.935 |
| mrr@10 (Sonnet 40) | 0.964 | 0.974 | 0.956 | 0.955 |
| seed recall@10 (Sonnet 40, A) | 0.682 | 0.744 | 0.711 | 0.731 |
| 문항별 nDCG 승 / 패 (Sonnet 40) | | 206 / 104 | | 91 / 61 |
| nDCG@10 (재정렬 없음) | 0.555 | 0.618 | 0.568 | 0.605 |

- v5 대비 KURE는 dev 0.822 → 0.822, test 0.802 → 0.799로 거의 그대로이고, bge-m3는 dev 0.780 → 0.775, test 0.774 → 0.770으로 내려갔습니다. 새 정답 중 KURE만 찾은 조문이 많다는 뜻입니다.
- **결론: KURE-v3로 바꿀 만합니다.** 최종 nDCG@10 +0.03~0.05, 검색 시간 +0.3~0.4초입니다.

## 서비스 적용 (2026-12-17)

검색 서비스는 **bge-m3(`search`)를 그대로 씁니다.** KURE 색인은 설정으로 고를 수 있게 하고, 일배치가 계속 반영합니다. KURE는 더 정확하지만 서버 메모리가 약 2.5GB → 7.5GB로 늘어서 이 PC(메모리 15GB)에서는 서버와 일배치를 함께 돌리기 빠듯합니다.

- 설정 `SEARCH_INDEX`(기본 `search`)로 서비스가 읽는 색인을 고릅니다. `search_kure`로 바꾸고 서버를 다시 띄우면 KURE-v3를 씁니다.
- 일배치(`scripts.sync index`)가 두 색인을 모두 반영합니다(`batch/search_kure_index/job.py`). 바뀐 청크는 색인마다 따로 임베딩합니다.
- 적용 시점에 두 컬렉션의 청크(282,490개)와 유효기간이 같았고 그 뒤 일배치가 돌지 않았으므로, 다시 임베딩하지 않고 `copy-kure`로 `search_kure` 색인 상태를 `search` 상태(6,491개 버전)로 옮겼습니다.
- `search_kure`로 띄운 검색 서버의 메모리는 약 7.5GB입니다(KURE-v3 float32 + bge-m3, CPU).
- 12/17에 `law_chunks` 통계 행 수가 290,971개로 보였지만, 지워진 행까지 센 값이었습니다. 실제 행 수(`count(*)`)는 두 컬렉션 모두 282,490개였습니다.

## 다음

- 이후 비교는 정답 v6(`*.v6.judged.{dev,test}.jsonl`)으로 합니다.
- 메모리 여유가 생기면(GPU 서버, 더 큰 메모리) `SEARCH_INDEX=search_kure`로 바꿉니다.

## 실행 방법

```bash
# 실험 색인 (이미 만듦)
uv run python -m scripts.sync copy-kure

# 비교 평가 (바꿔 쓰기 저장본, 재정렬 없음)
uv run python -m scripts.eval run eval/datasets/{expc_rewrite,scenario,synth}.v4.judged.dev.jsonl \
  --modes hybrid,dense --rewrite --rewrite-offline --index search      --depth 40
uv run python -m scripts.eval run eval/datasets/{expc_rewrite,scenario,synth}.v4.judged.dev.jsonl \
  --modes hybrid,dense --rewrite --rewrite-offline --index search_kure --depth 40 [--dense-weight 0.8]

# 판정 보충 (보고서는 hybrid 줄만 남긴 사본)
uv run python -m scripts.eval pool-add eval/datasets/<셋>.v4.pool.jsonl.gz --report <보고서> ... \
  --final eval/datasets/<셋>.v4.judgments.jsonl --output eval/datasets/<셋>.v4kure.pool.jsonl
uv run python -m scripts.eval judge eval/datasets/<셋>.v4kure.pool.jsonl --dataset eval/datasets/<셋>.jsonl \
  --backend codex --model gpt-6.1-sol --tag codex --workers 3
uv run python -m scripts.eval pool-combine eval/datasets/<셋>.v4.pool.jsonl.gz \
  --add eval/datasets/<셋>.v4kure.pool.jsonl --tag codex --output eval/datasets/<셋>.v5

# 정답: A 는 v4.merged_answers + 새 조문의 Codex 등급(v5.merged_answers.json), C · B 는 Codex 판정 그대로
uv run python -m scripts.eval judge eval/datasets/expc_rewrite.v5.pool.jsonl.gz \
  --answers eval/datasets/expc_rewrite.v5.merged_answers.json --dataset eval/datasets/expc_rewrite.jsonl
uv run python -m scripts.eval judge eval/datasets/<scenario|synth>.v5.pool.jsonl.gz \
  --answers eval/datasets/<셋>.v5.codex.judgments.jsonl --dataset eval/datasets/<셋>.jsonl
uv run python -m scripts.eval split eval/datasets/<셋>.v5.judged.jsonl --test 60|30|10
uv run python -m scripts.eval rescore <보고서> ... --gold eval/datasets/<셋>.v5.judged.jsonl ... \
  --pool eval/datasets/<셋>.v5.pool.jsonl.gz ... --suffix v5

# Sonnet 재정렬 포함 (KURE). 기준선은 12/15 보고서를 rescore --suffix v5
uv run python -m scripts.eval run eval/datasets/{expc_rewrite,scenario,synth}.v5.judged.dev.jsonl \
  --modes hybrid --rewrite --rewrite-offline --rerank --rerank-model claude-code:sonnet --rerank-top 40 \
  --index search_kure

# 정답 v6: Sonnet 결과의 판정 안 된 조문 보충 (기준선 12/15 보고서도 함께)
uv run python -m scripts.eval pool-add eval/datasets/<셋>.v5.pool.jsonl.gz --report <KURE Sonnet 보고서> ... \
  --report eval/reports/20261215-134003 --report eval/reports/20261215-135614 \
  --final eval/datasets/<셋>.v5.judgments.jsonl --output eval/datasets/<셋>.v5sonnet.pool.jsonl
uv run python -m scripts.eval judge eval/datasets/<셋>.v5sonnet.pool.jsonl --dataset eval/datasets/<셋>.jsonl \
  --backend codex --model gpt-6.1-sol --tag codex --workers 3
uv run python -m scripts.eval pool-combine eval/datasets/<셋>.v5.pool.jsonl.gz \
  --add eval/datasets/<셋>.v5sonnet.pool.jsonl --tag codex --output eval/datasets/<셋>.v6
# A 는 v5.merged_answers + 새 조문의 Codex 등급(v6.merged_answers.json), C · B 는 v6.codex.judgments 그대로.
# 이후 judge --answers · split · rescore --suffix v6 은 v5 와 같음
```

recall@40 · seed · 판정 안 된 비율 · 가중 평균을 낸 집계 스크립트는 일회성이라 저장소에 없습니다.

## 파일

| 파일 | 내용 |
|---|---|
| `<셋>.v5.judged.jsonl`, `.dev.jsonl`, `.test.jsonl` | **v5 평가셋** |
| `<셋>.v5.judgments.jsonl`, `.v5.judge.md`, `.v5.pool.jsonl.gz`, `.v5.codex.judgments.jsonl` | 최종 등급, 검토 문서, pool, Codex 판정 |
| `expc_rewrite.v5.merged_answers.json` | A 정답 (v4 + 새 조문) |
| `<셋>.v4kure.pool.jsonl.gz`, `.v4kure.codex.judgments.jsonl`, `.v4kure.codex.judge.md` | 보충 pool과 Codex 판정 (v5) |
| `<셋>.v6.judged.jsonl`, `.dev.jsonl`, `.test.jsonl` | **v6 평가셋 (지금 기준)** |
| `<셋>.v6.judgments.jsonl`, `.v6.judge.md`, `.v6.pool.jsonl.gz`, `.v6.codex.judgments.jsonl` | 최종 등급, 검토 문서, pool, Codex 판정 |
| `expc_rewrite.v6.merged_answers.json` | A 정답 (v5 + 새 조문) |
| `<셋>.v5sonnet.pool.jsonl.gz`, `.v5sonnet.codex.judgments.jsonl`, `.v5sonnet.codex.judge.md` | Sonnet 결과 보충 pool과 Codex 판정 (v6) |

## 추가한 코드

| 파일 | 내용 |
|---|---|
| `scripts/eval.py` | `run --index search_kure`, `--depth N` |
| `eval/scoring/runner.py` | depth 와 `recall@depth` 열 |
| `src/lawlens/core/encoder.py` | `DenseSparseEncoder`, `KUREDenseEncoder` CPU float32 |
