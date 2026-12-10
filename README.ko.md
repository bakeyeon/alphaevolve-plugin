# AlphaEvolve Plugin

[![Architecture diagram of bakeyeon/alphaevolve-plugin](https://gitdiagram.com/bakeyeon/alphaevolve-plugin/diagram.png)](https://gitdiagram.com/bakeyeon/alphaevolve-plugin?utm_source=readme&utm_medium=picture)
[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/bakeyeon/alphaevolve-plugin?utm_source=readme&utm_medium=badge)

[English](README.md) | **한국어**

Google DeepMind의 **AlphaEvolve**와 오픈소스 **OpenEvolve** 구조를 따라 만든 진화형 알고리즘 탐색·코드 최적화 플러그인입니다.
Claude Code와 Antigravity에서 쓸 수 있습니다.

> **베타 버전입니다.** 아직 개발 초기라 충분히 테스트하지 못했습니다. 결과를 그대로 믿기 전에 꼭 확인하시고, 문제가 생기면 [이슈](https://github.com/bakeyeon/alphaevolve-plugin/issues)로 알려 주세요.

## 설치

**Claude Code**
```
/plugin marketplace add bakeyeon/alphaevolve-plugin
/plugin install alphaevolve@alphaevolve-plugin
```

**Antigravity**: 저장소를 플러그인으로 추가하면 됩니다. 루트의 `plugin.json`을 사용합니다.

## 주요 기능

1. **에이전트 기반 진화 루프 (Mode A)**
   - 별도 패키지나 API 키 없이 에이전트가 직접 변이를 제안합니다.
   - `evolve_local.py`가 후보를 평가하고 `archive.json`과 `best_program.py`를 관리합니다.
   - 명령은 `init`, `sample`, `evaluate`, `status` 네 가지입니다.
2. **OpenEvolve CLI 연동 (Mode B)**
   - `pip install openevolve`와 바로 호환되는 `initial_program.py`, `evaluator.py`, `config.yaml`을 만듭니다.
   - **기본은 무료**입니다. LLM이 Ollama로 돌리는 로컬 모델(`qwen2.5-coder:7b`)이라 API 키도, 비용도 필요 없습니다. Claude는 옵션으로 섞을 수 있고(요청에 "클로드도 섞어서", "claude 30%"라고 쓰거나 `task_spec.json`의 `llm.claude`), 그 호출만 과금됩니다.
   - **백그라운드 실행과 경과 보고**: `evolve_watch.py`가 OpenEvolve를 백그라운드로 띄우고, 진행 상황, 갑작스러운 도약(치팅인지 확인 필요), 정체가 생기면 에이전트를 깨웁니다. 정체됐을 때 도움을 부를지는 사용자가 정합니다. 에이전트 세션이 변이 일부를 직접 쓰거나(API 비용 없음), Claude가 씁니다(과금).
3. **AlphaEvolve식 프롬프트 다양화 (Mode A, B 공통)**
   - 자식마다 지시문을 무작위로 뽑아 줍니다(다른 알고리즘 시도, 단순화, 상수만 조정, 아이디어 합치기, 경계 사례 고치기). 같은 부모가 매번 비슷한 수정만 받지 않고 여러 방향으로 밀립니다. Mode B는 "단계별로 생각하기"와 "짧게 답하기"도 번갈아 씁니다.
4. **믿을 수 있는 평가기 템플릿**
   - 정답 기준(정확한 DP)과 비교해 정확성을 판정합니다.
   - 시드를 고정한 무작위 인스턴스 40개와 경계 사례로 테스트하며, 최종 검증용 `--held-out` 분리 세트를 지원합니다.
   - 후보마다 별도 프로세스에서 시간 제한과 코드 길이 상한(`MAX_CODE_CHARS`)을 두고 실행합니다.
   - 점수(`combined_score`)는 항상 같은 값이 나오게 품질만 반영합니다. 실행 시간은 중앙값으로 따로 기록합니다.
5. **비공개 데이터 유출 방지 (`BLIND_MODE = True` 기본 적용)**
   - 에러 메시지 원문, 후보의 `print`/`stderr` 출력, 실제 데이터 값을 자동으로 마스킹하여 코퍼스 문장이나 참여자 정보가 에러 보고를 통해 클라우드 에이전트 컨텍스트로 새어 나가지 않게 막습니다.
   유출 경로 하나를 막는 장치이며, 이것만으로 GDPR을 준수하게 되지는 않습니다.

## 내 문제에 이 플러그인이 맞을까?

프로그래밍을 몰라도 됩니다. 문제를 평소 말로 설명하면 에이전트가 코드와 채점 스크립트를 만들고 루프를 돌립니다.
여러분이 가져올 것은 도메인 지식입니다. 어떤 답이 좋은 답인지, 어떤 답은 허용되지 않는지를 알려 주면 됩니다.

**한 줄 요약.** 여기서 말하는 진화는 "레시피를 여러 가지로 바꿔 보고, 하나씩 맛보고, 제일 나은 걸 남기는 일을 반복"하는 것입니다.
맛보기가 자동으로, 빠르게, 공정하게 되어야만 통합니다. 그래서 세 가지를 물어보세요.

1. **서술형이 아니라 OMR 객관식 시험처럼 기계가 채점할 수 있나요?** 채점은 세기, 재기, 비교하기만으로 해야 합니다. 사람의 판단이 들어가면 안 됩니다.
2. **채점하면서 답이 규칙을 지키는지도 확인할 수 있나요?** (규칙 위반이 없다, 믿을 수 있는 느린 버전과 결과가 같다)
3. **채점 한 번이 몇 시간이 아니라 몇 초 안에 끝나나요?** 진화는 수십에서 수백 번 시도합니다.

셋 다 "예"면 이 플러그인이 잘 맞습니다. 하나라도 "아니오"면 보통 더 간단한 방법이 낫습니다.

### "기계가 채점할 수 있다"는 게 무슨 뜻인가요

| 문제 | 채점 방법 | 하는 일 |
|---|---|---|
| 96웰 플레이트 샘플 배치 | 같은 샘플의 반복이 같은 플레이트에 들어간 쌍을 센다. 0이면 만점 | 세기 |
| 공용 장비 예약 | 모든 요청의 대기 시간을 더한다. 작을수록 좋음 | 재기 |
| 느린 전처리 함수 | 스톱워치로 시간을 재고, 원래 함수와 출력이 같은지 확인 | 재기, 비교하기 |
| 분류 규칙 | 정답이 달린 예시 500개에서 맞힌 개수를 센다 | 세기, 비교하기 |
| 학습 배치 묶기 | 채워 넣은 패딩(빈칸) 수를 센다 | 세기 |

기계가 채점하기 어려운 것: "이 그림이 보기 좋은가?", "이 초록이 설득력 있는가?", "이 가설이 새로운가?"
사람마다 점수가 다르고, 같은 사람도 내일은 다르게 줄 수 있습니다.

**확인해 보기: 규칙을 코드로 짤 수 있나?** 에이전트에게 이렇게 물어보세요.
*"이 채점 규칙을 파이썬 함수로 짜 줘. AI 호출이나 사람 판단 없이, 세기·재기·비교하기만 써."*
짤 수 있으면 기계가 채점할 수 있습니다. 함수 안에 "AI에게 물어본다"나 "적절한지 판단한다" 같은 단계가 필요하다면 못 합니다.
어차피 진화 루프에 필요한 게 바로 이 스크립트라서, 이게 가장 직접적인 테스트입니다.

*사고실험:* 이 규칙을 조교 두 명에게 넘겼다고 상상해 보세요. 둘이 언제나 같은 점수를 낼까요? 아니라면 규칙이 아직 애매한 겁니다.

*에이전트 두 개는 경고 신호로만:* 같은 규칙과 같은 예시 답을 서로 다른 에이전트 세션 두 개에 줘 볼 수 있습니다.
점수가 다르면 규칙이 애매하다는 뜻입니다. 같다고 해서 증명은 아닙니다. 같은 모델은 생각하는 방식이 비슷해서
"이 초록이 설득력 있나?" 같은 애매한 질문에도 같은 점수를 줄 수 있습니다.

**애매한 목표는 셀 수 있는 조각으로 쪼개세요.** "좋은 실험 설계인가?"는 그대로는 채점할 수 없지만 조각은 됩니다.
조건마다 샘플 수가 같은지(차이를 센다), 대조군이 날짜별로 고르게 퍼졌는지(치우침을 잰다), 총 비용이 예산 안인지(비교한다).

AI에게 "1점에서 10점으로 평가해"라고 시킬 수도 있지만, 점수가 들쭉날쭉하고 진화가 문제를 푸는 대신 AI 채점자의 비위를 맞추는 쪽으로 흐르기 쉽습니다. 주 점수로는 쓰지 마세요.

### 잘 맞는 경우: 작업

| 분야 | 쉬운 말로 한 문제 | 점수 | 꼭 지켜야 할 규칙 |
|---|---|---|---|
| 실험 생물학 | 반복 샘플과 대조군이 고르게 퍼지도록 96웰 플레이트에 샘플 배치 | 제약 위반 수가 적고 균형이 좋을수록 | 모든 샘플이 정확히 한 번 배치 |
| 심리학 | 참가자마다 자극 순서를 정해 어떤 항목도 늘 앞이나 뒤에 오지 않게 하기(역균형화) | 위치·순서 치우침 | 모든 참가자가 모든 항목을 한 번씩 봄 |
| 모든 실험실 | 공용 장비(시퀀서, 현미경) 예약 요청 여러 건 배정 | 총 대기 시간 | 중복 예약 없음, 마감 준수 |
| 언어학, NLP | 큰 말뭉치에서 너무 느린 텍스트 정제·토큰화 함수 | 고정 샘플에서 실행 시간 | 지금 함수와 출력이 똑같음 |
| 생물정보학 | 파이프라인의 병목인 직접 만든 서열 점수 함수 | 실행 시간, 메모리 | 원래 함수와 점수가 같음 |
| 운영, 물류 | 현장 조사 방문지나 배송 경로 짜기 | 총 이동 거리 | 모든 장소 방문, 시간대 준수 |
| ML 학습 | 길이가 제각각인 시퀀스를 패딩이 최소가 되도록 배치에 묶기 | 패딩 비율, 에폭당 배치 수 | 모든 시퀀스 한 번씩 사용, 배치 크기 제한 |
| ML 학습 | 데이터 전처리 단계나 직접 만든 레이어 하나 빠르게 하기 | 고정된 작은 입력에서 실행 시간과 최대 메모리 | 기준 코드와 출력이 같음 |

**대규모 학습 코드.** 학습 전체를 진화시킬 수는 없습니다. 평가 한 번에 몇 시간씩 걸리기 때문입니다.
대신 느린 부분 하나(전처리 단계, 배치 묶는 규칙, 직접 만든 연산 하나)를 떼어 내고, 고정된 작은 입력을 주고,
결과가 같은지 확인하면서 속도와 메모리를 몇 초 안에 채점합니다. 평가기 템플릿은 실행 시간을 잽니다.
메모리는 에이전트에게 최대 메모리 지표를 추가해 달라고 하세요(예: `tracemalloc`, GPU라면 `torch.cuda.max_memory_allocated`).
그다음 개선된 부분을 전체 학습 코드에 다시 넣고 실제로 빨라졌는지 확인합니다.

### 잘 맞는 경우: 데이터에서 규칙을 찾는 연구 실험

진화로 설명을 찾을 수도 있습니다. 데이터를 재현하는 작고 읽을 수 있는 프로그램(규칙 목록, 공식, 간단한 시뮬레이션)을 찾는 것입니다.
그 프로그램이 곧 가설이고, 직접 읽어 볼 수 있습니다. 이게 통하려면 원칙이 하나 있습니다.

**프로그램이 보지 못한 데이터로만 채점하세요.** 데이터 일부를 시기나 항목 기준으로 떼어 두고, 그 부분으로만 채점합니다.
그러지 않으면 진화가 데이터를 외워 버려서 점수가 아무 의미가 없습니다. 아직 오지 않은 미래로는 예측을 채점할 수 없으니,
과거의 어느 해를 "지금"이라고 치고 그 뒤에 실제로 일어난 일과 비교해 채점합니다(백테스팅이라고 합니다).

**예시: 언어 변이가 어떻게 갈라지고, 앞으로 어디로 갈까?**
질문을 채점할 수 있는 형태로 바꾸면 됩니다. 두 가지 방식이 있습니다.

1. **음운 변화 규칙.** 데이터: 옛 어형과 여러 방언에서 실제로 쓰이는 어형.
   진화시킬 것: 옛 어형을 각 방언 어형으로 바꾸는, 순서가 있는 음운 변화 규칙 목록.
   채점: 학습에서 떼어 둔 단어들에서 예측 어형과 실제 어형이 몇 글자 다른지(편집 거리).
   규칙: 일반적인 음운 규칙만 허용하고 단어별 예외는 금지합니다. 그래야 프로그램이 정답을 외워 두지 못합니다.
   얻는 것: 방언마다 그럴듯한 규칙 순서, 그리고 규칙을 따르지 않는 단어들(차용어일 가능성).
2. **변이형 사용의 추이.** 데이터: 경쟁하는 변이형(예: 두 가지 어미)이 시기·지역별로 얼마나 쓰였는지(말뭉치나 설문).
   진화시킬 것: 변화의 작은 모형. 공식일 수도 있고, 이웃과 권위 있는 형태를 따라 하는 화자들의 시뮬레이션일 수도 있습니다.
   채점: 1950-1990년 데이터로 맞추고 2000-2020년을 예측해 실제 관측과의 오차를 잽니다.
   그다음 가장 좋은 모형을 앞으로 돌려 추이를 전망합니다.

| 분야 | 진화시킬 것 | 떼어 둔 데이터로 채점 |
|---|---|---|
| 언어학 | 단어 목록으로 화자의 방언을 맞히는 규칙 | 떼어 둔 화자들에서 정확도 |
| 생태학 | 날씨를 입력으로 받는 개체 수 증가 규칙 | 이후 연도 개체 수 예측 오차 |
| 역학 | 단기 환자 수 예측 규칙 | 과거 몇 주에 대한 백테스트 오차 |

결과를 쓸 때 꼭 밝혀 둘 한계:
- **잘 맞는다고 원인이 증명되진 않습니다.** 서로 다른 여러 프로그램이 똑같이 잘 맞을 수 있습니다. 1등만 보지 말고 상위 몇 개를 비교하고, 도메인 지식으로 판단하세요.
- **데이터가 적으면 과적합되기 쉽습니다.** 프로그램을 작게 유지하고 떼어 둔 데이터는 건드리지 마세요.
- **멀리 내다볼수록 예측은 불확실해집니다.** 사실이 아니라 시나리오로, 백테스트 오차와 함께 보고하세요.

### 딥러닝(신경망)과는 무엇이 다른가?

전산언어학(CL)이나 데이터 분석을 시작할 때 겉보기에는 둘 다 "데이터를 넣고 더 잘 맞히는 모형을 얻는 것"처럼 보이지만, 결과물과 작동 방식이 전혀 다릅니다:

| 질문 | 딥러닝 (신경망 학습·파인튜닝) | 코드 진화 (이 플러그인) |
|---|---|---|
| **최종 결과물이 무엇인가?** | 수백만 개의 숫자(가중치 파일). 예측은 잘하지만, 숫자만 봐서는 *왜* 그렇게 판단했는지 알기 어렵습니다(블랙박스). | `best_program.py`: 사람이 한 줄씩 읽고 논문에 바로 적을 수 있는 짧은 파이썬 함수(규칙 순서, 공식, 휴리스틱). |
| **어떻게 개선하는가?** | 오차를 미분(경사하강법)해서 숫자를 조금씩 고칩니다. 평가 함수가 미분 가능해야 합니다. | 코드를 고쳐 쓰고 채점기로 시험합니다. 미분이 필요 없어서 이산적인 규칙 순서, 스케줄링, 실행 속도 개선에도 그대로 씁니다. |
| **데이터와 장비가 얼마나 필요한가?** | 보통 수만~수백만 건의 데이터와 GPU가 필요하고, 데이터가 적으면 쉽게 과적합됩니다. | 코드 길이를 짧게 제한하면 단어 수백 개짜리 소규모 데이터나(스케줄링·속도 문제는 데이터 없이도) 랩탑 CPU에서 돌아갑니다. |
| **언제 어느 쪽을 쓰나?** | 문맥 의미, 음성, 이미지처럼 짧은 규칙 몇 개로 적을 수 없는 복잡한 패턴. | 연구 가설 자체가 '명시적인 규칙 순서·공식·시뮬레이션'일 때, 또는 파이프라인의 느린 코드 조각을 빠르게 만들 때. |

### 굳이 안 써도 되는 경우

| 상황 | 진화가 도움이 안 되는 이유 | 대신 쓸 것 |
|---|---|---|
| 이미 방법이 알려진 표준 작업(정렬, 최단 경로, 선형 회귀, 서열 정렬) | 전문가들이 이미 최선의 방법을 찾아 둠 | 기존 라이브러리. 어떤 걸 쓸지 에이전트에게 물어보세요 |
| 숫자 몇 개 조정(학습률, 임계값) | 코드가 아니라 숫자를 찾는 문제 | 그리드 탐색이나 Optuna 같은 튜너 |
| 효과가 진짜인지 검정(A 집단과 B 집단 비교) | 탐색이 아니라 통계 문제 | 표준 통계 검정 |
| 자동 점수가 없음(글의 완성도, 그림 디자인, "이 가설이 흥미로운가") | 시도끼리 비교할 기준이 없음 | 에이전트에게 바로 묻고 직접 판단 |
| 평가 한 번에 몇 분에서 몇 시간(학습 전체, 밤새 도는 시뮬레이션, 실제 실험) | 수백 번 시도하면 몇 주가 걸림 | 먼저 빠른 축소 문제로 바꾸거나 직접 최적화 |
| 코드가 틀리거나 멈춤 | 진화는 돌아가는 코드를 개선할 뿐 버그를 고치지 않음 | 에이전트에게 버그 수정 요청 |
| 한 번만 돌릴 스크립트 | 몇 초 아껴도 의미 없음 | 돌아가는 가장 간단한 버전 |

### 시작 프롬프트: 내 연구에 맞을까?

잘 모르겠다면 아래를 Claude Code(또는 웹 페이지를 읽을 수 있는 에이전트)에 붙여 넣고 대괄호를 채우세요.
플러그인을 설치하지 않았어도 쓸 수 있습니다.

```text
https://github.com/bakeyeon/alphaevolve-plugin 의 README와 skills/alphaevolve/SKILL.md를 읽어 줘.
그다음 내 연구에서 이 플러그인을 쓸 만한 부분이 있는지 분석해 줘.

내 연구: [무엇을 연구하는지, 어떤 데이터가 있는지, 무엇이 느리거나 반복적이거나 정하기 어려운지]

다음 순서로 답해 줘:
1. 후보: 진화시킬 프로그램이 될 수 있는 내 작업의 부분들
2. 부분마다 README의 세 가지 질문(OMR 객관식처럼 기계가 채점할 수 있나? 채점하면서 규칙도
   확인할 수 있나? 채점 한 번이 몇 초 안에 끝나나?)에 예/아니오와 이유
3. "예"인 부분: 프로그램이 무엇이 될지, 점수, 규칙, 떼어 둘 데이터
4. "아니오"인 부분: 이유와 대신 쓸 방법
5. 추천: 가장 먼저 시작할 한 곳, 또는 "이 플러그인은 맞지 않음"
나는 프로그래머가 아니니 쉬운 말로 설명해 줘. 아직 코드는 쓰지 마.
```

"내 연구" 줄 대신 이렇게 바꿔 쓸 수도 있습니다.
- **코드가 있을 때:** *"내 분석 코드는 [폴더]에 있어. 느린 부분과 손으로 정한 규칙·휴리스틱을 찾아서 각각 같은 방식으로 확인해 줘."*
- **논문이나 초안이 있을 때:** *"내 초안은 [파일]이야. 방법 섹션의 각 단계를 같은 방식으로 확인해 줘."*
- **짧게 답을 원할 때:** *"README의 세 가지 질문으로 따져서, 이 플러그인이 [작업]에 도움이 될지 세 문장으로 답해 줘."*

### 프로그래밍을 몰라도 시작하는 법

1. 문제를 설명합니다: *"샘플 300개를 96웰 플레이트에 배정해. 같은 샘플의 반복은 같은 플레이트에 두면 안 되고, 플레이트마다 대조군이 4개 필요해. 플레이트끼리 최대한 균형 있게 해 줘."*
2. 에이전트가 단순하고 확실히 맞는 버전(L1)과 채점 스크립트를 만듭니다.
3. **채점 스크립트는 직접 확인하세요.** 예시 답 몇 개와 점수, 규칙 검사 결과를 보여 달라고 하고, 규칙을 코드로 짤 수 있는지 물어보세요. 나쁜 답이 좋은 점수를 받으면 알려 주세요. 진화는 점수만 쫓아갑니다.
4. Mode A 루프를 돌리고, `best_program.py`와 점수 기록을 에이전트와 함께 읽습니다.

## 비공개 데이터·코퍼스 다루기 (GDPR / IRB 데이터)

AlphaEvolve 구조는 **코드를 짜는 AI**와 **데이터를 채점하는 로컬 평가기(`evaluator.py`)**가 분리되어 있어서, 클라우드 AI에게는 코퍼스 원문을 보여주지 않고 파이썬 코드와 집계 점수만 주고받으며 진화시킬 수 있습니다.

에러 메시지나 디버그 출력으로 코퍼스 원문이 새어나가는 것을 막기 위해, `evaluator.py`에는 **`BLIND_MODE = True`가 기본값(Default)으로 켜져 있습니다**:
- **에러 메시지 원문 마스킹**: 후보 코드가 크래시날 때(예: `KeyError('민감한_발화문')` 등) 예외 메시지 문자열과 `stderr`를 모두 제거하고, **예외 종류와 줄 번호(`KeyError at candidate.py:24 in solve`)만** 에이전트에게 돌려줍니다.
- **`print` 출력 완전 차단**: 후보 코드가 데이터를 `print()`하더라도 결과가 에이전트에게 전달되지 않습니다.
- **집계 지표만 반환**: 제약 위반 시에도 실제 데이터 값 대신 몇 번째 케이스에서 어떤 규칙을 어겼는지만 리포트합니다.

> **`BLIND_MODE`가 하지 않는 일.** 막는 것은 에러 메시지라는 유출 경로 하나입니다. 이것만으로 GDPR이나 IRB 기준을
> 지키게 되지는 않습니다. GDPR에서는 가명 처리한 데이터도 여전히 개인정보이고, 처리 근거, 데이터 이용 계약, 윤리 승인은
> 따로 필요합니다. 소속 기관의 개인정보 담당자나 IRB에 확인하세요.

**민감 데이터(유럽 GDPR·DSGVO / 대학 IRB 코퍼스 등) 실험 시 4단계 수칙:**
1. **데이터를 넣기 전에 민감정보(PII)부터 미리 마스킹·가명화하기**: 로컬에서 평가하더라도, 실험 전처리 단계에서 참여자 실명, 고유 ID, 연락처, 세부 주소나 특정인을 알아볼 수 있는 발화 내 고유명사는 반드시 `SPK_001`, `[NAME]`, `[LOC]` 등으로 **미리 마스킹(가명화)**한 뒤 투입하세요.
2. **에이전트에게는 3줄짜리 가짜 더미 파일(`dummy_sample.tsv`)만 보여주기**: 실제 코퍼스는 작업 폴더 바깥에 두고, 컬럼 구조만 똑같은 가짜 예시 3줄만 프로젝트에 넣어줍니다. `.claude/settings.json`의 `permissions.deny`는 보조 수단일 뿐입니다. Read를 막아도 에이전트가 Bash(`cat`, `python`)로 파일을 열 수 있기 때문입니다.
3. **`evaluator.py`의 `BLIND_MODE = True` 유지하기**: 실제 채점은 로컬의 `evaluator.py`가 비공개 경로의 파일을 읽어서 수행하고, 에이전트에게는 점수 숫자만 돌려줍니다.
4. **완전 오프라인이 필요하다면**: Mode B(`openevolve`)를 쓰세요. 기본 LLM이 이미 로컬 모델입니다(Ollama, `http://localhost:11434/v1`). LM Studio나 vLLM을 쓰려면 `api_base`와 모델 이름만 바꾸면 됩니다. `llm.claude`는 꺼 두세요. Mode A는 클라우드 에이전트를 쓰므로 오프라인이 아닙니다.

## 추천 흐름: 3단계 다음에 진화

1. **L1 기본**: 정의를 그대로 옮긴, 확실히 맞는 코드. 평가기의 정답 기준이 됩니다.
2. **L2 깔끔**: 읽기 좋고 실용적인 알고리즘
3. **L3 최적**: 직접 유도할 수 있는 가장 좋은 방법
4. **진화**: L3보다 더 나은 답을 탐색하고 싶을 때만 씁니다. 점수를 코드로 계산할 수 있는 문제여야 합니다.

## 시작 프롬프트 예시

- *"이 알고리즘을 AlphaEvolve 방식으로 진화 탐색 및 성능 최적화해 줘"*
- *"내 최적화 문제를 위한 AlphaEvolve / OpenEvolve 평가기(evaluator)와 초기 프로그램을 구성해 줘"*
- *"휴리스틱 점수를 극대화하도록 함수를 진화적으로 개선해 줘"*

## 말로 설명하면 JSON으로: `task_spec.json`

하고 싶은 걸 한국어나 영어 한 문장으로 쓰면 `task_spec.py`가 평가기를 만들 때 쓸 구조화된 명세로 바꿔 줍니다.

```bash
python skills/alphaevolve/scripts/task_spec.py parse \
  "data/train.csv로 정확도+F1 60:40 복합점수, 암기금지, 순수파이썬, 홀드아웃 20%" -o task_spec.json
python skills/alphaevolve/scripts/task_spec.py validate task_spec.json
python skills/alphaevolve/scripts/scaffold_evolve.py --target-dir ./evolve_workspace --spec task_spec.json
```

- **파서에 AI가 없습니다.** 키워드로 맞추기 때문에 같은 문장은 항상 같은 JSON이 됩니다.
- **`null`이 없습니다.** 모든 칸에 값이 들어갑니다. 말하지 않은 칸은 기본값으로 채우고 `auto_filled_defaults`에 적어 둡니다.
  `evidence`는 어떤 단어가 각 값을 정했는지, `review_notes`는 아직 정해야 할 것을 보여 줍니다. 시작 전에 이 세 가지를 꼭 읽으세요.
- **점수는 하나.** `combined_score`는 지표들의 가중합인데, 각 지표를 먼저 [0, 1]로 바꿉니다(상관계수는 `(x+1)/2`,
  오류율은 `1-x`). 그래서 항상 "높을수록 좋음"입니다. 실행이 터진 프로그램은 `failure_score`(-1.0)를 받아서 어떤 진짜 답보다도 낮습니다.
- **예산.** `budget`에는 `max_generations`(기본 50), `plateau_generations`(이만큼 연속으로 개선이 없으면 멈춤, 기본 10),
  `concurrency`(동시 평가 수, 기본 4), `cascade`(기본 켬)가 들어갑니다. `evolve_local.py`는 `max_generations`를 넘겨서 돌리지 않습니다.
- **경고.** `validate`는 `warnings`도 보여 줍니다. 예를 들어 지표가 다섯 개를 넘으면 경고합니다(보통 3–5개가 한계입니다.
  더 많으면 가중치가 너무 작아져서 탐색이 무엇을 올려야 할지 구분하지 못합니다).
- `scaffold_evolve.py --spec`은 새 `evaluator.py`에 안전장치 값(시드, 시간 제한, 코드 길이 상한, `BLIND_MODE`, 실패 점수,
  금지 import, cascade)을, `config.yaml`에 예산을 적어 넣습니다. 지표 계산 코드 자체는 내 데이터에 맞게 직접(또는 에이전트가) 써야 합니다.

알아듣는 표현 예: 지표(정확도/accuracy, 방향 정확도, 스피어만/상관계수, 피어슨, F1, 정밀도, 재현율, AUC, RMSE, MAE, 오류율),
가중치(`정확도 0.6`, `60:40`, `7대3`, `가중치 0.6, 0.4`), `홀드아웃 20%`, `타임아웃 30초`, `코드 4000자 이내`, `시드 42`,
`group_id 기준으로 분리`, `순수파이썬`, `sklearn·torch 금지`, `암기금지`, `미래 누수 금지`, `IRB`/`개인정보`(`BLIND_MODE` 유지),
`region별`(슬라이스 진단), `100세대`/`30 generations`, `병렬 8`/`concurrency 2`, `15세대 동안 개선 없으면`/`patience 5`,
`cascade 끄기`/`cascade off`. 속도 표현(`빠르게`, `runtime`)은 점수에 넣지 않고 `runtime_ms`를 MAP-Elites 특성으로만 둡니다.
시간 측정은 매번 흔들리기 때문입니다.

## 구조
```
skills/alphaevolve/SKILL.md                     스킬 설명과 작업 절차
skills/alphaevolve/scripts/task_spec.py         자연어 요청 -> task_spec.json, 그리고 검사
skills/alphaevolve/scripts/scaffold_evolve.py   작업 폴더 생성 (기존 파일은 덮어쓰지 않음)
skills/alphaevolve/scripts/templates/           initial_program.py, evaluator.py, config.yaml, evolve_local.py
tests/test_task_spec.py                         python -m unittest discover -s tests
```

## 로컬 진화 코드 한눈에 보기

Mode A에서는 스크립트 세 개가 일을 나눕니다. `scaffold_evolve.py`는 작업 폴더를 한 번 만들고,
`evaluator.py`는 프로그램 하나를 채점하고, `evolve_local.py`는 모든 시도의 기록을 남기며 어느 것이 최고인지 정합니다.
새 프로그램은 에이전트가 쓰고, 이 스크립트들은 판정과 기록만 합니다.

**`task_spec.py`**
- `parse_prompt(prompt)`: 자연어 요청을 `null` 없는 명세로 바꾸고 `auto_filled_defaults`, `evidence`, `review_notes`를 붙입니다.
- `validate_spec(spec)`: 명세의 문제를 모두 찾습니다(`null`, 잘못된 타입, 합이 1이 아닌 가중치, 0 이상인 실패 점수, 진화 시드와 같은 홀드아웃 시드, 범위를 벗어난 예산).
- `spec_warnings(spec)`: 명세로는 유효하지만 사람이 봐야 할 점(지표 다섯 개 초과, 가중치 0.05 미만인 지표, 절대 발동하지 않는 조기 종료 설정).

**`scaffold_evolve.py`**
- `scaffold(target_dir, task_name, spec)`: 템플릿 파일 네 개를 새 작업 폴더에 복사하고 `candidates/`를 만듭니다. 이미 있는 파일은 건너뛰어서 직접 고친 내용을 덮어쓰지 않습니다. `--spec`을 주면 `task_spec.json`도 복사하고, 명세의 안전장치 값을 새 `evaluator.py`와 `config.yaml`에 적어 넣습니다.

**`evaluator.py`**
- `make_instances(seed, n)`: 테스트 세트를 만듭니다. 시드를 고정한 무작위 문제 n개와 정해진 경계 사례입니다. 시드가 같으니 모든 후보가 같은 문제로 시험받습니다.
- `reference_solve(items, capacity)`: 진짜 최적값을 주는 믿을 수 있는 느린 풀이(정확한 DP)입니다.
- `evaluate(program_path, held_out=False)`: 코드 길이 상한(`MAX_CODE_CHARS`, 답 외우기 테이블 방지)을 먼저 확인하고, 후보를 별도 프로세스에서 시간 제한을 두고 실행한 뒤, 아래 세 단계를 거쳐 지표를 돌려줍니다: `combined_score`, `valid`, `split`, `optimality_ratio`, `optimal_fraction`, `runtime_ms`, `complexity`, 슬라이스별 점수 `slice_*`, `insights`. `held_out=True`(또는 CLI에서 `--held-out`)를 넘기면 진화 동안 쓰지 않은 `HELD_OUT_SEED` 데이터로 일반화 성능을 검증합니다. 탈락한 후보에는 어느 단계에서 걸렸는지 `stage`(`static`, `run`, `validation`, `determinism`, `verification`)가 붙습니다.
- `evaluate_stage1(program_path)` / `evaluate_stage2(program_path)`: 단계별 평가(cascade). 1단계는 작은 부분집합(`CASCADE_QUICK_N`개 무작위 문제 + 경계 사례)만 채점하고 `cascade_stage: "quick"`을 붙입니다. 2단계는 전체 `evaluate`입니다. OpenEvolve는 `cascade_evaluation`이 true일 때 이 둘을 부릅니다.
- `validate(cases, out)`: 1단계 검증(Validation). 출력 형식이 맞는지만 봅니다. 문제마다 답이 하나씩 있는지, 각 답이 정수 인덱스 리스트인지, NaN·inf가 없는지. 답을 억지로 변환하지 않으므로 `1.7`이나 `True`가 조용히 `1`로 바뀌지 않고 오류로 보고됩니다.
- `verify(cases, answers)`: 2단계 확인(Verification). 문제의 규칙(인덱스 범위·중복, 용량 초과)을 지키는지 봅니다.
- `score(cases, answers)`: 3단계 평가(Evaluation). 두 단계를 통과한 답만 가치 / 최적값으로 채점합니다.
- `case_slices(items, capacity)`와 `slice_report(...)`: 문제마다 라벨(여기서는 크기, 용량이 얼마나 빠듯한지)을 붙이고 라벨별 평균 품질을 보고합니다. `insights`는 `{"label", "text"}` 객체 리스트로, 가장 약한 슬라이스를 짚습니다. 예: `{"label": "weakest slice", "text": "size=small: quality 0.9729 vs 0.9868 overall, 10/13 optimal"}`. 다른 라벨: `verification`, `optimality gap`, `privacy`, `cascade`, `balanced`, `<stage> failure`. 라벨은 내 문제에 맞게(지역, 크기 구간 등) 바꾸세요. `BLIND_MODE`에서는 `SLICE_MIN_COUNT`보다 작은 슬라이스를 숨겨서 숫자 하나가 참여자 한 명을 가리키지 않게 합니다.
- 부분 점수(`VERIFY_MODE = "partial"`, 기본값): 규칙을 어긴 답은 그 문제에서만 0점이고 나머지는 그대로 채점합니다. 거의 맞는 프로그램도 "얼마나 가까운지" 신호를 받습니다. 몇 개가 어떤 규칙을 어겼는지는 `verification_pass_fraction`과 insight 줄로 나옵니다. `"strict"`로 두면 하나만 어겨도 탈락입니다.
- 보상 해킹(reward hacking) 방어 (각각 설정값, 기본은 모두 켜짐):
  - `_harness_violation(code)`: EVOLVE-BLOCK 바깥 코드가 `initial_program.py`와 같아야 합니다(`CHECK_OUTSIDE_BLOCK`, 줄바꿈·빈 줄 차이는 무시).
  - `_static_violation(code)`: 문법 트리(AST)를 읽어 `FORBIDDEN_IMPORTS`, 동적 import(`__import__`, `importlib`, `exec`, `eval`)를 막고, `BLOCK_INTROSPECTION`이 켜져 있으면 평가기나 파일에 손댈 수 있는 모듈·이름(`sys._getframe`, `os`, `open`, `getattr`, `__dict__` 등)도 막습니다.
  - `CHECK_DETERMINISM`: 한 번 실행 안의 반복끼리 답이 같아야 하고, 해시 시드를 바꾼 새 프로세스에서 한 번 더 돌려도 답이 같아야 합니다(`_run`이 각 실행을 맡음). 무작위를 쓰는 후보는 시드를 고정해야 합니다.
  - 선택형 AST 간결성 / MDL 가드(기본 꺼짐이라 배낭 기준 점수는 그대로): `_ast_complexity(code)`가 EVOLVE-BLOCK 안의 `math_ops`와 `branch_count`를 세어 상한(`MAX_MATH_OPS`, `MAX_BRANCH_COUNT`)이나 리터럴 룩업 테이블(`BLOCK_LITERAL_TABLES`)을 막고, `FREE_MATH_OPS`를 넘는 연산에 선형 MDL 페널티(`PARSIMONY_GAMMA`)와 `parsimony` 인사이트를 부여할 수 있습니다.
- `_fail(error, stage)`: 탈락한 후보의 지표입니다(`FAILURE_SCORE`, `valid` 0, 걸린 단계, 탈락 이유).

**`evolve_local.py`** (명령)
- 선택 인자 `--track <이름>`을 주면 같은 작업 폴더 안에서 `archive_<이름>.json`, `best_program_<이름>.py`, `candidates_<이름>/`을 분리해 독립 실험·절제 실험(ablation)을 돌릴 수 있습니다.
- `init` (`cmd_init`): `initial_program.py`를 `gen_000`으로 채점하고 새 `archive.json`을 시작합니다.
- `sample` (`cmd_sample`): 다음에 변형할 부모를 추천합니다. 최고 점수 후보들(exploit)과 크기가 다른 프로그램 최대 두 개(explore)를 함께 줘서 한 아이디어에 갇히지 않게 합니다. 부모마다 자식이 따를 `directive`(`DIRECTIVES`에서 뽑음, `config.yaml`과 같은 목록)가 붙습니다.
- `evaluate` (`cmd_evaluate`): 새 후보를 `candidates/`에 복사해 채점하고, 부모와 변경 이유와 함께 기록하고, `delta_vs_parent`를 알려 줍니다(양수면 변경이 도움이 됨). 기준 프로그램보다 10배 넘게 빠른 유효한 자식에는 `flags`가 붙습니다(`_flags`, `FAST_FLAG_RATIO`). 점수를 믿기 전에 답을 캐시해 둔 건 아닌지 확인하세요. cascade가 켜져 있으면 자식을 먼저 1단계 부분집합으로 채점하고, 최고 점수의 `CASCADE_RATIO`(0.9)배 이상일 때만 전체 평가합니다(`_score_candidate`). 1단계에서 멈춘 자식은 최고 프로그램이 되지 않습니다. 결과마다 예산 대비 진행 상황 `progress`가 붙고, 예산을 다 썼거나 개선이 멈추면 `stop_suggested`가 붙습니다.
- `status` (`cmd_status`): 최고 세대와 모든 세대의 한 줄 기록을 보여 줍니다(cascade 1단계에서 멈춘 세대는 `stage1_only`). 지시문별로 몇 번 시도했고 몇 번 부모를 이겼는지(`directive_stats`)도 보여 줍니다. 진화가 끝난 뒤 `--held-out` 옵션을 붙이면 `best_program.py`의 미공개 데이터 검증 지표(`held_out_metrics`)를 함께 출력합니다.

**`evolve_watch.py`** (Mode B 백그라운드 실행)
- `start`: `openevolve_output/run_config.yaml`(`config.yaml`에 evolution trace와 도우미 설정을 더한 것)을 만들고 OpenEvolve를 백그라운드로 실행합니다. `--resume`은 마지막 체크포인트에서 이어 가고, `--helper agent`는 호출의 `--helper-share`만큼을 OpenEvolve의 manual 모드로 에이전트에게, `--helper claude`는 Claude API로 보냅니다.
- `watch`: 기다리다가 보고할 일이 생기면 JSON 하나를 내고 끝납니다. `progress`, `leap`(코드는 `leaps/`에 저장), `plateau`, `question`(에이전트의 답을 기다리는 호출), `done` 중 하나이며, 다음에 할 일(`next`)이 함께 나옵니다.
- `answer --task ID --file reply.txt`, `status`, `stop`.

**`evolve_local.py`** (보조 함수)
- `load_evaluator(workspace)`: 작업 폴더에 있는 `evaluator.py`를 불러옵니다.
- `load_archive` / `save_archive`: `archive.json`을 읽고 씁니다.
- `_update_best(workspace, archive)`: 점수가 가장 높은, 유효하고 전체 평가를 받은 세대를 찾아 `best_program.py`로 복사합니다. 점수가 같으면 먼저 나온(보통 더 단순한) 프로그램이 이깁니다.

변경 내역은 [CHANGELOG.md](CHANGELOG.md)를 보세요.


## Architecture Diagram
[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/bakeyeon/alphaevolve-plugin?utm_source=readme&utm_medium=badge)

```mermaid
%% Generated by https://gitdiagram.com/bakeyeon/alphaevolve-plugin
flowchart TD

subgraph group_intake_scaffolding["Intake and scaffolding"]
  node_skill["AlphaEvolve skill<br/>[SKILL.md]"]
  node_task_spec["Task spec parser<br/>[task_spec.py]"]
  node_scaffold["Workspace scaffolder<br/>[scaffold_evolve.py]"]
  node_config_yaml["OpenEvolve config<br/>[config.yaml]"]
end

subgraph group_mode_a_loop["Mode A agent loop"]
  node_evolve_local["Local evolution CLI<br/>[evolve_local.py]"]
  node_archive[("Archive and best<br/>[evolve_local.py]")]
  node_initial_program["Baseline candidate<br/>[initial_program.py]"]
end

subgraph group_mode_b_background["Mode B background run"]
  node_evolve_watch["Background watch runner<br/>[evolve_watch.py]"]
  node_mutation_prompts["Diversified mutation prompts"]
end

subgraph group_evaluation_core["Evaluation and guards"]
  node_evaluator["Candidate evaluator<br/>[evaluator.py]"]
  node_blind_guard["Blind-mode leak guard<br/>[evaluator.py]"]
end

node_user(("Problem owner"))
node_coding_agent(("Coding agent"))
node_openevolve_ext["OpenEvolve engine"]
node_ollama_local["Ollama local model"]
node_claude_api["Claude API helper"]

node_user -->|"describes problem"| node_coding_agent
node_coding_agent -.->|"invokes skill"| node_skill
node_coding_agent -->|"runs commands"| node_evolve_local
node_user -->|"parses prompt"| node_task_spec
node_scaffold -->|"reads spec"| node_task_spec
node_scaffold -->|"writes knobs"| node_evaluator
node_scaffold -->|"writes budget"| node_config_yaml
node_scaffold -->|"creates template"| node_evolve_local
node_scaffold -->|"creates template"| node_evolve_watch
node_scaffold -->|"creates baseline"| node_initial_program
node_scaffold -->|"creates prompts"| node_mutation_prompts
node_evolve_local -->|"calls evaluate"| node_evaluator
node_evolve_local -->|"updates archive"| node_archive
node_evolve_local -->|"returns parents"| node_coding_agent
node_evolve_watch -->|"starts background"| node_openevolve_ext
node_evolve_watch -->|"reads config"| node_config_yaml
node_evolve_watch -->|"reports events"| node_coding_agent
node_evolve_watch -.->|"configures helper"| node_claude_api
node_openevolve_ext -->|"calls evaluate"| node_evaluator
node_openevolve_ext -.->|"uses prompts"| node_mutation_prompts
node_openevolve_ext -.->|"calls local model"| node_ollama_local
node_openevolve_ext -.->|"calls Claude model"| node_claude_api
node_evaluator -->|"runs candidate"| node_initial_program
node_evaluator -->|"applies blind mode"| node_blind_guard

click node_skill "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/SKILL.md"
click node_task_spec "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/task_spec.py"
click node_scaffold "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/scaffold_evolve.py"
click node_config_yaml "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/config.yaml"
click node_evolve_local "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evolve_local.py"
click node_archive "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evolve_local.py"
click node_initial_program "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/initial_program.py"
click node_evolve_watch "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evolve_watch.py"
click node_mutation_prompts "https://github.com/bakeyeon/alphaevolve-plugin/tree/main/skills/alphaevolve/scripts/templates/prompts"
click node_evaluator "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evaluator.py"
click node_blind_guard "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evaluator.py"

classDef toneNeutral fill:#f8fafc,stroke:#334155,stroke-width:1.5px,color:#0f172a
classDef toneBlue fill:#dbeafe,stroke:#2563eb,stroke-width:1.5px,color:#172554
classDef toneAmber fill:#fef3c7,stroke:#d97706,stroke-width:1.5px,color:#78350f
classDef toneMint fill:#dcfce7,stroke:#16a34a,stroke-width:1.5px,color:#14532d
classDef toneRose fill:#ffe4e6,stroke:#e11d48,stroke-width:1.5px,color:#881337
classDef toneIndigo fill:#e0e7ff,stroke:#4f46e5,stroke-width:1.5px,color:#312e81
classDef toneTeal fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#134e4a
class node_skill,node_task_spec,node_scaffold,node_config_yaml toneBlue
class node_evolve_local,node_archive,node_initial_program toneAmber
class node_evolve_watch,node_mutation_prompts,node_claude_api toneMint
class node_evaluator,node_blind_guard toneRose
class node_user,node_coding_agent,node_openevolve_ext,node_ollama_local toneIndigo
```

## 인용 (Citation)

학술 연구나 논문에서 이 플러그인을 사용하셨다면 아래와 같이 인용할 수 있습니다:

```bibtex
@misc{park2026alphaevolveplugin,
  author       = {Park, Kai},
  title        = {{alphaevolve-plugin}: A Lightweight, Local-First {AlphaEvolve}-Style Evolutionary Coding Plugin for Coding Agents},
  year         = {2026},
  howpublished = {\url{https://github.com/bakeyeon/alphaevolve-plugin}},
  note         = {Version 1.8.0}
}
```

진화형 코딩 에이전트 패러다임 자체를 언급하실 때는 원조 AlphaEvolve 논문([Novikov et al., 2025](https://arxiv.org/abs/2506.13131))도 함께 인용해 주세요.

## 감사의 말

- **Google DeepMind의 AlphaEvolve** 논문(*[AlphaEvolve: A coding agent for scientific and algorithmic discovery](https://arxiv.org/abs/2506.13131)*, Novikov et al., 2025; [블로그](https://deepmind.google/blog/alphaevolve-a-gemini-powered-coding-agent-for-designing-advanced-algorithms/), [`alphaevolve_results`](https://github.com/google-deepmind/alphaevolve_results))에서 소개한 진화형 코딩 에이전트 구조에서 영감을 받았습니다.
- Google Cloud의 공식 AlphaEvolve 레퍼런스 및 샘플은 **[`Google-Cloud-AI/alphaevolve-on-googlecloud`](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud)** 레포를 참고하세요.
- 작업 폴더 템플릿(`# EVOLVE-BLOCK`, `evaluator.py`, `config.yaml`)은 Algorithmic SuperIntelligence Labs의 **[OpenEvolve](https://github.com/algorithmicsuperintelligence/openevolve)**와 함께 쓸 수 있도록 설계했습니다.
- **[Google Antigravity](https://antigravity.google)**와 **[Claude Code](https://code.claude.com/docs/en/overview)**에서 쓰도록 만들었습니다.

> *고지: 이 플러그인은 독립적인 커뮤니티 플러그인이며 Google DeepMind와 관련이 없고 Google DeepMind의 보증을 받지 않았습니다. 수익화 계획 없이 누구나 자유롭게 사용할 수 있도록 [MIT 라이선스](LICENSE)로 무료 공개합니다.*
