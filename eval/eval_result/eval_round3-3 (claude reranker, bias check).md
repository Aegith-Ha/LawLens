# 3-3차 검색 평가: Claude 재정렬(Haiku · Sonnet)과 평가셋 편향 점검 (2026-12-09)

> **정답 v2 (2026-12-11):** 이 문서의 수치는 정답 v1 기준입니다. 판정 안 된 조문을 보충한 v2로 다시 채점한 결과는 `eval_round3-4 (judging supplement).md`에 있습니다. 결론(Sonnet > GPT)은 같습니다.

3-1차(`eval_round3-1 (llm reranker).md`)의 LLM 재정렬을 세 가지로 다시 확인했습니다.

1. **재정렬 모델을 Claude Haiku 5.5로 바꾸면 어떤가.** 3-1차의 `gpt-5.4-mini`와 같은 입력 · 같은 프롬프트로 dev 셋만 돌렸습니다.
2. **Claude Sonnet 5.5로 바꾸면 어떤가.** 같은 조건으로 dev와 test를 돌렸습니다. Claude Code CLI(구독)로 불러 API 비용 없이 품질만 쟀습니다.
3. **평가셋이 GPT 쪽에 유리하게 만들어지지 않았는가.** C(일반인 상황) · B(조문→질문)는 Codex(GPT)가 질문을 만들고 정답을 판정했습니다. 그래서 GPT 재정렬의 이득이 부풀었을 수 있다는 걱정이 있었습니다. 판정자를 바꿔 보고(판정 편향), Claude가 질문을 새로 만들어 보았습니다(생성 편향).

## 요약

- **Sonnet 5.5 재정렬이 지금까지 가장 좋습니다.** 가중 nDCG@10이 dev 0.780 (GPT 0.749), test 0.769 (GPT 0.708)입니다. Sonnet − GPT = dev +0.031 [+0.010, +0.051], test +0.061 [+0.026, +0.096]. 1위 정답 비율(가중 hit@1)은 dev 0.822 → 0.888, test 0.755 → 0.875로 크게 올랐습니다.
- **GPT가 test에서 약했던 A(해석례)에서 Sonnet은 유지됩니다.** test A nDCG가 GPT 0.655, Sonnet 0.736입니다. 다만 C는 test에서 GPT와 차이가 없습니다 (+0.008 [−0.028, +0.041]).
- **서비스에 쓰려면 API 비용 · 속도를 따로 재야 합니다.** 이번에는 구독 CLI로 품질만 쟀습니다. 검색 1회에 입력 약 10.6K 토큰, 출력 약 50토큰입니다.
- **Haiku 재정렬은 GPT 재정렬보다 크게 못합니다.** dev 가중 nDCG@10이 재정렬 없음 0.615, GPT 0.749, Haiku 0.622입니다. Haiku − GPT = −0.127 [−0.160, −0.095]. 1위 정답 비율(가중 hit@1)은 Haiku가 0.555로 재정렬 없음(0.672)보다도 낮습니다.
- **Haiku가 나은 곳은 C 하나입니다** (재정렬 없음 대비 +0.063 [+0.025, +0.102]). A는 −0.009, B는 −0.061로 이득이 없습니다. Claude가 질문을 만든 A에서 GPT와의 차이가 가장 커서, 편향이 아니라 모델 차이로 봅니다.
- **판정 편향은 없습니다.** 같은 후보를 Claude와 Codex가 각각 판정했을 때 C · B 모두 98% 같은 등급(kappa 0.84 · 0.85)이고, 어느 쪽 판정으로 채점해도 GPT 재정렬 이득이 같습니다 (차이 C −0.002, B −0.012, A +0.004, 모두 구간이 0을 포함).
- **생성 편향도 보이지 않습니다.** Claude가 같은 지시문으로 C를 새로 만들고, B는 같은 조문 30개로 질문만 다시 썼습니다. GPT 재정렬 이득은 C에서 Codex 질문 +0.159, Claude 질문 +0.138 (차이 +0.022 [−0.023, +0.066])입니다. B에서는 오히려 Claude 질문에서 더 컸습니다 (+0.099 vs +0.169, 차이 −0.070 [−0.123, −0.020]).
- **결론: 1~3차에 쓴 평가셋을 그대로 씁니다.** C의 +0.022가 모두 편향이라고 해도 가중치(0.3)를 곱하면 가중 nDCG에서 약 0.007로, GPT 재정렬 이득(+0.13)에 비해 작습니다. Claude가 만든 C · B는 이번 점검에만 쓰고 평가셋에 섞지 않습니다.

