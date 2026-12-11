# 3-4차 검색 평가: 정답 판정 보충 (정답 v2) (2026-12-11)

> **정답 v3 (2026-12-11):** 이후 Sonnet 재정렬 후보를 30 · 40개로 늘리며 정답을 한 번 더 보충했습니다 (`eval_round3-5 (sonnet rerank depth).md`). 이 문서의 수치는 v2 기준입니다.

1~3차 평가셋의 정답은 **1차 검색 상위 10개를 모아(pool) 판정**해서 만들었습니다. 그런데 재정렬처럼 순서를 크게 바꾸는 방식은 pool에 없던 조문을 상위 10개에 올립니다. 이런 조문은 판정된 적이 없어서 실제로 관련 있어도 오답으로 셌습니다. 1차 평가 문서에서 "상위 10개 중 판정 안 된 비율이 대략 10%를 넘으면 그 조문만 pool에 추가해 판정한다"고 정해 두었는데, LLM 재정렬에서는 이 비율이 20%를 넘었습니다.

이번에는 지금까지의 모든 보고서에서 판정 안 된 조문을 모아, **처음 정답을 만들 때와 같은 판정기 · 같은 규칙**으로 판정했습니다. 기존 판정은 그대로 두고 새 조문만 더해 정답 v2를 만들었고, 모든 보고서를 v2로 다시 채점했습니다.

## 요약

- **판정 안 된 조문 2,285개를 판정했습니다** (A 1,270 · C 703 · B 312, 상황 299개). 이 중 관련 이상은 **118개(5.2%)** 입니다 (핵심 21 · 관련 97). 기존 pool의 관련 비율보다 훨씬 낮아서, 재정렬이 올린 미판정 조문은 대부분 실제로도 무관했습니다.
- **v2에서는 모든 보고서의 상위 10개가 전부 판정된 조문입니다** (판정 안 된 비율 0%). v1에서는 재정렬 없음 11~12%, GPT · Sonnet 재정렬 20~22%였습니다.
- **비교 결론은 바뀌지 않습니다.** 순위는 Sonnet > GPT > 점수 섞기 > cross-encoder · Haiku ≈ 재정렬 없음 그대로입니다. Sonnet − GPT는 dev +0.030 [+0.011, +0.050], test +0.055 [+0.021, +0.089]로 v1(+0.031, +0.061)과 거의 같습니다.
- **LLM 재정렬의 이득은 v1에서 조금 낮게 잡혀 있었습니다.** GPT 재정렬 − 재정렬 없음은 dev +0.134 → +0.145, test +0.085 → +0.107입니다. 새로 찾은 정답을 재정렬 쪽이 상위에 더 많이 올렸기 때문입니다.
- **한 가지 결론이 바뀝니다: test에서도 LLM 재정렬이 점수 섞기(3-2차)보다 낫습니다.** v1에서는 GPT − 섞기 test가 +0.033 [−0.005, +0.071]로 구간이 0을 포함했는데, v2에서는 +0.054 [+0.015, +0.092]입니다.
- **절대값은 대부분 0.01~0.02 내려갑니다.** 새 정답이 생기면 이상적인 순위(IDCG)가 높아지므로, 그 조문을 찾지 못한 방식은 점수가 내려갑니다. 회차끼리 비교할 때는 같은 정답 버전의 점수끼리 봅니다.
- **판정 기준은 흔들리지 않았습니다.** 이미 판정된 조문(기준점) 2,126개를 섞어 Codex가 다시 판정했더니 기존 등급과 94.5~96.8% 같았습니다 (kappa 0.91~0.94). 관련 판정 비율은 2~4%p 낮아서, 오히려 조금 엄격한 쪽입니다.
- **API는 쓰지 않았습니다.** Codex는 ChatGPT 계정, Claude는 Claude 구독(claude.ai) 로그인으로 불렀고, 두 판정 모두 API 키를 환경에서 뺀 상태로 실행했습니다. 점수 섞기 보고서는 저장된 응답 · 점수만 써서 새 LLM 호출이 0회입니다.
- **앞으로는 v2(`*.v2.judged.{dev,test}.jsonl`)로 비교합니다.** dev · test 분할은 v1과 같습니다 (상황 · 문항이 완전히 같음).

## 1. 무엇을 판정했나

### 판정 안 된 비율 (v1, 상위 10개, 가중 평균)