## 1. Haiku 5.5 재정렬 (dev)

### 실행 조건

| 항목 | 값 |
|---|---|
| 평가셋 | dev: A 240 · C 120 · B 40문항 (3-1차와 같음) |
| 검색 | 원문 + 바꿔 쓴 질의 (`gpt-5.4-mini`, 저장된 응답), 가중 RRF, hybrid |
| 재정렬 | 상위 20개, 본문 앞 600자, 3-1차와 같은 프롬프트 |
| 모델 | `claude-haiku-5-5`, 생각(thinking) 끔 · effort `low` (GPT의 effort `none`에 맞춤) |
| 기준 날짜 | 2026-12-08 (3-1차 GPT 결과와 같은 날짜로 맞춤) |
| 보고서 | 재정렬 없음 `20261209-151608`, GPT `20261208-134230`, Haiku `20261209-151535` |

```bash
uv run python -m scripts.eval run eval/datasets/expc_rewrite.judged.dev.jsonl eval/datasets/scenario.judged.dev.jsonl \
  eval/datasets/synth.judged.dev.jsonl --modes hybrid --rewrite --rerank --rerank-model claude-haiku-5-5 --as-of 2026-12-08
```

- Haiku 호출 400번(저장된 응답 9개 제외 391번 새로 호출), 실패 0, 번호 일부 누락 6번(1.5%).
- 토큰: 입력 약 4.0M, 출력 약 16.7K. Anthropic API 키로 호출했습니다 (유료).

### 결과

| 지표 | 재정렬 없음 | GPT | Haiku |
|---|---|---|---|
| 가중 nDCG@10 | 0.615 | **0.749** | 0.622 |
| 가중 hit@1 | 0.672 | **0.822** | 0.555 |
| 가중 MRR@10 | 0.769 | **0.876** | 0.721 |
| A nDCG@10 (240) | 0.602 | **0.732** | 0.593 |
| C nDCG@10 (120) | 0.582 | **0.743** | 0.645 |
| B nDCG@10 (40) | 0.792 | **0.870** | 0.731 |
| A hit@1 | 0.671 | **0.821** | 0.512 |
| 검색 시간 p50 (ms) | 2,372 | 3,576 | 3,356 |

Haiku − 재정렬 없음 (상황 단위 paired bootstrap, 5000회):

| 평가셋 | 차이 [95%] |
|---|---|
| A | −0.009 [−0.047, +0.027] |
| C | +0.063 [+0.025, +0.102] |
| B | −0.061 [−0.128, +0.004] |
| 가중 | +0.007 [−0.033, +0.047] |

- Haiku는 정답을 상위 10개 안으로 끌어올리기는 합니다 (recall@10 A 0.620 → 0.665, hit@10 0.938 → 0.958). 하지만 1위 자리를 자주 틀린 조문에 내줍니다. A에서 재정렬 없음과 비교해 1위 정답을 새로 맞힌 문항이 26개, 잃은 문항이 64개입니다.
- 크게 떨어진 문항을 보면, 재정렬 전 1위였던 정답 조문을 내리고 다른 법령의 조문을 1위에 둔 경우가 많습니다.
- 생각(thinking)을 켜면 나아질 수 있지만 시험하지 않았습니다. 더 큰 모델(Sonnet)은 아래 2에서 시험했습니다.

## 2. Sonnet 5.5 재정렬 (dev · test)

### 실행 조건

| 항목 | 값 |
|---|---|
| 평가셋 · 검색 · 재정렬 입력 | Haiku와 같음 (상위 20개, 본문 앞 600자, 같은 프롬프트, 기준 날짜 2026-12-08) |
| 모델 | Claude Sonnet 5.5 (응답한 모델 `claude-sonnet-5-5` 확인) |
| 호출 | Claude Code CLI `claude -p` (구독 사용량, **API 키 안 씀**). 기본 시스템 프롬프트 대신 재정렬 프롬프트를 `--system-prompt`로, 도구 · MCP 끔, effort `low`(CLI에 `none`이 없음) |
| 보고서 dev | 재정렬 없음 `20261209-151608`, GPT `20261208-134230`, Sonnet `20261209-165633` |
| 보고서 test | 재정렬 없음 `20261209-170937` (2026-12-08로 다시 돌림), GPT `20261208-134624`, Sonnet `20261209-170921` |

```bash
uv run python -m scripts.eval run eval/datasets/expc_rewrite.judged.dev.jsonl eval/datasets/scenario.judged.dev.jsonl \
  eval/datasets/synth.judged.dev.jsonl --modes hybrid --rewrite --rerank --rerank-model claude-code:sonnet --as-of 2026-12-08
# test 는 *.judged.test.jsonl 로 같은 명령
```

- dev 400번(시험 6번 포함), 실패 0, 번호 일부 누락 12번(3.0%). test 200번, 실패 0, 누락 4번(2.0%).
- 토큰: dev 입력 4.25M · 출력 20.5K, test 입력 2.11M · 출력 10.1K. 출력이 문항당 약 50토큰이라 생각은 거의 하지 않았습니다.
- 호출 시간 중앙값 2.4초(p95 3.0초)지만 CLI를 매번 새로 띄우는 시간이 들어 있어 API 지연시간과 비교할 수 없습니다. 아래 표에는 검색 시간을 넣지 않았습니다.

### 결과

| 지표 | dev 없음 | dev GPT | dev Haiku | **dev Sonnet** | test 없음 | test GPT | **test Sonnet** |
|---|---|---|---|---|---|---|---|
| 가중 nDCG@10 | 0.615 | 0.749 | 0.622 | **0.780** | 0.623 | 0.708 | **0.769** |
| 가중 hit@1 | 0.672 | 0.822 | 0.555 | **0.888** | 0.695 | 0.755 | **0.875** |
| 가중 MRR@10 | 0.769 | 0.876 | 0.721 | **0.917** | 0.786 | 0.828 | **0.897** |
| A nDCG@10 | 0.602 | 0.732 | 0.593 | **0.758** | 0.601 | 0.655 | **0.736** |
| C nDCG@10 | 0.582 | 0.743 | 0.645 | **0.787** | 0.655 | 0.790 | **0.798** |
| B nDCG@10 | 0.792 | 0.870 | 0.731 | **0.890** | 0.661 | 0.775 | **0.882** |
| A hit@1 | 0.671 | 0.821 | 0.512 | **0.875** | 0.692 | 0.700 | **0.858** |

Sonnet − GPT (상황 단위 paired bootstrap, 5000회):

| 평가셋 | dev [95%] | test [95%] |
|---|---|---|
| A | +0.026 [+0.008, +0.044] | +0.080 [+0.050, +0.110] |
| C | +0.044 [+0.019, +0.068] | +0.008 [−0.028, +0.041] |
| B | +0.020 [−0.002, +0.049] | +0.107 [+0.044, +0.181] |
| **가중** | **+0.031 [+0.010, +0.051]** | **+0.061 [+0.026, +0.096]** |

- **1위 정확도가 가장 크게 좋아졌습니다.** GPT와 비교해 1위 정답을 새로 맞힌 문항 / 잃은 문항이 dev A 24 / 11, C 12 / 1, test A 22 / 3, C 5 / 4, B 4 / 0입니다.
- **test에서 GPT보다 차이가 더 벌어졌습니다.** GPT는 A에서 dev +0.130 → test +0.054로 이득이 줄었지만, Sonnet은 dev +0.156 → test +0.135로 거의 유지됩니다. 이번에는 설정을 dev에서 고르지 않았으므로 dev 숫자가 부풀 이유도 적습니다.
- **Haiku와는 격차가 큽니다** (dev 0.622 vs 0.780). Haiku가 약했던 것은 Claude라서가 아니라 모델 크기 · 등급 때문으로 봅니다.
- **편향으로 보기 어렵습니다.** A는 Claude가 질문을 만들었지만, Codex가 만들고 판정한 C · B에서도 Sonnet이 GPT 이상입니다 (dev C +0.044, test B +0.107). 3에서 GPT 쪽 생성 · 판정 편향은 보이지 않았습니다. Claude 쪽 생성 편향(Claude 재정렬이 Claude가 쓴 질문에 유리한지)은 따로 재지 않았습니다.