| 방식 | dev | test |
|---|---|---|
| 1차 (12-07) | 2.4% | 2.2% |
| 2차 바꿔 쓰기 · 재정렬 없음 (12-08) | 11.2% | 12.3% |
| 점수 섞기 (3-2차) | 11.6% | 11.9% |
| cross-encoder (3-2차) | 15.1% | 16.0% |
| Haiku 재정렬 (3-3차) | 16.9% | — |
| GPT 재정렬 (3-1차) | 19.9% | 21.6% |
| Sonnet 재정렬 (3-3차) | 20.3% | 21.3% |

pool은 1차 검색(바꿔 쓰기 없음)의 hybrid · dense · sparse 상위 10개로 모았기 때문에, 2차 이후 방식은 모두 10%를 넘었습니다.

### 후보 모으기 (`pool-add`)

| 항목 | 값 |
|---|---|
| 보고서 | `eval/reports`의 1~3-3차 보고서 21개 + 이번에 다시 만든 점수 섞기 보고서 2개. 3-3차 생성 편향 점검용 Claude 셋 보고서(`161340` · `161846`)는 평가셋이 달라 뺐습니다 |
| 모은 조문 | 각 보고서 문항의 상위 10개 중 기존 pool에 없는 조문. 상황 단위로 합칩니다 |
| 조문 본문 | 평가 기준 날짜(2026-12-07)의 현행 조문. 없으면 보고서의 검색 기준 날짜(12-08 · 12-09)로 찾습니다. 본문을 못 찾은 조문은 0개였습니다 |
| 기준점(anchor) | 상황마다 이미 판정된 관련 이상 조문 최대 4개 + 무관 조문 최대 4개를 섞었습니다. 판정자에게 비교 기준을 주고, 다시 판정한 등급으로 판정 기준이 흔들렸는지 봅니다. **기준점의 기존 등급은 바꾸지 않습니다** |
| 후보 순서 | 기존 pool과 같은 해시 순서로 섞었습니다. 판정자는 새 조문인지 기준점인지 알 수 없습니다 |

| 평가셋 | 상황 | 새 조문 | 기준점 | 판정 후보 계 |
|---|---|---|---|---|
| A 해석례 | 179 / 180 | 1,270 | 1,294 | 2,564 |
| C 일반인 상황 | 90 / 90 | 703 | 642 | 1,345 |
| B 조문→질문 | 30 / 30 | 312 | 190 | 502 |
| 계 | 299 | **2,285** | 2,126 | 4,411 |

점수 섞기(3-2차)는 보고서가 없어서 다시 만들었습니다. 3-2차의 계산을 `run --rerank-local --rerank-mix 0.6` 옵션으로 코드에 넣고, 저장된 바꿔 쓰기 응답과 리랭커 점수로 다시 돌렸습니다 (새 LLM 호출 0회, 새로 계산한 리랭커 쌍 0개). 가중 nDCG@10이 dev 0.657, test 0.675로 3-2차 문서와 같습니다.

### 판정

처음 정답을 만든 방식을 평가셋마다 그대로 따랐습니다.

| 평가셋 | 정답을 정하는 판정 | 함께 돌린 판정 |
|---|---|---|
| A | Claude + Codex를 `judge-merge` 규칙으로 합침 (1 차이는 seed면 높은 쪽, 아니면 Codex. 0 ↔ 2는 사람이 정함) | — |
| C · B | Codex 단독 | Claude (비교용. 정답에는 안 씀) |

| 판정기 | 모델 | 계정 |
|---|---|---|
| Codex | `gpt-6.1-sol`, 추론 high (v1 판정과 같은 모델) | ChatGPT 계정 (`codex login status`: ChatGPT). 실행 환경에서 `OPENAI_API_KEY` 등을 뺌 |
| Claude | Claude Opus 5.5 (`claude-code:opus`, 3-3차 C · B 판정과 같은 방식) | Claude 구독 (claude.ai). 실행 환경에서 `ANTHROPIC_API_KEY` 등을 뺌 |

- 두 판정기 모두 299개 상황을 오류 없이 판정했습니다.
- A에서 새 조문이 Claude · Codex에 0 ↔ 2로 갈린 경우는 없었습니다. 그래서 사람이 정한 조문은 v1의 15개 그대로입니다 (`expc_rewrite.v2.judge_overrides.json`).
- v2 정답에서 기존 후보의 등급은 v1과 하나도 다르지 않은 것을 확인했습니다.