### 서비스에 쓰려면

- 구독 CLI는 평가용입니다. 서비스는 Anthropic API(`AnthropicLLM`, `--rerank-model claude-sonnet-5-5`)로 불러야 하고, 이때 비용 · 지연시간을 다시 재야 합니다.
- 비용은 검색 1회에 입력 약 10.6K · 출력 약 50토큰 기준으로 Sonnet API 가격을 곱해 계산합니다. GPT-mini보다 비쌀 것으로 봅니다.
- 상위 20개 대신 10개, 본문 600자 대신 더 짧게 하면 비용을 줄일 수 있지만 점수를 다시 확인해야 합니다.

## 3. 평가셋 편향 점검

### 평가셋을 누가 만들었나

| 셋 | 질문을 만든 쪽 | 정답을 판정한 쪽 |
|---|---|---|
| A 해석례 (expc_rewrite) | Claude (법제처 해석례를 고쳐 씀) | Claude + Codex 판정을 합침 |
| C 일반인 상황 (scenario) | Codex | Codex |
| B 조문→질문 (synth) | Codex | 원래 조문(seed) + Codex |

GPT 재정렬(`gpt-5.4-mini`)이 같은 계열이 만든 C · B에서 유리할 수 있는 길은 두 가지입니다.

- **판정 편향:** GPT 계열 판정자가 GPT 재정렬이 고르는 조문을 정답으로 더 잘 쳐 준다.
- **생성 편향:** GPT 계열이 쓴 질문의 말투나 용어가 GPT 재정렬에 더 맞는다.

### 3-1. 판정 편향: 같은 후보를 Claude로 다시 판정

C · B의 판정 후보(pool)를 그대로 두고 Claude(Opus 5.5)가 다시 판정했습니다. 그다음 같은 검색 결과(dev)를 Claude 판정과 Codex 판정으로 각각 채점했습니다.

| 셋 | 후보 | 같은 등급 | kappa | GPT 이득 (Claude 판정) | GPT 이득 (Codex 판정) | 차이 (Codex − Claude) |
|---|---|---|---|---|---|---|
| C | 5,044 | 98.0% | 0.837 | +0.164 | +0.162 | −0.002 [−0.014, +0.010] |
| B | 1,025 | 97.8% | 0.851 | +0.090 | +0.079 | −0.012 [−0.027, +0.003] |
| A (참고) | 5,532 | 93.7% | 0.688 | +0.126 | +0.130 | +0.004 [−0.013, +0.020] |

- 두 판정자가 거의 같게 판정하고, 어느 쪽으로 채점해도 GPT 이득이 같습니다. Claude 판정으로 채점하면 이득이 오히려 조금 큽니다.
- Haiku 이득도 판정자와 무관합니다 (C: Claude 판정 +0.062, Codex 판정 +0.063).

### 3-2. 생성 편향: Claude가 질문을 새로 만듦

**만든 방법**

| 셋 | 방법 | 결과 |
|---|---|---|
| C' (`scenario_claude`) | 같은 분야 15개 × 6상황, 같은 지시문. 조문을 보여 주지 않음 | 상황 90개 · 180문항, 법령명 유출 0 |
| B' (`synth_claude`) | **같은 조문 30개**(Codex 생성 당시인 2026-11-18 본문)로 질문만 다시 씀 | 60문항, 쓸 수 없음 · 유출 0 |

- 생성 모델: Claude Opus 5.5 (Claude Code CLI `claude -p`, 구독 사용량).
- 판정 후보: 기존 셋과 같은 `--depth 10`으로 모음 (C' 5,021개 / C 5,044개, B' 977개 / B 1,025개).
- 정답: Claude가 판정. 비교할 때 기존 C · B도 **Claude 판정**으로 채점해 판정자를 맞췄습니다.
- 검색: 재정렬 없음과 GPT 재정렬을 각 셋 전체(dev + test)로 돌림. 기준 날짜 2026-12-08.