## 2. 판정 결과

### 새 조문의 최종 등급

| 평가셋 | 새 조문 | 핵심(2) | 관련(1) | 무관(0) | 관련 이상 비율 |
|---|---|---|---|---|---|
| A | 1,270 | 14 | 62 | 1,194 | 6.0% |
| C | 703 | 5 | 24 | 674 | 4.1% |
| B | 312 | 2 | 11 | 299 | 4.2% |
| 계 | 2,285 | 21 | 97 | 2,167 | 5.2% |

- 문항당 정답 조문 수: A 3.99 → 4.41, C 3.62 → 3.94, B 2.60 → 3.03.
- 새 정답 118개 중 114개는 두 가지 이상의 방식이 상위 10개에 올렸습니다. 방식별로 GPT 108, Sonnet 108, cross-encoder 70, 2차(재정렬 없음) 60, 점수 섞기 59, Haiku 47, 1차 3개입니다. 한 방식만 찾은 정답은 4개입니다. 특정 재정렬기 하나에 맞춰진 정답이 아닙니다.
- 예: C `scn-business-01`(상가 카페 7년째 영업)에서 「상가건물 임대차보호법」 제10조의4(권리금 회수기회 보호)가 기존 pool에 없었습니다.

### 기준점: 판정 기준이 흔들렸나

이미 판정된 조문을 다시 판정해 같은 판정기의 기존 등급과 비교했습니다.

| 판정기 · 평가셋 | 기준점 | 같은 등급 | kappa | 관련 이상 비율 (기존 → 다시) |
|---|---|---|---|---|
| Codex · A | 1,294 | 95.3% | 0.919 | 44.2% → 41.9% |
| Codex · C | 642 | 94.5% | 0.905 | 43.9% → 39.9% |
| Codex · B | 190 | 96.8% | 0.939 | 36.8% → 33.7% |
| Claude · C | 642 | 94.9% | 0.909 | 41.4% → 39.9% |
| Claude · B | 190 | 96.8% | 0.939 | 35.8% → 35.3% |
| Claude · A | 1,294 | 83.9% | 0.697 | 31.8% → 40.7% |

- 정답을 정하는 Codex는 기존 판정과 거의 같고, 관련 판정이 2~4%p 적습니다. 새 조문을 후하게 판정해 재정렬 점수를 부풀렸을 가능성은 낮습니다.
- Claude · A만 차이가 큽니다. A의 v1 Claude 판정은 대화 중에 주로 조문 제목을 보고 매긴 것이고, 이번에는 조문 본문(최대 2,000자)을 읽고 판정해서 기준이 다릅니다. A는 1 차이를 Codex 쪽으로 정하고, 새 조문에서 0 ↔ 2 충돌이 없었으므로 정답에는 영향이 없습니다.

### 새 조문에서 Claude와 Codex의 일치도

| 평가셋 | 새 조문 | 같은 등급 | kappa | 관련/무관 kappa | 관련 이상 비율 (Claude / Codex) | 0 ↔ 2 |
|---|---|---|---|---|---|---|
| A | 1,270 | 96.8% | 0.695 | 0.737 | 5.1% / 6.0% | 0 |
| C | 703 | 96.7% | 0.652 | 0.650 | 5.7% / 4.1% | 1 |
| B | 312 | 97.4% | 0.703 | 0.701 | 4.8% / 4.2% | 0 |

관련 조문이 드물어서 kappa는 0.65~0.70이지만, 0 ↔ 2로 크게 갈린 것은 C의 1개뿐입니다 (C는 Codex 단독 정답이라 그대로 둠).

## 3. v2로 다시 채점한 결과

저장된 보고서(`items.jsonl`)의 상위 10개를 새 정답으로 다시 채점했습니다 (`rescore`). 검색과 LLM 호출은 다시 하지 않았습니다. v1 정답으로 다시 채점하면 원래 보고서와 모든 문항의 지표가 같은 것을 먼저 확인했습니다. recall@20은 상위 10개만 저장돼 있어 계산하지 않습니다.

구간은 상황 단위 대응 부트스트랩 5,000회, 95% 구간입니다 (이전 문서와 같은 계산).

### dev (400문항), 가중 nDCG@10 (A 0.6 · C 0.3 · B 0.1)

| 방식 | 보고서 | v1 | v2 | v2 A | v2 C | v2 B |
|---|---|---|---|---|---|---|
| 1차 (12-07) | `20261207-151031` | 0.527 | 0.514 | 0.566 | 0.355 | 0.680 |
| 2차 바꿔 쓰기 (12-07) | `20261207-164652` | 0.617 | 0.606 | 0.594 | 0.573 | 0.773 |
| 재정렬 없음 (12-08) | `20261209-151608` | 0.615 | 0.603 | 0.591 | 0.572 | 0.774 |
| cross-encoder | `20261208-204914` | 0.634 | 0.626 | 0.641 | 0.540 | 0.795 |
| 점수 섞기 6:4 | `20261211-131647` | 0.657 | 0.645 | 0.645 | 0.589 | 0.818 |
| Haiku 재정렬 | `20261209-151535` | 0.622 | 0.617 | 0.588 | 0.639 | 0.726 |
| GPT 재정렬 | `20261208-134230` | 0.749 | 0.748 | 0.730 | 0.748 | 0.860 |
| **Sonnet 재정렬** | `20261209-165633` | **0.780** | **0.778** | 0.755 | 0.790 | 0.882 |

### test (200문항)

| 방식 | 보고서 | v1 | v2 | v2 A | v2 C | v2 B |
|---|---|---|---|---|---|---|
| 1차 (12-07) | `20261207-165733` | 0.532 | 0.509 | 0.535 | 0.436 | 0.574 |
| 2차 바꿔 쓰기 (12-07) | `20261207-170445` | 0.626 | 0.608 | 0.591 | 0.649 | 0.589 |
| 재정렬 없음 (12-08) | `20261209-170937` | 0.623 | 0.606 | 0.585 | 0.640 | 0.630 |
| cross-encoder | `20261209-000828` | 0.651 | 0.642 | 0.646 | 0.604 | 0.739 |
| 점수 섞기 6:4 | `20261211-131704` | 0.675 | 0.659 | 0.645 | 0.670 | 0.707 |
| GPT 재정렬 | `20261208-134624` | 0.708 | 0.713 | 0.664 | 0.789 | 0.775 |
| **Sonnet 재정렬** | `20261209-170921` | **0.769** | **0.768** | 0.737 | 0.796 | 0.866 |

### 차이 (가중 nDCG@10, 95% 구간)

| 비교 | dev v1 | dev v2 | test v1 | test v2 |
|---|---|---|---|---|
| GPT − 재정렬 없음 | +0.134 [+0.100, +0.169] | +0.145 [+0.112, +0.179] | +0.085 [+0.042, +0.130] | +0.107 [+0.063, +0.153] |
| Sonnet − 재정렬 없음 | +0.165 [+0.127, +0.203] | +0.175 [+0.139, +0.212] | +0.146 [+0.094, +0.201] | +0.162 [+0.109, +0.217] |
| Sonnet − GPT | +0.031 [+0.010, +0.051] | +0.030 [+0.011, +0.050] | +0.061 [+0.026, +0.096] | +0.055 [+0.021, +0.089] |
| 점수 섞기 − 재정렬 없음 | +0.042 [+0.017, +0.068] | +0.042 [+0.018, +0.067] | +0.052 [+0.020, +0.087] | +0.053 [+0.022, +0.088] |
| cross-encoder − 재정렬 없음 | +0.020 [−0.018, +0.057] | +0.023 [−0.014, +0.059] | +0.028 [−0.018, +0.076] | +0.037 [−0.009, +0.084] |
| Haiku − 재정렬 없음 | +0.007 [−0.033, +0.047] | +0.014 [−0.026, +0.053] | — | — |
| GPT − 점수 섞기 | +0.092 [+0.061, +0.126] | +0.103 [+0.072, +0.135] | +0.033 [−0.005, +0.071] | **+0.054 [+0.015, +0.092]** |

### 다른 지표 (가중, v1 → v2)

| 방식 | dev hit@1 | dev MRR@10 | test hit@1 | test MRR@10 |
|---|---|---|---|---|
| 재정렬 없음 | 0.672 → 0.672 | 0.769 → 0.770 | 0.695 → 0.700 | 0.786 → 0.791 |
| 점수 섞기 | 0.717 → 0.723 | 0.803 → 0.808 | 0.765 → 0.770 | 0.833 → 0.838 |
| Haiku | 0.555 → 0.568 | 0.721 → 0.732 | — | — |
| GPT | 0.822 → 0.840 | 0.876 → 0.891 | 0.755 → 0.795 | 0.828 → 0.856 |
| Sonnet | 0.888 → 0.905 | 0.917 → 0.930 | 0.875 → 0.885 | 0.897 → 0.912 |