질문 예 (B, 같은 조문):

| 조문 | Codex | Claude |
|---|---|---|
| 산후조리원 결격사유 (상황) | 산후조리원을 운영하다 관련 법 위반으로 징역을 살고 나온 지 2년 됐어요. 다른 산후조리원에 직원으로 취업할 수 있나요? | 예전에 산후조리원을 하다가 법을 어겨서 징역형 받고 출소한 지 2년 됐는데요, 지금 다시 산후조리원을 차리거나 거기서 일해도 괜찮을까요? |
| 산후조리원 결격사유 (용어) | 산후조리원 관련 법 위반으로 실형 집행을 마친 사람의 종사 결격기간은 얼마인가요? | 산후조리원 개설·운영자 및 종사자의 결격사유는 무엇인가? |

**결과** (nDCG@10, 정답은 모두 Claude 판정)

| 셋 | 질문 쓴 쪽 | 문항 | 재정렬 없음 | GPT | GPT 이득 [95%] | hit@1 없음 → GPT |
|---|---|---|---|---|---|---|
| C 전체 | Codex | 180 | 0.595 | 0.754 | +0.159 [+0.126, +0.193] | 0.667 → 0.833 |
| | Claude | 180 | 0.609 | 0.747 | +0.138 [+0.108, +0.168] | 0.650 → 0.850 |
| | **Codex − Claude** | | | | **+0.022 [−0.023, +0.066]** | |
| C 구어체 (user) | Codex | 90 | 0.648 | 0.801 | +0.153 | |
| | Claude | 90 | 0.632 | 0.762 | +0.130 | |
| C 짧은 검색어 (short) | Codex | 90 | 0.541 | 0.707 | +0.166 | |
| | Claude | 90 | 0.586 | 0.732 | +0.146 | |
| B 전체 | Codex | 60 | 0.726 | 0.825 | +0.099 [+0.064, +0.136] | 0.783 → 0.850 |
| | Claude | 60 | 0.689 | 0.858 | +0.169 [+0.122, +0.218] | 0.683 → 0.933 |
| | **Codex − Claude** (같은 조문끼리 짝) | | | | **−0.070 [−0.123, −0.020]** | |
| B 상황 (situation) | Codex | 30 | 0.687 | 0.784 | +0.097 | |
| | Claude | 30 | 0.587 | 0.829 | +0.242 | |
| B 용어 (term) | Codex | 30 | 0.765 | 0.866 | +0.101 | |
| | Claude | 30 | 0.791 | 0.888 | +0.097 | |

- C: Codex 질문에서 이득이 0.02 크지만 구간이 0을 포함합니다. GPT 재정렬 후 점수도 0.754와 0.747로 비슷합니다.
- B: 편향이라면 Codex 질문에서 이득이 커야 하는데 반대입니다. Claude가 쓴 상황 질문이 더 구어체라 재정렬 전 검색이 어려웠고(0.587 vs 0.687), GPT 재정렬이 그만큼 만회했습니다. 이득의 차이는 누가 썼는지보다 **질문의 말투 · 난이도**에서 옵니다.
- C의 차이는 상황 단위 독립 bootstrap(두 셋은 상황이 다름), B의 차이는 같은 조문끼리 짝지은 bootstrap입니다 (5000회).

### 3-3. 결론

- 판정 편향과 생성 편향 모두 GPT 재정렬 이득을 설명할 만큼 크지 않습니다. 3-1차의 "C · B는 GPT 계열이 만들고 판정해 이득이 부풀 수 있다"는 주의는 이번 점검으로 해소됐습니다.
- 평가셋은 1~3차와 같은 것을 계속 씁니다. 바꾸면 이전 회차와 비교할 수 없게 됩니다.
- Claude가 만든 C' · B'와 Claude 판정 결과는 `eval/datasets/`에 남겨 둡니다 (평가셋에는 넣지 않음).

## 실행 방법

Claude 생성 · 판정은 Claude Code CLI(`--backend claude-code`)로 했습니다. **Anthropic API 키를 쓰지 않습니다.** `eval/golden/claude_code.py`가 실행 환경에서 `ANTHROPIC_API_KEY` 등을 빼고, `claude auth status`가 claude.ai 구독 로그인이 아니면 멈춥니다.