### 해석

- **재정렬의 이득이 v1에서 낮게 잡혀 있었습니다.** 새 정답 대부분을 재정렬 방식이 상위로 올렸기 때문에, 1위 정답 비율(hit@1)은 GPT test에서 0.755 → 0.795로 가장 많이 올랐습니다.
- **그래도 순위와 결론은 그대로입니다.** 새 정답이 118개뿐이고(새 조문의 5%), 정답이 많아질수록 분모(IDCG)도 함께 커지므로 nDCG 변화는 0.01~0.02 안쪽입니다.
- **바뀐 결론은 하나입니다.** 3-2차 문서의 "test에서는 섞기와 LLM의 차이가 구간에 0을 포함한다"는 v1 정답의 미판정 조문 때문이었습니다. v2에서는 test에서도 GPT 재정렬이 점수 섞기보다 낫습니다 (+0.054 [+0.015, +0.092]). 차이는 A(+0.018)보다 C(+0.119)에서 큽니다.
- **절대값 비교 주의:** v1 점수와 v2 점수를 섞어 비교하지 않습니다. 이전 문서의 수치는 v1 기준입니다.

## 실행 방법

```bash
# 0. 점수 섞기 보고서 다시 만들기 (저장된 응답 · 점수만, 새 호출 없음)
nice -n 19 uv run python -m scripts.eval run \
  eval/datasets/expc_rewrite.judged.dev.jsonl eval/datasets/scenario.judged.dev.jsonl eval/datasets/synth.judged.dev.jsonl \
  --modes hybrid --rewrite --rerank-local --rerank-mix 0.6 --threads 3 --llm-offline --as-of 2026-12-08
# test 는 파일 이름의 dev 를 test 로

# 1. 보충 pool (A 의 기준점은 합친 최종 판정, C · B 는 Codex 판정으로 고름)
uv run python -m scripts.eval pool-add eval/datasets/expc_rewrite.pool.jsonl.gz --report eval/reports/<보고서> ... \
  --final eval/datasets/expc_rewrite.judgments.jsonl --output eval/datasets/expc_rewrite.add.pool.jsonl
uv run python -m scripts.eval pool-add eval/datasets/scenario.pool.jsonl.gz --report ... \
  --final eval/datasets/scenario.codex.judgments.jsonl --output eval/datasets/scenario.add.pool.jsonl
uv run python -m scripts.eval pool-add eval/datasets/synth.pool.jsonl.gz --report ... \
  --final eval/datasets/synth.codex.judgments.jsonl --output eval/datasets/synth.add.pool.jsonl

# 2. 판정 (평가셋마다, 구독 사용량 · API 키 안 씀)
uv run python -m scripts.eval judge eval/datasets/<셋>.add.pool.jsonl --dataset eval/datasets/<셋>.jsonl \
  --backend codex --model gpt-6.1-sol --tag codex --workers 3
uv run python -m scripts.eval judge eval/datasets/<셋>.add.pool.jsonl --dataset eval/datasets/<셋>.jsonl \
  --backend claude-code --tag claude --workers 3

# 3. 합치기 → <셋>.v2.pool.jsonl.gz, <셋>.v2.{codex,claude}.judgments.jsonl
uv run python -m scripts.eval pool-combine eval/datasets/<셋>.pool.jsonl.gz \
  --add eval/datasets/<셋>.add.pool.jsonl --tag codex --tag claude --output eval/datasets/<셋>.v2

# 4. 정답: A 는 두 판정을 합쳐서, C · B 는 Codex 판정 그대로
uv run python -m scripts.eval judge-merge eval/datasets/expc_rewrite.v2.pool.jsonl.gz \
  --a eval/datasets/expc_rewrite.v2.claude.judgments.jsonl --b eval/datasets/expc_rewrite.v2.codex.judgments.jsonl \
  --overrides eval/datasets/expc_rewrite.v2.judge_overrides.json --out eval/datasets/expc_rewrite.v2.merged_answers.json
uv run python -m scripts.eval judge eval/datasets/expc_rewrite.v2.pool.jsonl.gz \
  --answers eval/datasets/expc_rewrite.v2.merged_answers.json --dataset eval/datasets/expc_rewrite.jsonl
uv run python -m scripts.eval judge eval/datasets/scenario.v2.pool.jsonl.gz \
  --answers eval/datasets/scenario.v2.codex.judgments.jsonl --dataset eval/datasets/scenario.jsonl
uv run python -m scripts.eval judge eval/datasets/synth.v2.pool.jsonl.gz \
  --answers eval/datasets/synth.v2.codex.judgments.jsonl --dataset eval/datasets/synth.jsonl

# 5. 분할 (v1 과 같은 시드 · 개수 → 같은 상황이 같은 쪽에)
uv run python -m scripts.eval split eval/datasets/expc_rewrite.v2.judged.jsonl --test 60
uv run python -m scripts.eval split eval/datasets/scenario.v2.judged.jsonl --test 30
uv run python -m scripts.eval split eval/datasets/synth.v2.judged.jsonl --test 10

# 6. 다시 채점 → eval/reports/<보고서>-v2/
uv run python -m scripts.eval rescore eval/reports/<보고서> ... \
  --gold eval/datasets/expc_rewrite.v2.judged.jsonl --gold eval/datasets/scenario.v2.judged.jsonl \
  --gold eval/datasets/synth.v2.judged.jsonl --pool eval/datasets/expc_rewrite.v2.pool.jsonl.gz \
  --pool eval/datasets/scenario.v2.pool.jsonl.gz --pool eval/datasets/synth.v2.pool.jsonl.gz --suffix v2
```

새 검색 방식은 v2 평가셋으로 바로 돌립니다.

```bash
uv run python -m scripts.eval run eval/datasets/expc_rewrite.v2.judged.dev.jsonl \
  eval/datasets/scenario.v2.judged.dev.jsonl eval/datasets/synth.v2.judged.dev.jsonl --modes hybrid ...
```

새 방식이 pool 밖의 조문을 많이 올리면 다시 판정 안 된 조문이 생깁니다. `rescore --pool` 로 `unjudged@10`을 확인하고, 10%를 넘으면 같은 순서로 보충합니다.

## 파일

| 파일 | 내용 |
|---|---|
| `<셋>.add.pool.jsonl.gz` | 보충 pool (새 조문 + 기준점) |
| `<셋>.add.{codex,claude}.judgments.jsonl` | 보충 pool 판정 (기준점 포함) |
| `<셋>.v2.pool.jsonl.gz` | 기존 pool + 새 조문 |
| `<셋>.v2.{codex,claude}.judgments.jsonl` | 기존 판정 + 새 조문 판정 (줄마다 원래 판정기 표시) |
| `expc_rewrite.v2.merged_answers.json`, `expc_rewrite.v2.judge_overrides.json` | A 의 두 판정을 합친 결과, 사람이 정한 0 ↔ 2 (v1 과 같은 15개) |
| `<셋>.v2.judgments.jsonl`, `<셋>.v2.judge.md` | 정답에 쓴 최종 등급, 검토 문서 |
| `<셋>.v2.judged.jsonl`, `.dev.jsonl`, `.test.jsonl` | **v2 평가셋** |

## 추가한 코드

| 파일 | 내용 |
|---|---|
| `eval/golden/supplement.py` | 보고서에서 판정 안 된 조문 모으기, 보충 pool(기준점 포함), 기존 판정과 합치기, 기준점 일치도 |
| `scripts/eval.py` | `pool-add` · `pool-combine` · `rescore` 명령, `run --rerank-mix` |
| `eval/scoring/runner.py` | `rescore`(저장된 상위 10개를 새 정답으로 채점, `unjudged@10`), 보고서 폴더 이름 지정 |
| `eval/golden/judge.py` | `judge --answers` 에 `*.judgments.jsonl` 도 받음 (판정기 하나의 등급을 그대로 정답으로) |
| `eval/golden/codex.py` | 실행 환경에서 OpenAI · Codex API 키를 빼고, ChatGPT 로그인이 아니면 멈춤 |
| `src/lawlens/retrieval/rerank.py` | `CrossEncoderReranker(mix=...)`: 리랭커 점수와 1차 점수를 표준화해 섞기 (3-2차 "점수 섞기") |
| `tests/test_supplement.py` 등 | 보충 · 합치기 · 다시 채점 · 섞기 · Codex 로그인 확인 테스트 |