```bash
# 생성 (Claude Opus 5.5, 구독)
uv run python -m scripts.eval scenario --backend claude-code --prefix scc --output eval/datasets/scenario_claude.jsonl
uv run python -m scripts.eval build-synth --backend claude-code --articles-from eval/datasets/synth.jsonl \
  --articles-as-of 2026-11-18 --prefix synthc --output eval/datasets/synth_claude.jsonl

# 판정 후보 (기존 셋과 같은 깊이)
uv run python -m scripts.eval pool eval/datasets/scenario_claude.jsonl --depth 10
uv run python -m scripts.eval pool eval/datasets/synth_claude.jsonl --depth 10

# Claude 판정 (기존 C · B 다시 판정, 새 셋 판정)
uv run python -m scripts.eval judge eval/datasets/scenario.pool.jsonl.gz --backend claude-code --tag claude --workers 3
uv run python -m scripts.eval judge eval/datasets/synth.pool.jsonl.gz --backend claude-code --tag claude --workers 3
uv run python -m scripts.eval judge eval/datasets/scenario_claude.pool.jsonl.gz --backend claude-code --tag claude --workers 3
uv run python -m scripts.eval judge eval/datasets/synth_claude.pool.jsonl.gz --backend claude-code --tag claude --workers 3

# 검색 (재정렬 없음 / GPT 재정렬). 기존 셋 → 20261209-160553 / 160611, 새 셋 → 161340 / 161846
uv run python -m scripts.eval run eval/datasets/scenario.judged.jsonl eval/datasets/synth.judged.jsonl \
  --modes hybrid --rewrite [--rerank] --as-of 2026-12-08
uv run python -m scripts.eval run eval/datasets/scenario_claude.claude.judged.jsonl eval/datasets/synth_claude.claude.judged.jsonl \
  --modes hybrid --rewrite [--rerank] --as-of 2026-12-08
```

- 새 셋 240문항의 바꿔 쓰기 · GPT 재정렬은 OpenAI API를 새로 불렀습니다 (바꿔 쓰기 238번, 재정렬 240번. 응답은 `eval/llm_responses.jsonl`에 저장). 기존 셋은 저장된 응답만 썼습니다.
- Claude가 만든 셋을 Codex로도 판정하려 했지만, Codex 설정 모델(`gpt-6.1-sol`)을 ChatGPT 계정에서 더는 쓸 수 없어 실패했습니다. 판정 편향은 3-1에서 없다고 확인했으므로 Claude 판정만 썼습니다.

### 추가한 코드

| 파일 | 내용 |
|---|---|
| `eval/golden/claude_code.py` | `claude -p`를 JSON 응답 함수로 씀. API 키 · 다른 제공사 환경 변수 제거, 구독 로그인 확인, 도구 · MCP 끔, 빈 임시 폴더 |
| `eval/golden/scenario.py`, `build_synth.py`, `judge.py` | `generate_claude_code`, `judge_claude_code`. 문항 id 앞부분(`prefix`), 생성기 기록(`meta.generator`), 정해진 조문 불러오기(`load_articles`) |
| `scripts/eval.py` | `scenario` · `build-synth` · `judge`에 `--backend claude-code`. `build-synth --articles-from/--articles-as-of/--prefix`, `scenario --prefix`. `run --rerank-model` (claude-* 는 Anthropic). `pool`을 `EVAL_AS_OF` 기준으로 검색 |
| `eval/golden/claude_code.py` (`ClaudeCodeLLM`) | 재정렬 등 `complete()` 호출을 `claude -p`로. `--rerank-model claude-code:<모델>`로 씀. 실제 응답 모델을 `served_by`에 기록 |
| `src/lawlens/generation/llm.py` | `AnthropicLLM`, 모델 이름으로 OpenAI / Anthropic을 고르는 `make_llm` |
| `tests/test_claude_code.py`, `tests/test_llm.py` | API 키가 빠지는지, 구독 로그인이 아니면 멈추는지, `AnthropicLLM` 응답 처리 |
