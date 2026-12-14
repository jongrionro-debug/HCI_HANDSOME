# LUMI 현재 시스템 구현과 실행

현재 시스템의 구현 범위·동작·실행·검증을 설명하는 **유일한 문서 정본**이다. 과거 선택의 이유·승인·대체 관계는 [ADR](adr), 개발 작업 규칙은 [AGENTS.md](../AGENTS.md)에서 관리한다. 다른 설명 문서나 HTML 사본을 함께 유지하지 않는다. 문서 관리 기준은 [ADR 0009](adr/0009-common-context-layout.md)을 따른다. 지난 작업 기록·폐기한 경로의 설명은 Git 이력에서 찾는다.

- [기준과 자료](#기준과-자료)
- [현재 시스템](#현재-시스템)
- [현재 구현과 새 설계의 차이](#현재-구현과-새-설계의-차이)
- [메모리 실행 계약](#메모리-실행-계약)
- [Feature Map](#feature-map)
- [상품과 이미지](#상품과-이미지)
- [로컬 실행](#로컬-실행)
- [B 쇼핑 에이전트 써 보기](#b-쇼핑-에이전트-써-보기)
- [호환 경로](#호환-경로)
- [연구와 평가](#연구와-평가)
- [오프라인 실행과 검증](#오프라인-실행과-검증)
- [다음 작업](#다음-작업)

## 기준과 자료

시스템 이름은 **LUMI**다. **현재 구현 설명은 이 문서**, 시스템·연구 설계의 원문은 **중간보고서**, 설계 변경의 이유와 승인 범위는 **ADR**에서 확인한다. 구현 여부는 연결된 코드와 검증으로 확인하며 미구현 내용을 완료된 동작으로 읽지 않는다. 후속 결정은 보고서 원문에 소급하지 않는다. 현재 연구용 시스템은 [공동 명세](specs/study-systems.md)·[확정 RQ](specs/research-questions.md)·[ADR 0031](adr/0031-pipeline-and-panel-study.md), 과제·설문 운영 결정은 [ADR 0025](adr/0025-rq-and-three-condition-study.md)·[#74](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/74)·[PR #75](https://github.com/jongrionro-debug/HCI_HANDSOME/pull/75)에서 확인한다.

| 자료 | 역할 |
|---|---|
| [Team4_mid-term_report.pdf](sources/Team4_mid-term_report.pdf) | 시스템·연구 설계 원문. 3.2~3.6: 메모리·조회·목표 Map·상품 검색·피드백, 3.7: UI, 2장·4~5장: 원래 RQ·평가(ADR 0025로 대체) |
| [Team4_mid-term_presentation.pdf](sources/Team4_mid-term_presentation.pdf) | 발표용 보조 자료. 보고서와 승인된 결정을 덮어쓰지 않음 |
| [Feature Map JSON](../output/feature-map/park-2025-feature-map.json) | 논문에서 차용한 값·FEA 분류·출처·라이선스와 현재 실행 사전의 기계 판독 정본. 수집 후 확정할 PI value 사전과 구분. [CSV](../output/feature-map/park-2025-feature-map.csv)는 보기용 |
| [ADR 목록](adr/README.md) | 결정 이유·승인·대체 관계. 현재 시스템의 직접 근거는 0006(FEA→PI 가설)·0007(종료 후 동의)·0010(수집 기반 value)·0013(graph 엔진)·0014·0016(PI v2·v3)·0015(기억 warm start)·0017(질문 설계 작업 공간)·0020(질문 루프 v1)·0021(통합 PI map v5.1 실행)·0022(에이전트 1회 호출)·0023(채팅형 화면)·0024(채팅은 대화마다 독립)·0025(RQ·3조건 연구 설계) |

두 PDF는 인계된 원본을 보존한다. 중간보고서는 20쪽·737,007 bytes·SHA-256 `97cdd6791d4aed737d3faae93d46e26ef112d06346ecef34b3a3c3af4b8a69f5`, 발표자료는 14쪽·41,281,335 bytes·SHA-256 `5b708cbef817a999fec1b1ee5ba0c2119ed7d07e9d08164b53146521bf1d2248`다.

[Figma · LUMI.WEB · 298:2](https://www.figma.com/design/LAU2SC2gHCR1jlCh41K7PD/?node-id=298-2)는 화면 배치·조작의 보조 자료다. 이번 정리에서 Figma의 현재 화면은 새로 검증하지 않았다. [남긴 보관 자료](../archive/README.md)는 ADR의 직접 인용 근거·원본 과제·재현 자료에 한정하며 현재 구현 기준으로 사용하지 않는다. 삭제한 설명과 작업 스냅샷은 Git 이력에서 확인한다.

## 현재 시스템

주 실행 경로는 **graph 엔진([ADR 0013](adr/0013-langgraph-intent-loop.md))이 돌리는 로컬 소비자 서비스**다. Python 3.11+, 메모리 SQLite·상품 SQLite·graph 체크포인트 SQLite, 로컬 HTML/CSS/JavaScript로 구성한다. 기본값은 엔진 `graph`(선택 의존성 langgraph), 실행 사전 `lumi-pi-v5.1`([ADR 0021](adr/0021-pi-v5-1-runtime.md)), provider `fake`(외부 호출 없음)다. 패키지·환경변수의 `stylemate_memory`·`STYLEMATE_` 이름은 유지한다.

```text
공통: 성별·품목·상황과 사용자 요청 → 대화·이미지 선택·상품 탐색
B: 일반 LLM → 원문 검색·사진 확인·후보 비교 → 추천·설명
L1/L2: 요구별 원문 보존 → 직접 PI + FEA→PI 잠정 해석
     → PI 표현 범위 확인 → 남은 외형·느낌을 SigLIP으로 보완
     → 필수 조건·확인 선호·추정/미상에 따른 후보 구성 → 추천·설명 ↺ 다음 입력
L2만: 해석 패널의 칩·근거 조회와 수정 → 조용히 저장 → 다음 대화에 반영
공통: 상품별 후보함 저장/삭제는 저장만 수행. 선택 기준 비슷한 옷 탐색과 분리
```

B·L1·L2는 장기 기억과 Beta 선호 점수를 사용하지 않는다. 아래의 메모리/점수 세부 설명은 별도 표시한 기존 호환 경로에만 해당한다.

### 현재 구현과 새 설계의 차이

현재 연구 설계는 [ADR 0031](adr/0031-pipeline-and-panel-study.md)의 `pipeline-panel-1`이다. 다음 경계를 코드와 로컬 합성 검사로 검증한다. 게시 커밋과 CI 결과는 해당 PR에서 확인한다. 실제 모델의 연속 대화 품질과 사용자 효과는 자동 검증과 구분한다.

| 조건 | 현재 구현 |
|---|---|
| B | 일반 LLM의 대화·원문 검색·사진 확인·비교·추천. FEA·PI·SigLIP·이해 패널 없음 |
| L1 | 기존 L2의 FEA·PI·SigLIP 전체 코어. 사용자 요구·가설·근거·미확인 요구 기록과 시각 보완 네 경로. 패널 없음 |
| L2 | L1과 동일한 코어·정책·대화·저장 UI + 조회·편집 패널. 원문 요구/추정/미확인 요구와 근거, 편집의 조용한 저장·다음 대화 반영 |
| 최종 LUMI | 목표는 새 L2와 같은 코어/패널. 조건 없는 legacy 실행의 완전 이관은 별도 작업 |

L1/L2 모두 카탈로그 전 이미지 버전 벡터와 텍스트 인코더가 없으면 시작하지 않는다. 선호 정본은 값·상태·근거·적용 범위이며 Beta 점수를 읽지 않는다. 필수 조건과 명시적 회피를 유지하며 최신 수정과 원문 느낌을 반영하고, 새 후보가 부족하면 안내한다. 저장과 삭제는 선호 추론이나 자동 추천을 일으키지 않는다.

화면은 좌측 후보함·중앙 대화·우측 이해 패널로 분리한다. B/L1에는 우측 해석 내용이 없고 중앙 폭은 L2와 맞춘다. 시스템 답변은 말풍선 안에 짧은 안내와 반영·추정·확인할 점을 정리하며 상세 근거는 접어 제공한다. 기존 대화의 원문도 유지한다.

B·L1·L2의 공통 화면은 현재 추천·과거 추천·후보함 사진 선택→하단 채팅 연결, 현재/과거 상품별 후보함 저장·취소, 선택 기준 비슷한 옷, 후보함 전체 팝업·판매 링크·삭제·다중 상품 질문을 제공한다. 별도 상품 질문/직접 입력 버튼 없이 사진 선택 즉시 채팅창 위에 썸네일을 표시하고, 재클릭/×로 해제한다. 최대 8벌을 중복 없이 함께 선택하며 선택 때 읽던 위치와 초점을 유지한다. 질문 카드 안의 직접 입력은 유지한다. 패널 표시가 이 동작의 분기 조건이 되지 않는다. 기준 사진은 한 전송에만 적용하고 대화 맥락은 유지한다. 해석에는 고정 원문 근거 ID와 부분 실패 복구를 사용한다. 소매·몸판·물성 요구는 분리하며 확인할 수 없는 내용은 미확인으로 남긴다. 공통 근거는 묶음 위에서 한 번 설명한다.

같은 방향으로 더 보기는 질문·선호 갱신 없이 검색 순서를 이어 미노출 후보 최대 4벌을 보여준다. L1/L2는 같은 적합도의 기존 검색 순서를 유지하고 B는 기존 원문 검색 문구·필터·요약을 유지하며 LLM이 사진을 비교한다. 후보 부족 시 조건을 넓히거나 재노출하지 않고 남은 수와 소진을 설명한다. 질문 건너뛰기와 저장은 검색을 바꾸지 않으며, 실제 조건 수정은 새 검색으로 반영한다.

추천 답변은 비교 기준·반영한 내용·고른 이유 세 항목을 짧게 제공한다. 내부 검증 용어와 별도 확인할 점 칸을 없애며, 맞추지 못한 요청은 반영했다고 단정하지 않는다. 자세히에는 원문 요청만 간결하게 표시한다. 고른 이유에는 후보의 구체적인 특징만 남기며 사진 참고·추정 같은 반복 문장과 근거 없는 일반 설명은 생략한다. 미확인 선호의 내부 상태는 유지한다. 표면·소재 같은 구체적 요구의 사진 연관성을 다른 축의 선호로 추론하지 않도록 범위를 제한하며, 기존 잘못된 미확인 가설과 광택 회피 방향을 보정한다.

공통 상품 요청은 행동과 대상을 구분하며, 설명·비교·후보함 분석은 새 추천 없이 답한다. 하단 입력에도 초기 목적·유효 조건·최근 사진 행동·상품 초점을 함께 제공한다. L1/L2는 명시적 회피를 보존하고, 정도 요구에 실제 상품 비교를 사용하며 정보 부족은 미확인으로 남긴다. 상세 계약은 [P01 대화·상품 연결과 추천 계약](specs/study-systems.md#p01-대화상품-연결과-추천-계약)을 따른다. 작은 디테일과 실제 모델의 의미 품질은 자동 검사만으로 보장하지 않는다.

L2와 최종 LUMI의 이해 패널은 [panel.py](../src/stylemate_memory/graph/panel.py)가 공통 선호 상태에서 만든다. **원하는 것 → 피하고 싶은 것**을 붙여 배치하고, 실제 추정만 그 아래 **확인할 취향**에 둔다. 종류·스타일·외형 등은 그룹 안의 작은 속성 행으로 표시하며 고정 최소 높이와 개별 박스 여백을 두지 않는다. 더보기·유사 상품 보기 같은 탐색 요청과 의류 특성이 없는 미해석 발화는 의류 선호로 표시하지 않는다. 원문과 처리 이력은 보존하며, 비침·착용감이나 소매 길이처럼 실제 의류에 대한 미확인 조건은 유지한다. 속성으로 분류되지 않은 `Other` 항목은 패널에서 제외한다. 확인 제안은 사용자 말·사진에 근거한 단일 해석만 최대 1개 표시한다. 상황에서 나온 추정, 같은 축의 여러 대안, 대화에서 이미 묻고 있는 축은 확인 제안에서 제외하며 내부 가설을 자동 확정하지 않는다.

각 칩에서 **꼭 스위치·직접 수정·× 삭제**를 조작한다. 수정은 해당 칩 안의 선택지/입력란으로 제공하고 별도 상세 화면은 열지 않는다. 추정에는 확인 버튼을 제공한다. 편집은 검증 후 선호 상태에 조용히 저장하며 현재 채팅·추천 카드는 유지한다. **이 조건으로 다시 찾기** 버튼은 패널 하단에 항상 보이며 조건을 바꾸지 않아도 누를 수 있다. 인라인 수정 중 누르면 입력값을 먼저 저장하고 다시 찾는다. 조건 목록만 안쪽에서 스크롤하고 버튼은 화면에 남는다. 사용자가 누를 때 새 추천을 만든다. 다음 일반 대화/검색에서도 저장한 조건을 사용한다. 적용 대기 표시는 요청 상태에 저장하며 실제 검색이 끝나면 해제한다. `LUMI_APP=on`에서도 편집 뒤 자동 재추천하지 않는다. B/L1의 패널 명령은 서버에서 거부한다. 이전 연구 설계와 편집 계약은 [study-systems](specs/study-systems.md)·[ADR 0032](adr/0032-silent-panel-edits.md)에 남아 있다.

최종 LUMI 시작 화면·자유 대화는 graph/chat 실행에 `LUMI_APP=on`을 추가해 켠다. 별도 조건 설정이 없으면 **L2로 시작**하며 구조화 추천·시각 코어·편집 패널을 쓰고 장기 기억은 사용하지 않는다. 명시한 서버/요청 조건은 유지한다. 데이터·모델·SigLIP 준비는 [최신 DB 연결](specs/catalog-setup.md)을 따른다. 실제 모델 품질과 참가자 효과는 합성 브라우저 검사만으로 보장하지 않는다.

최종 앱에서 사용자가 큰 품목을 바꾸면(예: 재킷 → 니트), [ADR 0036](adr/0036-explicit-category-continuation.md)에 따라 새 품목의 요청으로 연결한다. 같은 사용자의 활성 색·톤·스타일·패턴·예산과 분위기 요구만 이어받고, 종류·핏·기장·소재·질감·사진 추정은 옮기지 않는다. 니트 재질의 재킷처럼 품목과 소재가 겹치면 대화 분류로 구분한다. 이전 대화와 후보함은 보존하며 새 대화의 바로가기로 다시 볼 수 있다. 일반 **새 대화**는 계속 독립적으로 시작한다. 이해 패널은 긴 복합 표현을 의미 없는 단어로 줄이지 않으며, 비침 등 명시적 물성 요구는 상품 확인이 필요한 상태로 표시한다. 미확인 물성 요구를 상품이 충족했다고 단정하는 자연어 문장은 기존 재작성·대체 응답 경로로 보낸다. 부정 대상이 이미 부정됐거나 디테일의 크기를 존재 여부로 바꾼 모델 제안은 재검증하며, 장기 기억과 대기시간 정책은 유지한다.

여러 사람이 한 서버를 쓸 때는 `LUMI_MULTI_USER=on`을 더한다. 첫 화면에서 이름을 묻고 브라우저에 기억하며, 요청마다 `X-Lumi-User` 헤더로 보낸다. 서버는 이름마다 `ConsumerService`와 대화 DB(`<STYLEMATE_DB 폴더>/users/<이름 해시>.sqlite3`, graph 체크포인트 포함)를 따로 두고, 상품 DB·이미지·SigLIP 벡터는 함께 쓴다. 이름은 로그인이 아니라 구분용 표시이며 같은 이름이면 같은 대화를 이어 본다. `LUMI_USER_IDLE`초(기본 1800) 동안 쓰지 않은 사람의 서비스는 닫고(파일 유지), 동시에 `LUMI_MAX_USERS`명(기본 20)까지 연다. 끄면 이전처럼 고정 사용자 한 명이다. `--lan`(같은 Wi-Fi 휴대폰, 기기 쿠키별 분리)을 함께 주면 `--lan` 방식이 우선한다.

첫 응답에서는 품목이 명확한 직접 검색(예: “여성 니트 추천해줘”)을 별도 대화 분류 모델 호출 없이 추천 경로로 보낸다. 코디·비교·관리 조언과 여러 품목을 함께 언급하는 질문은 분류 경로를 유지한다. 상품 캐시는 요청 품목만 PI Map을 읽으며, 결과 문장이 준비되면 후속 자연어 답변 모델을 기다리는 동안에도 먼저 표시한다. 미확인 조건에 대한 반복 안내(“원하신 정도까지 맞추지는 못했어요”)는 새 응답에서 만들지 않고, 과거 대화에서도 표시하지 않는다. 내부 미확인 상태는 유지한다. 실제 응답 시간은 네트워크·모델 호출·SigLIP 최초 로딩에 따라 달라지므로 모델 호출 생략과 실제 지연 단축 수치를 구분한다.

정본 계약은 [study-systems.md](specs/study-systems.md), 교차 점검은 [agent-scenario.md](specs/agent-scenario.md)다. 패널 회귀는 [test_understanding_panel.py](../tests/test_understanding_panel.py), 세 조건 공통 화면과 패널·모바일은 [check_chat_browser.mjs](../tests/check_chat_browser.mjs)·최종 앱 모드 [check_lumi_panel_browser.mjs](../tests/check_lumi_panel_browser.mjs)로 검증한다. [품목 전환 검사](../tests/check_lumi_switch_browser.mjs)는 `LUMI_BROWSER_LAN_HOST`에 현재 컴퓨터의 사설 IP를 지정하면 실제 LAN HTTP 주소로 같은 흐름을 검사한다. LAN HTTP에서 `crypto.randomUUID`를 사용할 수 없어도 `crypto.getRandomValues`로 UUID v4 명령 ID를 생성하며, 화면 너비 검사와 별도로 첫 검색·후보함 저장·후속 요청까지 확인한다.

### 구현 상태

다음 표와 메모리·점수 상세는 조건 없는 기존 호환 경로다. 연구 조건의 현재 동작은 위 조건표와 [공동 명세](specs/study-systems.md)를 따른다.

| 경계 | 현재 코드·동작 | 남은 범위 |
|---|---|---|
| 글 해석 | 실제 provider: [graph/agent.py](../src/stylemate_memory/graph/agent.py) 에이전트 1회 호출([ADR 0022](adr/0022-agent-single-call.md)) — `update_pi`·`add_impression`·`add_visual_condition`·`ask_question`·`critique`를 tool별로 확인, 답 전체 실패 시 1회 재시도. fake: [graph/parse.py](../src/stylemate_memory/graph/parse.py)(parse_turn v2). 둘 다 [model_io.py](../src/stylemate_memory/model_io.py)·[llm.py](../src/stylemate_memory/llm.py)의 인용·출처 alias 검사, 실패 시 pending 재처리 | 실제 DeepSeek의 tool 출력 품질·거절률·응답 시간, 시각 조건 VLM 판정 |
| 의도·가설·그리드 | [graph/](../src/stylemate_memory/graph/): [engine.py](../src/stylemate_memory/graph/engine.py) 턴 루프(parse_turn → 의도 갱신 → 가설 → route → 그리드 → interrupt), [scoring.py](../src/stylemate_memory/graph/scoring.py) 값별 Beta 점수·대비 귀속, [grid.py](../src/stylemate_memory/graph/grid.py) hard 필터·8장 구성, [hypotheses.py](../src/stylemate_memory/graph/hypotheses.py), 상황 사전 [situation-dictionary-v1.json](../src/stylemate_memory/resources/situation-dictionary-v1.json) | 실제 카탈로그의 대조 칸 구성률·수렴 판정. PI v3 점수(상대 조정 목표)·CIEDE2000 색 유사도·`price_krw` 예산은 반영됨 |
| 질문 루프 | [graph/questions.py](../src/stylemate_memory/graph/questions.py) v1([ADR 0020](adr/0020-question-loop-v1.md)): 반응형·선제형 후보 → 허용 방식 → 규칙(+실제 모델이면 LLM) 방식 선택 → 질문 → 강도 단계 반영, 결정 로그. 방식 6개와 비교 제안, 기본 on | 품목별 축 중요도 생성, 실제 DeepSeek 방식 선택 품질, 글 답 보강([#41](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/41)) |
| 기억 warm start·종료 요약 | [graph/memory.py](../src/stylemate_memory/graph/memory.py)([ADR 0015](adr/0015-top-memory-warm-start.md)): 기억을 Beta 사전값으로, 새로움 칸, 취향 변화 질문, 제안 문장 → 기존 확인·동의 계약, LLM 프로필 다시 쓰기 | ADR 0015 결정 8의 수치·새로움 칸 비율·프로필 말투(써 보고 정함) |
| 메모리 저장 | [store.py](../src/stylemate_memory/store.py)·[store_v1.py](../src/stylemate_memory/store_v1.py)·[store_feedback.py](../src/stylemate_memory/store_feedback.py)·[store_cleanup.py](../src/stylemate_memory/store_cleanup.py): 근거·문장·선택적 binding, 확인·동의·교체·철회·삭제 | 실제 사용자 DB 이관·운영 자료 검증 |
| 조회·목표 | [retrieval.py](../src/stylemate_memory/retrieval.py)·[inference.py](../src/stylemate_memory/inference.py): 유효성/대상/요청 필터, 구조+키워드 검색, PI/FEA 목표·최신성 검사 | 실제 의미 검색 모델 선정·관련성 평가 |
| 상품 | [catalog.py](../src/stylemate_memory/catalog.py)·[catalog_mapping.py](../src/stylemate_memory/catalog_mapping.py): 가져오기·PI Map·provenance | 모델 보완값 사람 검수, 원격 3,600개의 로컬 반영 |
| 서비스·UI | [app.py](../src/stylemate_memory/app.py)의 `ConsumerService`, [consumer.py](../src/stylemate_memory/consumer.py)·[consumer.js](../src/stylemate_memory/consumer.js)·[consumer-http.js](../src/stylemate_memory/consumer-http.js), [graph/service.py](../src/stylemate_memory/graph/service.py): 온보딩·그리드·이해 칩·후보함·종료·별도 장기 동의·삭제 | 공개 인증/배포, 실제 참가자 사용성·기기 검증 |

온보딩("한마디로 알려 주기")은 엔진과 무관하게 기존 흐름(내용 확인·이후 활용 동의 분리)을 쓴다. 쇼핑 요청만 graph 엔진이 처리한다.

### 흐름과 화면

시작 화면에서 성별(전체·남성·여성, 원본 `gender`로 필터, 값 없는 상품은 전체에서만)과 상황 칩을 고른다. "나의 상황" 원문은 그대로 상황이 되고, 과거에 저장한 자유 상황이 있으면 LLM이 비슷한 하나를 골라 "비슷한 상황"으로 연결한다(끌 수 있음). 동의한 장기 기억 중 상황이 맞는 상황별 선호와 평소 취향이 PI 값별 Beta 사전값(세기 2.0)으로 들어간다. 같은 축은 상황별 기억이 우선하고 평소 취향은 남는 축(예: 색)에만 적용한다. 기억을 적용한 그리드에는 기억 없이 고른 "새로움" 칸 2장(흐림 때 1장)이 있다. 새로움 칸을 두 턴 고르거나 "평소랑 다르게"를 적으면 "이번엔 새로운 스타일로 볼까요?"를 한 번 묻고, 예면 기억을 흐리게(0.3배) 반영한다. 기억 값이 대조에서 두 턴 반대로 갱신되면 "취향이 바뀌었나요?"를 묻고 예면 이번 요청에서 그 기억을 끈다. "상품 선택 없이 종료"·"탐색 종료"는 요청을 닫기 전에 제안 문장(말한 선호 → 이유 있는 거절 → 이해 칩 → 최종 상품, 최대 3개)을 보이고, 고른 문장만 단기 생성 → 종료 → 내용·binding 확인 → 이후 활용 동의 순서로 기존 표시·이벤트 계약을 거쳐 장기 기억이 된다. 이미지 근거 문장은 한 비교 회차의 선택 근거만 연결한다. 저장 뒤 LLM이 동의한 기억 전체를 짧게 다시 쓰고, 바뀐 문장만 [바꾸기][그대로]로 받는다. 바꾸면 `replace`로 새 장기 기억을 만들고 원래 기억은 `superseded`로 남는다. 제안·프로필 초안은 graph 체크포인트 DB(`lumi_summaries`)에 두고 요청 삭제 때 지운다. 상단 "평소 취향"은 동의한 장기 기억 목록 페이지를 열고, "한마디로 알려 주기"로 기존 온보딩(내용 확인·이후 활용 동의 분리)에 들어간다. 목록에서 끄기·지우기는 아직 없다.

화면과 보조 기능은 다음과 같다. 저장 계약(`apply_batch`, 확인·동의 분리, 표시·이벤트 증거)은 legacy 흐름과 같다.

- 후보함(F8·U6): 요청 동안 새로 고른 상품을 모두 모은다(최대 24). "후보함에서 고르기"는 최근 8개를 일반 후보 집합으로 다시 표시하고, 최종 결정은 그 화면에서만 받는다(`select_final`은 후보함 상품만 허용). 후보함 빼기는 값 점수를 바꾸지 않는다.
- 진행·기억·근거(F9·F10·F11): `graph_view`가 후보함 수·수렴·"이제 후보함에서 골라도 돼요" 조건(수렴, 또는 후보함 3개 이상과 이해 칩 2개 이상), 첫 grid의 기억 안내(적용 문장·출처 상황), 칩별 근거(고른 장 수 중 그 값을 가진 장 수)를 낸다.
- 모델 보조(F1·F2·F4): 고른 상품이 가설 밖 축의 값을 공유하면(고른 장의 60% 이상, 최소 2장) 직전 호출 3턴 뒤 가설을 다시 만든다. 빈 결과·실패는 기존 가설을 유지한다. 종료 요약 문장은 모델이 다듬되 모든 값 이름과 거절 표현이 남은 문장만 받고, 아니면 규칙 문장을 쓴다(저장 binding은 항상 규칙 제안). 값 귀속이 안 될 때 모델이 질문 1개·선택지 2~3개(실제로 다른 축만)를 쓰고, 실패하면 축 칩 최대 3개로 묻는다. fake provider에서는 셋 다 기존 동작이다.
- 꼭 필요한 FEA(F5): hard FEA 요구에서 나온 가설 값에 Beta 사전값 2.0을 더한다. hard 필터는 아니다.
- 프로필 다시 쓰기(F3): `STYLEMATE_PROFILE_REWRITE=off`로 끌 수 있다. 기본은 켜짐이며, user study에서 끌지는 팀 합의·ADR 대상이다.
- grid 화면(U1~U7·U9, `STYLEMATE_UI=grid`): 값은 한국어 라벨(`graph/labels.py`, 표시 전용)로 보인다. 오른쪽 패널·카드별 좋았던 점·가설 표시를 없애고, 이해 칩은 제목 줄(누르면 고정, ×는 빼기, 새 칩에 "새로"·근거 한 줄), 질문은 grid 위 배너 한 줄, 입력은 "말로 덧붙이기"를 누를 때만 연다. 종료 요약은 문장별 [평소에도]/[OO할 때만] 두 버튼이고 누르지 않은 문장은 저장하지 않는다. 다음 grid를 고르는 동안 이전 grid를 흐리게 남긴다. 평소 취향 페이지는 상황별로 묶어 보인다(끄기·지우기는 아직 없음). 디자인은 개선안의 흑백·각진 모서리·입체 버튼 값을 쓰고 웹폰트는 요청하지 않는다.
- 미반영: F6(VLM), F7(수치 확정), F12·U8(이미지 온보딩)과 평소 취향 끄기·지우기. 화면 확인은 `tests/check_graph_browser.mjs`(합성)와 실제 상의 1,098개·fake provider 수동 캡처까지이며, 실제 DeepSeek 응답의 질문·요약 문장 품질은 확인하지 않았다.

### 채팅형 화면

`STYLEMATE_UI=chat`(기본)이면 쇼핑 요청을 채팅형으로 보인다([consumer-chat.js](../src/stylemate_memory/consumer-chat.js)·[consumer-chat.css](../src/stylemate_memory/consumer-chat.css), 시안은 팀 디자인 캔버스). 서버 응답(`graph_view`)과 액션은 grid 화면과 같고, 화면만 다르다.

- **시작**: 성별(전체·여성·남성)과 품목(상의·하의·아우터·스커트, 남성이면 스커트 숨김)만 고른다. 그러면 대화가 열리고 LUMI가 "어떤 자리에서 입으실 건가요?"라고 묻는다. 이때는 요청을 만들지 않고 아무것도 추천하지 않는다. 사용자가 상황(과 원하는 느낌)을 보내면 그 글이 `start_request`의 첫 글이 되어 요청이 시작되고, 에이전트(fake면 parse)가 상황·조건으로 읽은 뒤 첫 추천이나 질문을 낸다. 상황 예시 칩은 누르면 바로 보낸다. 말한 상황은 이해 칩 맨 위에 보인다.
- **대화**: `graph_view.chat`이 요청의 말풍선 기록(사용자 글·질문 답·담은 옷, LUMI 결과 문장·추천·질문)이다. graph 체크포인트에 있고 요청을 지우면 함께 지운다. 답한 질문은 답한 상태로 고정되어 남는다. 질문 4개 방식(단어 해석 사진·사진 칩·글 칩·공통점 칩, [#52](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/52))과 비교 결과(후보함, Phase 5 전에는 확인된 속성 한 줄)가 말풍선 안에 있고, 입력창은 항상 열려 있다(Enter 보내기).
- **추천 4장**: 질문하지 않는 턴은 4장이고 서버가 4장만 발행한다. 고르지 않은 카드는 귀속에서 L−1과 자동 제외 연속 횟수에 들어가므로, 화면에 안 보인 카드를 발행하지 않는다. 이미 고른 상품은 다시 보이지 않고 후보함에 있다. 카드를 눌러 체크한 뒤 [N벌 담고 더 보기] 또는 글 보내기로 한 번에 반영한다(기존 `grid_feedback`).
- **오른쪽 패널(모바일은 서랍)**: 이해 칩 — 말한 값(`said`, 검정·× 풀기), 고정(검정)·확인(실선)·고른 사진에서 오른 값, 가설(점선 "?", 누르면 확인 L3·× 가설에서만 빼기), 시각 조건(사진 확인 전) — 과 후보함·[후보 비교하기].
- **"이것보다 ~"는 말로**: 채팅에는 기준 상품 조정 질문이 없다([#52](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/52)). "이것보다 조금 더 밝게"처럼 입력창에 쓰면 화면의 상품을 기준으로 같은 이동(critique)이 반영된다. 기준 상품 고르기(`set_base`)는 grid 화면에만 남는다.
- **대화마다 독립([ADR 0024](adr/0024-chat-single-session.md))**: 채팅 대화는 장기 기억을 읽지도 저장하지도 않는다(평소 취향 메뉴·기억 칩·새로움 칸·"평소와 다르게" 질문 없음). [마치기]는 결정한 옷·후보함·이해한 것을 정리한 시트를 보이고, 누르면 대화를 닫는다(저장·동의·모델 호출 없음). 아래 기억 warm start·종료 요약 설명은 grid 화면 기준이다.
- **질문 간격(채팅)**: 상황을 보낸 직후 첫 화면은 추천부터 보이고 선제형 질문은 없다(사용자 말에서 나온 단어 정렬 같은 반응형은 예외). 질문 바로 다음 화면은 반응형 질문을 포함해 항상 추천이다(연속 질문 없음). 단어 해석은 한 축에 한 번만 묻는다. 선제형 질문 뒤에는 추천 화면이 최소 한 번 온다(연달아 묻지 않음). 축 순위 점수가 0.3 미만이면 묻지 않는다(사용자가 말한 축은 예외). 에이전트도 사용자가 충분히 말한 턴에는 선제형 질문을 건너뛴다. 수치는 `가정`이며 grid 화면은 질문 설계 v1(3-mapping) 그대로다.
- **이해한 것 패널**: 상황 한 줄 + `꼭`·`좋아하는 것`(칩을 끌거나 눌러 서로 옮김)·`맞는지 확인`(속성 탭을 눌러 추정 값을 확인·빼기). 패널에서 고친 조건은 카드 아래 [바뀐 조건으로 보기]를 누를 때 반영된다(카드가 없을 때만 패널에 같은 버튼). 후보함은 최근 4벌만 펼치고 [이전에 담은 N벌 더 보기]로 연다. [후보 비교하기]도 최근 4벌이다. 출처는 칩 툴팁, 사진에서 오른 값은 최근 4개만.
- **담지 않고 비슷한 옷 보기**: 카드를 체크하면 카드 아래 두 번째 버튼이 [다른 방향으로 보기]에서 [담지 않고 비슷한 옷 보기]로 바뀐다. 누르면 체크한 옷들이 내 말풍선에 붙고(후보함에 넣지 않고 점수도 바꾸지 않음), 다음 4장은 그 옷들 중 가장 가까운 것과 겹치는 값·주색, SigLIP2 벡터가 있으면 이미지 중심과의 유사도 순으로 고른다(하드 조건 안, 그 턴은 질문 없음, `grid_feedback.similar`에 후보 ID 목록).
- **이미지 판단(Phase 4, [ADR 0026](adr/0026-siglip2-vision.md))**: `STYLEMATE_IMAGE_EMBEDDINGS`에 SigLIP2(`google/siglip2-so400m-patch16-256`) 이미지 벡터 파일이 있으면 채팅 순위에 이미지 유사도(비슷한 옷 기준·후보함 최근 4벌 중심)를 더하고, 시각 조건("큰 로고 없는")을 상품마다 예/아니오/불확실로 판정해 꼭이면 빼고 원함이면 감점한다. 공통 값이 없는 두 벌 이상을 고르면 사진에 가까운 스타일을 패널 "맞는지 확인"에 가설로 올린다(질문 없음). 이전 카탈로그(`lumi-pi-v5.1`, 10,202개)용 파일은 GitHub Release [`embeddings-siglip2-v2`](https://github.com/jongrionro-debug/HCI_HANDSOME/releases/tag/embeddings-siglip2-v2)에 있다(9,202개용 v1은 [`embeddings-siglip2-v1`](https://github.com/jongrionro-debug/HCI_HANDSOME/releases/tag/embeddings-siglip2-v1)). 깃 기록에는 넣지 않으며, 받는 법과 sha256은 Release 설명에 있다(`gh release download embeddings-siglip2-v2 -p siglip2-so400m-256.npz -D <저장소 밖 경로>`). 현재 17,438개 카탈로그에는 [새 준비 절차](specs/catalog-setup.md#3-l1l2용-siglip-이미지-벡터-준비)를 쓴다. `--reuse`는 이미지 SHA-256과 모델이 같은 벡터만 재사용하며, 구형 캐시는 원래 카탈로그의 해시/버전 증명이 필요하다. 시각 보완 없는 실행은 기존 호환 경로에만 해당하며, 연구 L1/L2는 전수 준비가 없으면 중단한다.
- **느낌 층(제안, [ADR 0027](adr/0027-vibe-layer.md))**: 실험 조건이 없는 일반 LUMI에서 이미지 벡터가 있으면, 말한 느낌("포근한", 에이전트의 영어 묘사 `en`)과 담은 사진을 품목 풀 안에서 표준화한 하나의 느낌 점수로 합쳐 ADR 0026의 후보함 항 대신 더한다. 말 비중은 k/(k+담은 수)로 줄고, 색만 다른 같은 옷이 수렴 칸을 채우지 않게 하며, [다른 방향으로 보기]의 카드는 기록만 하고 기본으로는 반영하지 않는다(시뮬레이션 근거는 ADR 0027). 이해 패널의 "느낌" 칸에 말한 느낌(×)·말/사진 비율·무드 단어·가까운 사진·[느낌 지우기]를 보인다. PI 값으로 번역하지 않는다. B·L1·L2와 `STYLEMATE_VIBE=off`에서는 ADR 0026 그대로다.
- **카드 근거·브랜드**: 카드마다 브랜드와 근거 한 줄이 보인다. 근거는 출처가 분명한 것만 쓴다: 말씀하신 값("말씀하신 스웨터·니트") > 단어 해석("‘깔끔한’ → 미니멀") > "이것보다 ~"로 실제 그 방향인 옷("‘좀 더 어두운 색감’ 반영") > 질문에서 확인한 값("확인하신 네이비") > 담은 옷 2벌 이상이 공유한 값("고르신 옷에 많던 네이비") > 체크한 옷과 비슷함 > 느낌 점수(ADR 0027: "‘포근한’ 느낌" / "고르신 옷들과 느낌이 비슷해요"). 점수만 오른 값은 근거로 쓰지 않는다. 가격은 카드에 넣지 않는다.
- **말한 값의 세기**: 채팅에서 말로 이름 붙인 값(종류 포함)은 `좋아하는 것`(가중 2의 선호)이고, "꼭·만·무조건·반드시·절대·빼고·말고"가 있을 때만 `꼭`(하드 필터)이다. 패널에서 끌어 옮길 수 있다.
- **카드 아래 버튼**: [같은 방향으로 더 보기] (이해한 것은 그대로, 새 옷)·[다른 방향으로 보기] (이번 옷은 다 별로, 탐색을 넓힘). 옷을 담으면 첫 버튼이 [N벌 담고 더 보기]가 된다. 채팅에서는 [후보를 모았어요] 비교 제안을 내지 않는다(후보함은 사용자가 연다).
- **질문 카드**: 모든 질문에 [직접 입력] 칩이 있어 카드 안에서 자기 말로 답한다. 시작 화면의 상황 예시 칩은 누르면 바로 보낸다. 채팅의 선택형 질문은 모두 여러 개 고른 뒤 [확인]으로 보낸다(글 칩·사진 칩·단어 해석·공통점, 핏·기장 같은 순서 축 포함). 글 칩 하나면 고정(L4), 둘 이상이면 각각 확인(L3)이라 서로 AND 필터가 되지 않는다. 사진 칩은 하나여도 확인(L3)이다. 채팅은 사진 여러 장 비교(`select_images`)와 기준 상품 조정(`relative_adjust`)을 내지 않는다. 앞의 것은 사진 칩과 하는 일이 같고, 뒤의 것은 입력창의 "이것보다 ~"와 같다([#52](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/52), [questions.py](../src/stylemate_memory/graph/questions.py) `CHAT_DROPPED`).
- **돌아가기·고치기**: 내 말풍선에 마우스를 올리면 [고치기]·[여기로 돌아가기]가 보인다. 그 뒤 대화는 지워지고 그때의 카드·질문이 다시 열린다(ADR 0023 결정 10). 첫 상황 글과 결정 뒤에는 없다.
- **한 화면에 하나·답은 질문 바로 아래**: 질문이 열려 있으면 그 턴의 추천 카드는 가려 두고 질문만 보인다. 건너뛰기·모르겠어요처럼 새 추천이 없는 답이면 기다리던 카드가 내 답 말풍선 **아래로** 옮겨 열린다(문장은 원래 자리). 채팅에서는 옷을 담은 뒤 "어떤 점이 좋았어요?"를 묻지 않고(모델 호출 없음), 두 벌 이상 담은 옷에 공통점이 있을 때만 공통점 칩을 한 번 눌러 고른다([꼭]/[있으면 좋아요] 선택 없음). 공통점 칩에는 [건너뛰기]만 있다.
- **반복 없음**: 채팅에서는 이번 요청에 이미 보여 준 상품·후보함 상품을 다시 추천하지 않는다(`seen_products`). 남은 상품이 모자랄 때만 오래전에 본 것부터 다시 쓴다. grid 화면은 기존 규칙 그대로다.
- **최종 결정**: 추천 카드·후보함·비교 결과의 [이걸로 결정할게요] → 확인 시트 → 결정한 옷 말풍선(사진·브랜드·가격·확인된 속성·29CM 링크, `graph_view.final`). 채팅에서는 지금 보이는 추천 카드도 최종 결정할 수 있다(grid는 후보함 비교에서만).
- **화면**: 상단 바는 고정이고 대화와 오른쪽 패널은 각자 스크롤한다. 글을 보내면 내 말이 위에 오도록 스크롤해 다음 질문까지 한 화면에 보인다. 답을 기다리는 동안 스켈레톤이 보이고, 상태가 그대로면 다시 그리지 않는다. 색은 팀 로고([brand/lumi-logo.png](../src/stylemate_memory/brand/lumi-logo.png))의 미드나잇 네이비·크롬·전기 파랑이다.
- **이미지 캐릭터**: 최종 L2 앱의 첫 화면·답변·처리 중 표시는 사용자 시트에서 준비한 기본/웃는 투명 PNG를 사용한다([설계](specs/lumi-character.md), [제어](../src/stylemate_memory/consumer-character.js)). 실제 카드 도착·질문·저장 성공에 짧게 반응하며, 패널 편집/후보 저장은 검색과 구분한다. 과거 답변은 정지하며 화면 밖·숨긴 탭·동작 줄이기에서는 재생을 멈춘다. 이미지 요청 실패에는 내장 정지 PNG를 사용한다. 장기 기억·새 모델 호출·실시간 3D는 추가하지 않았다.
- 글꼴은 패키지에 넣은 Pretendard(SIL OFL 1.1, [fonts/](../src/stylemate_memory/fonts/))이고 외부 웹폰트 요청은 없다.

### 질문 루프

[질문 설계 작업 공간](../research/question-design/README.md)의 세 파트 결정 문서 v1을 [questions.py](../src/stylemate_memory/graph/questions.py)가 구현한다([ADR 0020](adr/0020-question-loop-v1.md)). 기본으로 켜져 있고 `STYLEMATE_QUESTION_LOOP=off`면 그리드만 쓴다.

- **방식**: 이미지 여러 장(`select_images`, 한 Type 안에서 그 축만 다른 2~4장, 2장이면 대조), 사진 붙은 선택지(`photo_chips`, Type이 정해지기 전·용어 모름 뒤), 단어 정렬(`explain_images`, 사용자가 쓴 말의 가설 값이 한 축에 2개 이상), 공통점 칩(`reason_chips`, 2장 이상 골라 공통 값 2개 이상), 기준 이미지 조정(`relative_adjust`, v3 점수 ±0.5/±1.0), 자연어 질문(`text_options`)과 비교 제안(`propose_compare`). 채팅은 이 중 단어 정렬·사진 붙은 선택지·자연어 질문·공통점 칩 4개만 쓴다([#52](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/52)). grid 화면은 모두 쓴다.
- **언제**: 행동 직후의 반응형 질문이 먼저이고 간격 규칙이 없다. 선제형은 축 순위(중요도 × 분할력 × 불확실성) 1위를 묻고, 답 없이 넘긴 질문 뒤 2턴 쉬며 요청당 4개까지다. 후보함 2개 이상에서 남은 축이 1개 이하이거나 4턴이 지나거나 "보여 줘"면 비교를 제안한다. 한 화면에 질문은 하나이고, 이미지 질문은 8장 그리드를 대신한다.
- **반영**: 2-feedback의 강도 단계를 따른다. 글 선택지·단일 사진 선택은 고정(L4), 다중 사진 선택·단어 정렬은 확인(L3, 실선 이해 칩), 공통점 칩은 꼭(L4)/있으면 좋아요(L2), 이미지 여러 장은 물은 축만 L1/L−1이다. 모르겠음·건너뛰기·방식 바꾸기·다 별로는 값을 바꾸지 않고 다음 질문에만 영향을 준다. 질문이 열려 있을 때 글을 보내면 질문이 닫히고 글은 parse_turn이 해석한다.
- **선택 주체**: fake provider는 규칙만 쓴다. 실제 모델이면 글이 있는 턴은 에이전트의 `ask_question`이, 글이 없는 턴은 방식 선택 LLM(후보·방식이 2개 이상일 때만)이 허용 목록 안에서 고른다. 목록 밖이거나 근거 신호가 사실과 다르면 규칙 결정을 쓰고, 에이전트가 고른 후보가 글 반영 뒤 목록에 없으면 `stale_candidate`로 규칙 결정을 쓴다([ADR 0022](adr/0022-agent-single-call.md)). 규칙 결정은 항상 그림자로 결정 로그(`question_log`)에 남는다. 모델 호출마다 종류·응답 시간·성공 여부(`llm_call`)도 같은 로그에 남는다. 답은 기억을 만들지 않는다.
- **결과 문장**: critique 결과("톤만 더 밝은 카디건을 찾았어요" / "그 방향으로는 더 없어요"), 인상 반영("'깔끔한' 느낌으로 골라 봤어요."), 확인 못 한 시각 조건("큰 로고 여부는 아직 사진으로 확인하지 못했어요.")은 코드 템플릿이고 `graph_view.notices`로 나간다. 시각 조건은 `graph_view.visual_conditions`의 칩이며 VLM 판정 전에는 상품을 거르지 않는다.

## 메모리 실행 계약

### 장단기 메모리 핵심 설계안

현재 구현에서 장단기는 **적용·활용 범위**, 취향·요구·상황은 **기억의 내용 종류**다. 기억의 정본은 최소 자연어 문장과 근거·대상·조건·확인/동의 상태다. PI/FEA 매핑은 선택 사항이므로 사전 밖 표현도 `bindings=[]`인 기억으로 보존할 수 있다. 요약·반복 선택·목표 생성은 장기 활용 권한을 만들지 않는다.

| 저장 객체 | 역할 |
|---|---|
| `Evidence`·`Feedback`·`InterpretationState` | 실제 발화/선택의 최소 근거, 같은 응답의 연결, pending/complete 해석 상태 |
| `MemoryItem` | 독립적으로 확인·수정할 문장, kind·scope·selector·conditions·polarity/strength·origin·기간·상태 |
| `FeatureBinding` | 문장을 사전의 PI 또는 FEA에 연결한 해석. 문장 확인과 binding 확인을 따로 관리 |
| `ReviewDisplay`·`TrustedUserEvent`·`Confirmation`·`Consent` | 서버가 표시한 범위와 실제 사용자 조작, 내용 확인과 별도 `future_reuse` 동의 |
| `CandidateSet`·`ComparisonRound`·`consumer_comparisons` | 불변 카드 목록·상품/이미지 버전·가설 질문·표시 의미와 응답의 연결 |

`origin=explicit|inferred`와 `confirmed`는 별개다. 추론에서 시작한 문장은 확인 후에도 `origin=inferred`를 유지한다. 상태는 `candidate|active|superseded|withdrawn`이며 삭제는 원문을 둔 상태 표시 대신 실제 제거한다. `short_term`은 해당 요청에만 속하고, `long_term`은 내용 확인과 별도 동의가 필요하다. 요청 slot을 자동 제거해 일반 취향으로 넓히지 않는다.

### 저장·입출력 계약 v1

현재 실행의 저장 계약은 `lumi-memory-v1`, 사전 버전은 `park-2025-source-v1`, 상품 공급 형식은 `lumi-catalog-v1`이다. 수집 기반 PI value 사전의 버전·실행 연결은 아직 확정하지 않았다. 정확한 Python/JSON 필드·포트·action은 [contracts.py](../src/stylemate_memory/contracts.py), 오류 이름은 [errors.py](../src/stylemate_memory/errors.py)가 정의한다. TypedDict는 런타임 검증기가 아니며 각 담당 모듈이 형식·소유권·권한을 검사한다.

- 참조는 `{type, id, version}`, 시각은 timezone이 있는 ISO 8601이다. nullable 필드는 `null`, 매핑 없음은 `[]`로 표현한다. version/revision은 bool을 제외한 정수다.
- `MemoryStore.apply_batch(..., contract_version=..., expected=...)`가 쓰기 경계다. expected의 request/profile revision과 객체 version, action별 기대 version을 검사하고 batch 전체를 적용하거나 rollback한다.
- 같은 사용자·batch ID·동일 본문은 최초 영수증을 반환하고 본문이 다르면 `idempotency_conflict`다. 본문 fingerprint는 정규 JSON의 계약·요청·actions 기준이며 expected는 제외한다. 서비스 command도 command ID로 중복 반영을 막는다.
- `submit_feedback`은 단독 batch로 근거·Feedback·pending을 함께 접수한다. 해석 실패는 접수 실패와 다르다. `retry_extraction`은 같은 feedback 근거를 재처리하며 새 원문이나 중복 후보를 만들지 않는다.
- `create`, `confirm`, `propose_bindings`, `confirm_bindings`, `promote`, `create_long_term`, `replace`, `withdraw`, `delete`와 내부 추출/비교·최종 선택/종료 action을 구분한다. 모델 출력으로 쓰기 command·확정 상태·동의를 받지 않는다.
- `issue_display`가 서버 snapshot과 basis를 저장한다. `respond_review`는 표시 참조와 accept/decline/skip만 받고, 서비스가 목적별 사용자 이벤트를 발행한다. UI가 보낸 임의 snapshot이나 모델 bool을 확인·동의로 사용하지 않는다.
- `promote`는 단기 행의 scope 수정이 아니라 새 장기 항목·독립 최소 Evidence/Confirmation/Consent snapshot을 같은 batch로 만드는 전이다. 원 요청 삭제 후에도 동의한 최소 범위만 독립 근거로 유지한다.
- 소비자 서비스는 `future_reuse` 준비와 수락을 closed 요청에서만 허용한다. 범용 저장 계층의 기존 직접 장기 생성 호출은 호환 경로로 유지한다. 최종 선택·내용 확인·세션 종료만으로 장기 동의가 생기지 않는다.

공통 입력 상한은 [저장 검증](../src/stylemate_memory/store_v1.py)과 contracts를 따른다. 내부 JSON은 UTF-8 기준 256 KiB, 사용자 텍스트는 최대 4,000자다. HTTP body의 별도 24,000-byte 상한을 늘리는 근거가 아니다.

### 조회와 목표값

`build_context_v1`은 소유권·활성/확인·장기 동의·요청/대상·기간·조건을 먼저 검사한 뒤 직접 조건과 관련 근거를 묶는다. 상황의 `occasion|activity|goal`은 확인된 facts로 취급하고 미확인 조건은 충족으로 보지 않는다. 같은 우선순위 충돌은 임의로 한 값을 고르지 않고 질문으로 남긴다. 현재 요구가 장기 취향과 충돌하면 이번 목표에서만 우선하고 장기 원본은 보존한다.

구조·키워드 검색과 교체 가능한 의미 검색 포트가 있으며 실제 임베딩 모델은 연결하지 않았다. 기본 문자 예산은 6,000자이고 근거 참조 상한도 검사한다. 필수 조건을 담지 못하면 조용히 누락하지 않고 context를 보류한다. 장기12/단기20개 예산은 [17개 속성 CLI](#17개-속성-cli)의 설정이며 v1의 고정 항목 수로 적용하지 않는다.

모델에는 최소 근거의 호출별 source alias와 사전·대상만 제공한다. 실제 사용자 ID·raw DB snapshot·동의 원문·내부 basis를 보내지 않는다. 목표 `TargetMap`은 직접 constraints와 검증된 soft 제안을 조합한 파생 결과이며 새 사용자 발화나 장기 취향으로 재저장하지 않는다.

모델 계산은 DB executor 밖에서 실행하고 적용 직전에 request/profile revision·사용 객체·시각·사전/색인·카탈로그 버전을 다시 검사한다. 후보 발행과 쓰기 직전에는 선택 카드뿐 아니라 묶음 전체의 raw/map/image 버전을 대조한다. 수정·철회·삭제·만료·종료 뒤 늦은 응답은 `stale_context` 등으로 거부한다.

### 보관·철회·삭제

| 대상 | 현재 보관 상한 |
|---|---|
| 요청 | 마지막 사용자 활동+30일과 생성+90일 중 이른 시한 |
| 활성 장기 | 명시 동의+365일 |
| 교체·철회한 내용 | 기존 시한과 비활성+30일 중 이른 시한 |
| 내용 없는 삭제 재시도 경계 | 24시간 |

적용 유효 기간 `[valid_from, valid_until)`과 보관 시한은 별개다. 만료 내용은 조회에서 제외하며 `prune_expired()`는 호출자가 실행한다. 예약 정리 작업은 설치하지 않는다.

철회는 활용 제외, 삭제는 관리 DB의 관련 내용·사본·근거·파생 자료·영수증/journal 정리다. 같은 promote 가족을 함께 처리하며 무관한 supports 관계까지 연쇄 삭제하지 않는다. 요청 삭제는 독립 동의한 장기 snapshot과 구분한다. 삭제한 내용을 과거 모델 출력·요약·재색인으로 되살리지 않는다. 삭제 재시도에는 원문·대상 ID·일반 payload digest 대신 내용 없는 단방향 fingerprint/opaque nonce를 사용한다.

이 기간과 정리 범위는 로컬 프로토타입 계약이다. 사용자 사본·OS 백업·저장매체 완전 소거를 포함하지 않는다. 참여자 자료·실행 DB·원시 응답은 저장소 밖에서 관리한다.

## Feature Map

PI는 상품에 붙는 속성, FEA는 사용자의 기능(Functional 8)·표현(Expressive 13)·미적(Aesthetic 9) 요구 30개 태그다. 두 영역을 하나의 상품 속성 목록으로 합치지 않는다. 사용자 목표에는 직접 PI·FEA 요구·FEA→PI 가설을, 상품에는 PI를 둔다([ADR 0006](adr/0006-fea-to-pi-hypothesis-comparison.md)). 축 구성은 [ADR 0014](adr/0014-crawled-catalog-pi-v2.md)(11축) → [ADR 0016](adr/0016-pi-v3-value-shapes.md)(v3, Weight 추가)이고, value는 [ADR 0010](adr/0010-derive-pi-values-from-collected-products.md)에 따라 수집 데이터의 원문·분포·정규화로 정한다.

PI 분류와 FEA 30개 태그의 출처는 Park, H., Kim, S., Choi, Y., &amp; An, H. (2025), *Application of the FEA consumer needs model in e-commerce: a conversational recommendation system for fashion products*, Fashion and Textiles, 12, 24의 Table 1·2다. [논문 원문](https://doi.org/10.1186/s40691-025-00435-w), 출처·CC BY 4.0·변환/승인 메타데이터는 [Park 사전 JSON](../output/feature-map/park-2025-feature-map.json)에 기록한다.

### 실행 사전

| 버전 | 정본 | 범위 |
|---|---|---|
| `lumi-pi-v5.1` (기본) | [lumi-pi-v5.1.json](../output/feature-map/lumi-pi-v5.1.json) | 통합 12축(+Brand), FEA 30개 태그. 최신 `lumi-pi-unified 2.zip`의 17,438개(상의 6,037·하의 3,603·아우터 6,000·스커트 1,798)로 값·분포·품목별 사전을 재생성했다. 스커트 Knee 기장과 1,396개 브랜드를 포함한다. 모델 해석은 inferred로 유지한다. [최신 DB 연결](specs/catalog-setup.md) |
| `lumi-pi-v3` | [lumi-pi-v3.json](../output/feature-map/lumi-pi-v3.json) | PI v3 12축(+Brand) 영어 value, 상·하의(품목 `Top`·`Bottom`), 모델 보완값도 비교. Silhouette은 하의 전용. 축마다 `value_shape`(형태·채우는 경로)를 둔다. 2026-11-25 로컬 1,748개(상의 1,098·하의 650)로 적재·Map과 graph 시작 그리드(상·하의 각 8장)를 확인했다 |
| `park-2025-source-v1` | [park-2025-feature-map.json](../output/feature-map/park-2025-feature-map.json) | 논문 차용 값, Pants만, confirmed 상품 값만 비교. 단위 테스트·오프라인 평가의 fixture 사전이자 FEA 분류의 출처 정본 |

[registry.py](../src/stylemate_memory/registry.py)의 `load_registry(version)`이 실행 사전을 공급한다. [패키지 resources](../src/stylemate_memory/resources)의 JSON은 정본의 생성 사본이다. `python3 scripts/sync_feature_registry.py`로 동기화하며 수동 편집하지 않는다. 전체 enum을 이 문서에 복제하지 않는다. graph 엔진의 가설·이유 축은 사전의 축을 그대로 읽는다.

### PI v3 값 형태

[ADR 0016](adr/0016-pi-v3-value-shapes.md)에 따라 축마다 상품에 저장할 값과 대화에 쓸 라벨을 분리한다.

- 순서형 축(Fit·Tone·Length·Weight)은 `score`를 둔다.
- Color는 첫 이미지의 옷 영역에서 뽑은 대표색(최대 3개)을 rgb·lab·비율로 저장하고 CIEDE2000으로 비교한다.
- Price는 `price_krw`를 둔다.
- Silhouette은 하의 전용이다. Style은 9개 값 중 최대 2개이고, Weight(Light·Mid·Heavy)를 새로 둔다.
- 반드시 걸러내는 조건은 Type, 예산, 명시적 제외뿐이고 나머지는 점수로 반영한다.

[build_lumi_pi_v3.py](../scripts/build_lumi_pi_v3.py)가 v2 채움 결과를 읽어 `data/catalog/lumi-pi-v3.jsonl`과 `-report.json`을 만든다. 모델 호출은 없고, 대표색 추출에만 Pillow가 필요하다. 2026-11-23 실행에서 1,748개를 만들었다. 2026-11-24에는 원격 Linux 서버(`~/data/lumi-pi-v3/`, 저장소 밖)에서 29CM 바지를 더해 3,600개(상의 1,098·하의 2,502, 29CM 2,805)를 만들었다. 첫 이미지가 없는 29CM 195개는 빠졌다. 텍스트 보완 2,436회, 이미지 보완(하의 포함) 2,278회, Texture `Smooth` 추가 뒤 빈 Texture 재질문 867회를 호출했다. 하의 채움은 Fit 99.4%, Silhouette 99.5%, Texture 99.6%, Style 97.0%, Detail 93.3%, Fabric 86.2%이고 모델 값은 사람이 검수하지 않았다. `--review-sample 30`이 사람 검수 시트를 만들며, 검수 일치율은 아직 없다. `--export-runtime`이 상·하의 실행 사전 `lumi-pi-v3`와 가져오기 파일을 만든다(아래 [현재 실행 사전](#실행-사전)). 실행 비교는 아직 라벨 일치이며, 순서형 점수·대표색 Lab·`price_krw`는 상품의 `raw_metadata.pi_v3`에만 담겨 있다.

**PI v4 아우터([ADR 0018](adr/0018-pi-v4-outer.md), Proposed).** [build_lumi_pi_v4.py](../scripts/build_lumi_pi_v4.py)가 v3 위에 품목군 `outer`(29CM 남성 아우터)를 더한다. Type은 소분류 24개에서 19개 값으로 정하고(후드 집업은 별도 `Zip hoodie`, 기타 아우터는 비움), Length는 몸판 기장 5단계(Cropped~Long), Weight는 아우터 키워드·품목 규칙, Fabric에 Leather·Fur, Texture에 Suede·Quilted·Shearling·Melton·Ripstop·Tweed를 더한다. Silhouette은 아우터에서 쓰지 않는다. `--schema`로 스키마를 출력하고 `outer_pi`가 규칙으로 채운다. 실제 아우터 수집·빌드와 실측 기장 경계값 조정은 남았다.

**PI v5 스커트([ADR 0019](adr/0019-pi-v5-skirt.md), Proposed).** [build_lumi_pi_v5.py](../scripts/build_lumi_pi_v5.py)가 v4 위에 품목군 `skirt`(29CM 여성 스커트)를 더한다. Type은 Skirt·Skort이고 Skirt는 하의 Type에서 빠진다. Length는 밑단 기장 4단계(Mini·Knee·Midi·Long)이며 상품명, 소분류, 판매자 문구, 실측 총장 순서로 정한다. Silhouette에 Pencil·H-line·A-line·Flare·Mermaid를 두고 Fit은 쓰지 않는다. Texture에 Velvet·Lace·Satin·Tulle, Detail에 Wrap·Tiered·Ruffle, Pattern에 Dot, 스커트 Style에 Feminine을 더한다. `skirt_pi`가 규칙으로 채운다. 원피스는 넣지 않았다. 800개 전체 빌드와 총장 경계값 조정은 남았다.

**통합 PI map(lumi-pi-v5.1).** [build_lumi_pi_unified.py](../scripts/build_lumi_pi_unified.py)가 팀 드라이브 Handsome 폴더의 29CM 패키지(PI v3, 여성 아우터 v4.2, 여성 니트 v4.3, 남성 아우터 v4, 미라벨 남성 상의·니트·스커트 원문)를 v5 스키마에 v4.3 확장 값을 더한 `lumi-pi-v5.1` 하나로 합친다. 결과는 `data/catalog/lumi-pi-unified.jsonl`(+`-schema.json`·`-report.json`)과 이미지 폴더 `data/images/lumi-pi-unified/`(`29cm-<상품ID>.<확장자>`, 상품과 1:1)이다. 원본 zip을 푼 `data/raw/drive/`를 읽고, 미라벨 상품의 빈 축은 [fill_pi_unified.py](../scripts/fill_pi_unified.py)가 DeepSeek 이미지+텍스트로 채운다(신뢰도 0.7 이상만 `inferred`). 2026-11-28 실행에서 9,202개(상의 4,156·하의 2,246·아우터 2,000·스커트 800)를 만들었다. DeepSeek는 3,546회 호출해 9,075개 축을 채웠고, 이미지가 없는 168개는 뺐다. 같은 상대 경로로 푸는 `lumi-pi-unified.zip`을 드라이브 Handsome 폴더에 둔다. 모델 값은 사람이 검수하지 않았고, `--export-runtime`이 이 jsonl에서 실행 사전 `lumi-pi-v5.1`과 가져오기 파일(12 MiB 조각)을 만든다([ADR 0021](adr/0021-pi-v5-1-runtime.md)).

**남성 아우터 2차(2026-12-01).** 1차(`men_outer_crawling_1000`)와 같은 저장소 밖 수집기(목록 4페이지, 1차 방문 상품·기존 카탈로그 상품 제외)로 남성 아우터 1,000개를 더 모으고, 같은 순서(규칙 → DeepSeek 이미지+글 → 빈칸 재질문 → 상세 이미지 OCR 소재)로 PI를 채웠다. 패키지 `men_outer_crawling_1000_2.zip`(상품 P1001~P2000, `products.json` + `images/`)은 드라이브 Handsome 폴더에 둔다. 1차와 겹치는 상품은 0개다. 이번 모델 호출은 OpenAI 호환 게이트웨이의 `deepseek-v4-flash`(1차는 OpenCode Go `deepseek-v4.1-flash`)로 1,002회 했고, 채움률은 Color·Detail·Length·Pattern·Style·Tone·Type·Weight 100%, Fit 99.9%, Fabric 96.7%, Texture 86.7%다(Texture는 재질문에도 "판단 불가"면 비움). 기존 `lumi-pi-unified.jsonl`에 더할 때는 드라이브 원본 없이 `python3 scripts/build_lumi_pi_unified.py --data data --add-men-outer <푼 폴더>/men_outer_crawling_1000_2 --package men_outer_crawling_1000_2` 뒤 `--export-runtime`과 가져오기를 다시 한다.

### 수집

수집 경로·PI별 필드·실행법·중간 레코드·정규화의 상세 계약은 [crawling.md](specs/crawling.md)에서 관리한다. 현재 카탈로그는 29CM·Cole Buxton·Wax London 상품이다. 네이버는 제외했다(#8). 빌드 순서는 `build_lumi_pi_v2.py`(규칙) → `fill_pi_v2_text.py`·`fill_pi_v2_image.py`(DeepSeek, 실행 요청 시만) → `build_lumi_pi_v3.py --export-runtime`이다.

### 직접 PI와 FEA→PI 가설

사용자 목표 Map은 **직접/확인 PI + FEA 요구 + 별도 FEA→PI 가설**, 소비자 상품 Map은 **PI**를 사용한다. 직접 표현한 PI는 원래 근거·대상·조건·방향·강도와 함께 반영하며 FEA를 거쳐 재생성하지 않는다.

graph 엔진의 가설([graph/hypotheses.py](../src/stylemate_memory/graph/hypotheses.py))은 FEA 요구마다 사전 축의 값 후보를 recall 우선으로 제안한다(ADR 0013 결정 7). 직접 PI가 있는 축에는 만들지 않고, 사용자가 확인하기 전에는 hard 조건이 아니다. 예를 들어 "편하게"에서 `Fit=Wide`를 제안해도 그 연결은 해당 사용자·요청의 미확인 가설이다.

### PI·FEA binding과 목표 출력

PI binding은 canonical `values` 배열과 any/all 연산, FEA binding은 category/subcategory/tag 경로와 요구 방향을 가진다. 같은 문장 안의 독립 선호·회피는 항목을 나누고 값·방향·강도를 보존한다. 상품의 관찰값과 사용자의 요구 방향을 같은 객체로 저장하지 않는다.

TargetMap은 사전의 모든 PI/FEA 항목을 반환하며 미정 PI `values`와 FEA `preference`는 `null`이다. 필드별 `constraint_ids`가 가리키는 개별 constraints가 연산 정본이다.

| status | 의미 |
|---|---|
| unspecified | 원하는 값 미정. 알려진 회피 제약은 별도로 보존 |
| inferred | 시스템의 soft 제안이며 사용자 지정·hard 조건과 구분 |
| specified | 직접 지정 또는 해당 binding을 확인한 근거가 있음 |
| indifferent | 사용자가 해당 soft 선호 축에 명시적으로 상관없다고 응답 |
| not_applicable | 해당 대상에 적용되지 않는다는 근거가 있음 |
| unsupported | 실행 사전/매핑 지원 범위 밖 |
| conflict | 같은 우선순위 상충. 대안·근거·질문 보존 |

문장 확인만으로 모든 binding을 specified로 올리지 않는다. 미정·상관없음·회피·비적용·미지원·상충을 같은 의미로 합치지 않는다. 종료까지 관련 없는 항목은 미정이어도 된다.

## 상품과 이미지

### 가져오기와 provenance

[CatalogRecord](../src/stylemate_memory/contracts.py)는 format_version/product_id/source/title/description/garment_type/raw_metadata/images/labels를 가진다. JSON은 레코드 배열, JSONL은 줄마다 레코드 하나다. [합성 fixture](../tests/fixtures/catalog/valid.jsonl)를 형식 예시로 사용한다. 실제 상품·이미지는 저장소 밖에서 공급한다.

- source에는 출처 ID·원문 URL·수집 시각을 둔다. 비어 있는 설명은 null, 없는 이미지/라벨은 []다. 가져오기는 product_id별 추가/갱신이며 파일에 빠진 상품을 자동 삭제하지 않는다.
- 원자료 변경은 raw_version, Map 변경은 map_version, 이미지 revision/해시/ref 변경은 image version, 공개 상태 변경은 catalog_version으로 구분한다. 같은 자료의 재공급은 멱등이며 출처 정체성이 다른 동일 product_id는 거부한다.
- 상품 Map의 provenance는 raw_metadata·provided_label·verified_label·model_interpretation·unknown을 구분한다. 정확한 사전 값의 원문 정규화와 공급 주장·검증 라벨·모델 추정을 구별한다. 사진·모델 추정만으로 기능 성능을 confirmed로 만들지 않는다.
- 소비자 `build_catalog_maps()`·CLI `catalog-map`과 소비자 검색은 `pi_only=True`다. 범용 PI·FEA Map/검색 함수의 기본 동작은 기존 호출과 데이터 호환을 위해 유지한다.
- 검색은 목표의 직접/필수 조건을 보존한다. unknown/inferred/conflict는 hard 충족이 아니며 조건을 임의로 완화하지 않는다. blocked와 실제 결과 0건인 no_results를 구분한다.

이미지는 외부 image root 아래 상대 경로의 PNG/JPEG/WebP/GIF(각 10 MiB 이하)로 공급한다. 바이트·영역 변경 시 source_revision을 갱신하고 선택적 SHA-256을 제공한다. 최신성은 공급 revision/해시 기준이며 원격 바이트의 실시간 검사가 아니다. remote ref는 가져올 수 있지만 소비자 서버가 다운로드·표시하지 않으며 image_url=null이다.

전체 선택과 부분 선택을 구분한다. 부분 선택은 제공된 region 또는 정규화 box `[x0,y0,x1,y1]`를 이미지 ID/version과 연결한다. 좌표는 0~1, 면적은 양수여야 한다. 없는 영역·다른 이미지·이미지 없는 카드의 부분 선택은 거부한다. 선택 위치의 모든 속성을 확인한 것으로 해석하지 않는다.

상품 공급 갱신은 서버를 중지한 뒤 가져오기/Map 생성 후 다시 시작한다. Python 서비스의 `import_catalog`·`build_catalog_maps`는 같은 DB executor에서 직렬화한다. 실행 중 별도 프로세스의 카탈로그 쓰기와 서로 다른 상품 DB의 version 계보를 기존 요청에 혼용하는 운영은 지원하지 않는다. 카탈로그 참조에는 상품·이미지 ID 각각 256개 상한이 있어 큰 데이터셋 연결 전 범위 검토가 필요하다.

## 로컬 실행

**최신 패키지는 `lumi-pi-unified 2.zip`(17,438개)이다.** 새로 연결할 때는 [최신 DB 설정 안내](specs/catalog-setup.md)를 따른다. 아래 과거 수집·호환 명령과 이미 만들어진 통합 패키지의 가져오기를 구분한다. 세 연구 조건에는 같은 카탈로그·이미지·벡터를 연결하고 대화 DB를 조건별 새 파일로 나눈다.

저장소 루트에서 Python 3.11+로 실행한다. 기본 엔진 graph에는 선택 의존성 langgraph가 필요하므로 저장소 밖 venv에 설치한다. 메모리 DB·상품 DB는 서로 다른 **저장소 밖** 파일이어야 하며 이미지 root도 저장소 밖에 둔다.

```sh
python3 -m venv ~/.venvs/lumi-graph && ~/.venvs/lumi-graph/bin/pip install -e '.[graph]'
export STYLEMATE_DB=/private/tmp/lumi-local/memory.sqlite3
export STYLEMATE_CATALOG_DB=/private/tmp/lumi-local/catalog.sqlite3
export STYLEMATE_IMAGE_ROOT=<저장소 밖>/images   # data/images/lumi-pi-unified를 같은 상대 경로로 복사(약 3.4 GB)

# lumi-pi-unified.zip을 저장소 루트에서 풀어 data/catalog/lumi-pi-unified.jsonl과 data/images/lumi-pi-unified/를 둔다
python3 scripts/build_lumi_pi_unified.py --data data --export-runtime && python3 scripts/sync_feature_registry.py   # 모델 호출 없음
for f in data/catalog/lumi-pi-v5.1-import-*.jsonl; do PYTHONPATH=src python3 -m stylemate_memory.cli catalog-import --file "$f"; done
PYTHONPATH=src python3 -m stylemate_memory.cli catalog-map
PYTHONPATH=src ~/.venvs/lumi-graph/bin/python -m stylemate_memory.consumer --provider fake
```

B는 위 graph 환경으로 실행한다. **L1/L2는 추가로** 같은 venv에 `pip install -e '.[graph,vision]'`을 설치하고, 카탈로그 이미지 버전과 일치하는 `STYLEMATE_IMAGE_EMBEDDINGS` 파일을 설정해야 한다. 이미지 임베딩·SigLIP 텍스트 인코더가 준비되지 않으면 두 조건 모두 시작을 거부한다. 모델 파일을 최초 준비할 때와 오프라인 캐시로 실행할 때를 구분한다.


소비자 화면은 [http://127.0.0.1:8766](http://127.0.0.1:8766)이다. `--lan`을 붙이면 같은 Wi-Fi의 휴대폰도 `http://<노트북 사설 IP>:<포트>`로 접속한다(시작 시 주소 출력). 사설 IP·`.local` Host만 허용하고, 기기마다 쿠키로 대화·DB(`<db>-<기기>.sqlite3`)를 분리하며 카탈로그·모델·SigLIP은 공유한다. 로그인이 없으므로 같은 망의 누구나 쓸 수 있고 모델 비용이 든다. `python3 -m stylemate_memory.cli serve`도 같은 서버를 실행한다. 기본 fake는 빈 해석을 돌려주는 연결용 adapter라 화면 흐름만 확인한다. 자연어 해석에는 실제 모델이 필요하며 `--provider opencode-go --endpoint <확인한 https 주소>`는 실행이 요청된 경우에만 쓴다(OpenCode Go 키는 기존 설정 방식 그대로). [합성 fixture](../tests/fixtures/catalog/valid.jsonl)는 가져오기 형식 예시이며 Park 사전(`--registry park-2025-source-v1`)의 Pants 값으로 되어 있다.

**써 보기([ADR 0015](adr/0015-top-memory-warm-start.md)).** 실행 DB를 지우지 않으면 앞 요청에서 동의한 기억이 다음 요청에 이어진다. 한 세션에서 상황을 바꿔 가며 요청 3~4회(예: 출근 → 데이트 → 나의 상황 "팀 회식" → 비슷한 나의 상황)를 해 보고, 매 요청 끝의 [평소에도]/[이 상황만]으로 저장한다.

### B 쇼핑 에이전트 써 보기

팀원이 각자 실행하는 **로컬 단일 테스터 프로토타입**이다. 공용 웹 호스팅은 제공하지 않는다. 이미 clone한 팀원은 작업을 보존하고 최신 `main`을 받는다. 아래 명령은 저장소 루트의 macOS/Linux 셸 기준이다.

준비물은 Python 3.11+, 팀에서 사용하는 **상품 카탈로그 SQLite와 해당 로컬 이미지**, 사진 입력을 지원하는 모델 API 키다. 실행 DB와 이미지는 저장소 밖에 둔다. 상품 DB가 없으면 위 [로컬 실행](#로컬-실행)의 팀 드라이브 `lumi-pi-unified.zip` 가져오기 절차를 먼저 따른다. 다른 사람이 사용 중인 DB를 복사할 때는 그 서버를 중지한 일관된 상품 스냅샷을 받는다. 이미지 root 아래 상대 경로는 상품 DB의 이미지 ref와 같아야 한다. B에는 SigLIP 임베딩 파일이나 `vision` 의존성이 필요 없다.

```sh
python3 -m venv ~/.venvs/lumi-b
~/.venvs/lumi-b/bin/python -m pip install -e '.[graph,shopping]'

# 기존 .env가 있으면 덮어쓰지 않고 OPENCODE_* / STYLEMATE_* 항목을 맞춘다.
cp -n .env.example .env
# .env를 편집해 OPENCODE_API_KEY를 로컬에만 입력한다.
# endpoint/model 예시는 .env.example에 있으며 .env는 자동으로 읽히지 않는다.
set -a
. ./.env
set +a

# 아래 세 경로는 받은 DB·이미지 위치에 맞춰 바꾼다.
export STYLEMATE_DB="$HOME/lumi-local/db/b-shopping.sqlite3"
export STYLEMATE_CATALOG_DB="$HOME/lumi-local/db/catalog.sqlite3"
export STYLEMATE_IMAGE_ROOT="$HOME/lumi-local/data/images"
export STYLEMATE_USER_ID=b-local-tester
export STYLEMATE_UI=chat
export LUMI_STUDY_CONDITION=B
unset STYLEMATE_IMAGE_EMBEDDINGS

~/.venvs/lumi-b/bin/lumi-consumer --provider opencode-go --engine graph --port 8767
```

접속 주소는 **[http://127.0.0.1:8767/?condition=B](http://127.0.0.1:8767/?condition=B)**다. 성별·품목을 정하고 `소개팅에 입을 단정하면서 편안한 니트를 찾아줘` → `목을 덮는 건 싫어` → 카드 선택 후 더 보기/담지 않고 비슷한 옷 보기를 점검한다. 후보함·이전 화면·종료도 기존 UI로 사용할 수 있다. B에는 이해 패널·장기 기억이 없다. 다른 사람은 자신의 컴퓨터에서 서버를 실행하고 같은 루프백 주소를 연다. 각자 독립된 실행 DB를 쓰며 한 서버에 여러 사용자를 접속시키는 방식은 지원하지 않는다.

현재 B는 대화/자연어 요약을 바탕으로 LLM이 `search` → `inspect` → `finish`를 선택하는 JSON 도구 루프다. 검색은 상품명·브랜드·원문 설명의 키워드 OR 매칭이며 외부 웹 검색이 아니다. 코드가 조회·사진 읽기·결과 검증을 실행하고, 추천 순서·상품별 이유·추가 질문은 LLM이 결정한다. 검색당 16개를 반환하고 offset으로 더 읽으며, 턴당 최대 6단계·사진 8개·채팅 추천 4개다. 추천은 해당 턴에 사진을 확인한 실제 상품 ID만 허용한다. 사진은 JPEG로 축소해 모델에 보내고 체크포인트에 저장하지 않는다. 공통 후보 최신성 검사에는 불투명 Map 버전만 쓰며 PI 내용은 검색·모델·추천에 전달하지 않는다.

**B 탐색·맥락 정책:** 새 탐색은 이미 노출한 상품·후보함·현재 선택·유사 참조·명시적으로 거절한 상품을 제외하고, 부족하면 적은 수 또는 안내만 반환한다. 이전 후보의 재추천은 사용자가 명시적으로 다시 비교/표시를 요청한 경우에만 허용한다. 현재 선택·전체 후보함·유사 참조를 따로 전달하며, 원문 요구와 정정 이력은 시간순으로 유지한다. 상품 가격 정보와 선택적 가격 필터는 유지한다. 연구에서는 참가자에게 금액을 언급하지 않도록 안내하며 B도 예산을 먼저 묻지 않는다. 사용자 금액 언급이 없으면 예산 상태와 가격 조건은 비활성이다. 금액이 명시된 요청에만 수치 조건을 유지·검증한다. 색/핏 등 의미 해석은 일반 LLM이 담당하며 PI 선호 슬롯이나 FEA 추론을 추가하지 않는다.

실패 시 확인할 항목:

- 빈 상품/사진: 경로와 상품·이미지 스냅샷을 맞춘다. 새 DB를 지정해도 상품이 자동으로 내려받아지지 않는다.
- API 오류: `.env`를 읽었는지와 모델의 사진 입력 지원을 확인한다. `.../v1/models`는 목록 주소이며 생성 주소가 아니다. OpenCode Go용 생성 주소는 `.env.example`에 있다. 실제 provider 오류를 fake나 PI/SigLIP 추천으로 대체하지 않는다.
- 인증서 오류: 신뢰할 수 있는 CA 구성을 확인한다. 필요하면 같은 venv에 `certifi`를 설치하고 `export SSL_CERT_FILE="$(~/.venvs/lumi-b/bin/python -m certifi)"`를 설정한 뒤 서버를 다시 실행한다. TLS 검증을 끄지 않는다.
- `pending`/재시도: 모델 응답 형식·사진 읽기·도구 상한 실패도 원인일 수 있다. 기존 결과를 유지하고 UI에서 재시도한다.

도구·무PI 경계와 사진 전송 검사는 [test_baseline.py](../tests/test_baseline.py)·[test_multimodal.py](../tests/test_multimodal.py)에 있다. 프로토타입은 팀 점검용이며, 추천 이유의 정확도·수정 요구 준수는 파일럿에서 확인해야 한다. 새 공통 프로필·후보함 3개 완료·지표 계약 적용은 [B #80](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/80)에 남는다.

### 설정

| 환경변수 | CLI / 기본값 |
|---|---|
| STYLEMATE_DB | `--db`, 필수 메모리 SQLite 경로 |
| STYLEMATE_CATALOG_DB | `--catalog-db`, 필수 상품 SQLite 경로 |
| STYLEMATE_IMAGE_ROOT | `--image-root`, 선택적 로컬 이미지 root |
| STYLEMATE_USER_ID | `--user`, 기본 local-tester; 서버 생성 시 고정 |
| STYLEMATE_PROVIDER | `--provider fake / openai / opencode-go`, 기본 fake. 실제 평가 provider는 [ADR 0011](adr/0011-use-deepseek-api-for-real-model.md)의 `opencode-go`(OpenCode Go 경유 DeepSeek) |
| STYLEMATE_MODEL | opencode-go의 `--model`, 기본 `deepseek-v4.1-flash`(공식 목록으로 확인 필요) |
| STYLEMATE_OPENCODE_ENDPOINT | opencode-go의 `--endpoint`. **기본값 없음**. 실호출로 확인한 주소는 `https://opencode.ai/inference/go/openai/v1/chat/completions` |
| OPENCODE_API_KEY | opencode-go를 명시적으로 선택할 때만 조회 |
| STYLEMATE_OPENAI_MODEL | openai 경로의 `--model`, 기본 gpt-6-luna. 새 실제 평가에는 사용하지 않음 |
| STYLEMATE_PORT | `--port`, 기본 8766 |
| STYLEMATE_REGISTRY | `--registry lumi-pi-v5.1 / lumi-pi-v3 / park-2025-source-v1`, 기본 `lumi-pi-v5.1`. 카탈로그 적재·Map·서버에 같은 값을 쓴다 |
| OPENAI_API_KEY | openai를 명시적으로 선택할 때만 조회 |
| STYLEMATE_PROFILE_REWRITE | graph 종료 요약 뒤 프로필 다시 쓰기. 기본 on, `off`면 고른 문장을 그대로 두고 다시 묻지 않음 |
| STYLEMATE_UI | graph 엔진의 소비자 화면. 기본 `chat`(채팅형, 추천 4장), `grid`면 이전 8장 그리드 화면. 서버는 화면이 보여 주는 장수만 발행한다(아래 [채팅형 화면](#채팅형-화면)) |
| LUMI_STUDY_CONDITION | 실험 조건 기본값 `B / L1 / L2`([ADR 0025](adr/0025-rq-and-three-condition-study.md)). 없으면 일반 LUMI(L2와 같은 화면). 페이지 주소 `?condition=B|L1|L2`가 요청마다 이 값보다 우선한다 |
| STYLEMATE_VIBE | 느낌 층([ADR 0027](adr/0027-vibe-layer.md), 제안). 기본 on이고 이미지 벡터가 있는 채팅의 일반 LUMI에서만 동작한다. `off`면 ADR 0026의 후보함 중심 항 그대로 |
| STYLEMATE_VIBE_NEG | 느낌 층에서 [다른 방향으로 보기] 카드와 닮은 옷을 깎는 세기 γ. 기본 0(시뮬레이션에서 손해), 파일럿 시험용 |
| STYLEMATE_QUESTION_LOOP | graph 엔진의 질문 루프([questions.py](../src/stylemate_memory/graph/questions.py), [ADR 0020](adr/0020-question-loop-v1.md)). 기본 on, `off`면 질문 없이 그리드만 쓴다 |
| STYLEMATE_ENGINE | `--engine graph / legacy`, 기본 graph. graph는 선택 의존성 `pip install -e '.[graph]'`(langgraph)이 필요하고, 없으면 안내 오류로 멈춘다. 체크포인트는 메모리 DB 옆 `<이름>.graph.sqlite3`에 둔다. `catalog-import`·`catalog-map`은 엔진과 무관하게 의존성 없이 돈다 |

[settings.py](../src/stylemate_memory/settings.py)가 경로·설정·gateway를 구성한다. 실제 API 실행이 요청된 경우에만 사용자가 로컬 환경에 `OPENCODE_API_KEY`를 설정하고 `PYTHONPATH=src python3 -m stylemate_memory.consumer --provider opencode-go --endpoint <확인한 https 주소>`로 시작한다. 기존 `--provider openai`는 호환 경로다. 키를 CLI 인자·예제 파일·로그에 넣지 않는다. import·기본 fake·상품 가져오기/Map 생성·읽기 관찰에는 키가 필요 없다.

### 서비스·HTTP 경계

서버는 루프백 단일 테스터용이다. `GET /api/state[?request_id=...]`, `POST /api/command`, `GET /api/images/{image_id}?version=N`과 패키지 자산 allowlist만 제공한다. Host/동일 Origin·JSON·24,000-byte body 상한을 검사한다. 이미지 ID/version은 설정 root 안에서 해석하며 traversal/symlink escape를 거부한다. 사용자 ID·provider·파일 경로·임의 StoreAction을 HTTP 입력으로 받지 않는다.

`ConsumerCommand`는 contract_version/command_id/request_id/expected/action을 가진다. start_request만 request_id/expected=null이며 나머지는 서버가 반환한 state의 참조와 expected를 사용한다.

| UI action | 역할 |
|---|---|
| start_request / resume_request | 온보딩·쇼핑 새 요청 / 같은 요청 복원 |
| submit_feedback / respond_comparison | 일반 텍스트·전체/부분 선택 / 가설 선택과 선택 사항인 이유 접수 |
| retry_extraction / explore | 같은 pending 근거 재해석 / 유효 조건으로 재탐색 |
| prepare_review / respond_review | 서버 표시 준비 / 표시 참조에 대한 명시적 응답 |
| select_final / end_request | 최종 상품 선택 / 상품·저장 없이도 세션 종료 |
| grid_feedback / adjust_intent | graph 엔진 전용: 8장 다중 선택·이미지별 좋았던 축(`liked`, 선택 사항)·상품별 "별로"·"이거랑 비슷한 거"(채팅 [비슷한 옷 보기], grid 화면 미사용)·"다 별로"(이전에 고른 상품 유지 허용)·선택 사항인 글. 이전에 고른 상품(`kept` 칸)은 다시 근거로 접수하지 않는다 / 이해 칩 고정·해제·빼기, 숨김 해제, 좋았던 축 답변, 기억 칩 끄기·켜기, "이번엔 다르게"·기억 다시 반영, 새로움·취향 변화 질문 답, 상황 연결 끄기·켜기 |
| graph_summary | graph 엔진 전용([ADR 0015](adr/0015-top-memory-warm-start.md)): `prepare`(제안 문장) / `save`(문장별 baseline·situation·skip, 요청 종료 포함) / `profile`(바뀐 프로필 문장 accept·keep). `start_request`는 graph에서 선택 필드 `gender`·`situation`을 받는다 |

`ConsumerState`는 요청·phase·operation·기억·카드·가설 비교·검토·질문·안전한 오류를 반환한다. interpretation_pending·blocked·no_results·stale·error는 성공과 구분한다. provider 실패를 다른 provider나 rule 성공으로 대체하지 않는다. 수정 문장은 새 근거로 추출·재확인하고 기존 장기 동의를 자동 승계하지 않는다.

요청·근거·후보·확인·동의는 SQLite에서 복원한다. 서비스 journal은 명령 본문·전체 대화·전체 화면 대신 fingerprint·참조·처리 상태를 저장한다. 삭제 시 관련 journal을 비우고 재시도 응답은 현재 화면을 다시 조회해 삭제 전 내용을 되살리지 않는다.

## 호환 경로

현재 흐름이 아니지만 코드·테스트가 남아 있는 경로다. 새 기능은 여기에 더하지 않는다.

- **legacy 엔진(`--engine legacy`)**: graph 이전의 쇼핑 흐름(`lumi-memory-v1`). 직접 PI·FEA 목표를 만들고 가설 포함/비포함 상품을 2장 비교한다. graph 엔진도 온보딩·기억 저장·종료 동의에 같은 `ConsumerService`·저장 계층을 쓴다.
- **Park 사전(`park-2025-source-v1`)**: 위 [실행 사전](#실행-사전) 표 참고. 값 있는 매핑은 Pants만 지원하고 Brand enum과 Price 수치 변환은 지원하지 않는다.
- **`--provider openai`**: 기존 Responses adapter. 새 실제 평가에는 `opencode-go`를 쓴다([ADR 0011](adr/0011-use-deepseek-api-for-real-model.md)).

### 이미지·텍스트 인터랙션

legacy 엔진의 요청·선택·종료 규칙이다. 요청 분리·종료 후 장기 활용 동의는 graph 엔진에도 같다.

- 온보딩과 쇼핑 요청을 구분한다. 같은 요청 재개는 SQLite 상태를 복원하고, 새 요청에는 이전 단기·가설을 자동 적용하지 않는다.
- 초기 입력과 일반 선택·부분 선택은 근거로 접수한 뒤 기억 후보를 만든다. 현재 서비스의 초기 추출은 명시적 검토 전까지 단기 미확인 후보이며, 직접 발화라는 이유로 자동 확인하지 않는다.
- 이미지 선택은 로컬 초안이다. 이유·수정 사항을 적거나 비운 채 같은 반영 버튼으로 제출한다. 후보 없음·모르겠음·텍스트만 응답도 가능하며 이유 입력은 필수가 아니다.
- 일반 이미지 선택만으로 모든 속성 선호·미선택 후보 비선호를 만들지 않는다. 가설 비교의 명확한 응답과 일반 선택 근거의 해석을 구분한다.
- 확인한 조건으로 재탐색할 수 있고, 모든 속성을 채우거나 상품을 고르기 전에 종료할 수 있다. `select_final`은 최종 선택만 기록하며 요청을 닫지 않는다. `end_request`가 별도로 세션을 닫는다.
- 장기 활용 선택은 종료 요약에서만 노출한다. 종료 전에 접수·해석한 후보는 종료 후에도 내용/binding을 확인할 수 있다. 종료 후 새 입력·늦은 추출은 거부한다. 항목 선택과 동의 체크는 기본 해제다.

### legacy 가설 비교 흐름

[hypotheses.py](../src/stylemate_memory/hypotheses.py)와 ConsumerService가 다음 흐름을 연결한다.

1. 실제 로컬 이미지가 있고 가설 PI 값의 포함/비포함이 확인된 상품을 비교한다. 미확인 PI를 비포함 사례로 사용하지 않는다. 비교 가능한 가설부터 하나 제시하고 대안이 없으면 일반 탐색을 유지한다.
2. `consumer_comparisons`를 CandidateSet에 FK로 연결해 가설·질문·옵션별 표시 의미와 binding을 저장한다. 사용자 응답은 서버의 표시 snapshot을 기준으로 처리한다.
3. `respond_comparison`은 `candidate_set_ref`, `candidate_id`(없으면 null), `decision=choose|neither|unsure`, 선택적인 `text`를 받는다. 비교 선택과 이유는 내부 `record_comparison` 한 batch의 Feedback/Evidence로 접수한다.
4. 텍스트 없이 명확하게 고르면 표시된 PI 해석만 확인하며 `origin=inferred`, `strength=soft`를 보존한다. 이유가 있으면 수정·상충 가능성을 함께 해석해 독립 미확인 후보를 만들고 원래 PI를 즉시 확정하지 않는다. 실패 시 같은 근거를 pending으로 재처리한다.
5. 없음·모르겠음·건너뛰기는 확정이나 다른 속성의 비선호가 아니다. 내용/binding 확인과 장기 활용 동의도 별개다. 종료 후 후보 확인에는 당시 상품/이미지 버전을 다시 검사한다.

PI 7항목이 모든 FEA 성능을 검증하지는 못한다. Wide를 골라도 실제 착용 편안함을 입증한 것은 아니다. 미해결 필수 FEA가 있으면 비교는 허용하되 현재 소비자 서비스의 최종 상품 선택을 보류한다. 추가 상품 근거나 사용자 조정 없이 충족 처리하지 않는다.

### 17개 속성 CLI

기존 CLI의 인자 없는 `features`·기본 추론·`demo --synthetic`은 `consumer-17-v1`이다. 현재 소비자 서비스의 Park 사전과 구분한다. 17개 속성과 허용값은 [registry.py](../src/stylemate_memory/registry.py) 또는 아래 명령으로 확인한다. metadata의 과거 `pdf`/source 표시는 중간보고서·Park 사전의 상품 스키마가 아니다.

```sh
PYTHONPATH=src python3 -m stylemate_memory.cli features
PYTHONPATH=src python3 -m stylemate_memory.cli features --registry park-2025-source-v1
PYTHONPATH=src python3 -m stylemate_memory.cli request --help
PYTHONPATH=src python3 -m stylemate_memory.cli batch --help
PYTHONPATH=src python3 -m stylemate_memory.cli infer --help
```

기존 `apply_batch`는 feature/values·polarity·strength·match·selector·conditions·content·scope·origin/confirmed·확인/동의 참조를 받는다. formality의 range는 양끝 포함이며 any/all 연산을 보존한다. v1 계약을 생략한 호출은 이 경로를 사용하고 자동으로 Park 값에 대응시키지 않는다.

기존 `build_context`는 장기12/단기20개·사용자 내용/조건6,000자 예산과 대상별 facts를 적용한다. 직접 조건을 모델이 누락해도 보존하며 혼합 any/all은 표시용 match=null과 개별 constraints로 구분한다. 이 null을 v1의 값 미정과 혼동하지 않는다. `ShoppingApp.infer_request()`는 모델 응답 후 최신 snapshot으로 재검사하며 목표 추론은 기억을 자동 저장하지 않는다.

## 연구와 평가

### 목표와 연구 질문

[ADR 0031](adr/0031-pipeline-and-panel-study.md)·[공동 명세](specs/study-systems.md)로 통합 파이프라인과 편집 패널 효과를 분리한다. 세 조건 모두 장기 기억을 사용하지 않는다.

| 질문 | 초점 |
|---|---|
| RQ1 · 의도 추정 구조화 모듈 (B↔L1) | 의도 추정 구조화 모듈은 패션 아이템 추천 성능을 향상 시키는가? |
| RQ2 · 의도 해석 패널 (L1↔L2) | 의도 해석 패널은 사용자의 자기 선호 이해와 시스템 사용에 대한 통제감을 향상시키는가? |

목표 속성의 구조 검증이나 이해받는 느낌을 실제 상품 선호 판단의 정확도로 바꿔 보고하지 않는다.

### 평가 계획

- **설계:** 온라인 패션 구매 경험이 있는 성인 30명의 참가자 내 비교(조건 순서 6가지 × 5명). 품목은 상의·하의·아우터를 10명씩 배정하고, 참가자마다 그 품목으로 상황 과제 3개(데이트·소개팅·면접·발표·친구 모임·여행 중 3개, 계절은 과제마다 다름, 아우터에 여름 없음)를 한다. 품목만 참가자마다 고정하고 상황·계절은 과제마다 무작위로 정한다. 과제 카드에는 계절·상황·품목과 "원하는 분위기를 한 가지 떠올려 보세요"를 적는다(분위기 예시는 주지 않음). 과제 시간 상한은 없다. 참가자에게는 "첫 번째/두 번째/세 번째 시스템"으로만 부른다.
- **진행:** 사전 설문 → [과제 전 인터뷰 → 과제 → 과제 후 인터뷰 → 조건별 설문] × 3 → 마지막 주관식. 인터뷰는 두 번 모두 "이 상황에서 찾아보고 싶은 아이템을 간단히 설명해 주세요"이고 녹음한다. 과제는 후보함에 서로 다른 옷 3개를 담으면 끝나며(색만 다른 같은 옷은 하나로 친다고 안내), 그 3개가 최종 선택이다. 대면 진행, 파일럿 2명, 설문은 Google Forms, 인터뷰는 녹음 후 사람이 전사하고 팀원 2명이 독립 코딩한다. 설문지·배정표·대본·코딩 기준과 응답은 저장소 밖에 둔다([#74](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/74)).
- **조건 목표:** B=일반 LLM 쇼핑, L1=FEA·PI·SigLIP 통합 코어, L2=동일 코어+조회·편집 패널. 장기 기억·누적 선호 점수 없음. 같은 모델·상품·기본 UI·대화 설명·저장 기능을 사용한다.
- **현재 실행:** 로컬 설계 ID는 `pipeline-panel-1`이며 패널 이외 L1/L2 동작을 같은 입력·상태·탐색 이력·시드로 검증한다. 게시 상태와 실제 API 품질 검증은 별도로 기록한다.
- **심어 둔 오해:** 쓰지 않는다(2026-12-01 사용자 결정, ADR 0025 결정 5 정정). 시스템은 사용자가 말하지 않은 값을 일부러 넣지 않는다.
- **지표 추출:** 요청마다 입력·패널 조작을 시각과 함께 study log에 남긴다(기억 아님, 요청 삭제 때 함께 지움). `PYTHONPATH=src ~/.venvs/lumi-graph/bin/python scripts/extract_study_metrics.py --db "$STYLEMATE_DB" [--cards 의도카드.json]`이 실험 요청마다 RQ1·RQ2 지표 한 줄(CSV/JSONL)을 낸다. 의도 카드 파일과 결과는 저장소 밖에 둔다([scripts/extract_study_metrics.py](../scripts/extract_study_metrics.py), [#66](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/66)).
- **측정:** 두 RQ 모두 주 지표는 조건마다 과제 직후 받는 5점 설문이다. RQ1 = 의도에 맞는 추천(Q4~Q6)의 B↔L1 비교를 주 지표로 하고, 구체화(Q1~Q3)·이해받는 느낌(Q7~Q9)·표현의 수월함(Q10~Q12)은 보조 지표로 둔다. [확정 RQ](specs/research-questions.md)에서 구성 개념과 주장 범위를 구분한다. RQ2 = 자기 선호 이해(Q13~Q15)·통제감(Q16~Q18)의 L1↔L2 비교. 새 문항은 [공동 명세](specs/study-systems.md#측정-문항과-로그)의 연구용 초안이며 외부 설문지 변경은 별도다. 조건마다 Raw NASA-TLX, SUS는 L2 과제 직후에 L2만(사용성 보고용). 보조 지표는 Q19 질문 부담, Q20 잘못 이해한 부분, 과제 전후 인터뷰 코딩(구체적 속성·추상 표현 수, 화면 단어를 따로 표시), 근거 기반 가설 확인·기각·턴 수, 과제마다 경로별 실제 SigLIP 작동 횟수([#74](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/74)).
- **분석:** 구성 개념별 Cronbach's α, 세 조건 Friedman 뒤 계획 대비 B↔L1(RQ1)·L1↔L2(RQ2) Wilcoxon 부호 순위·효과크기·측정 묶음별 Holm 보정, 패션 표현 능력 하위 집단 분석, 인터뷰 주제 분석.

보고서 원문(2장·4~5장)의 RQ·ChatGPT+Musinsa Baseline·과제·측정 계획은 보존된 원문으로만 읽는다. 메모리 기능과 동의·삭제 계약은 시스템에 남고 이번 연구에서 평가하지 않는다.

### 개발과 평가의 경계

[현재 구현과 실행](#현재-시스템)에 명시한 범위와 연구에서 평가할 효과를 구분한다.

파일럿·과제 안내·실험 환경·설문 구현은 별도 연구 준비 작업이다. 보고서 인용만으로 연구 수행·참여자 동의·실제 설문 배포를 완료했다고 보고하지 않는다. 참여자 정보·동의서·원시 응답은 저장소 밖에서 관리한다.

## 오프라인 실행과 검증

아래는 합성 입력·실제 SQLite·가상 모델/HTTP 응답으로 확인하는 명령이다. 실제 외부 모델을 호출하지 않는다.

```sh
python3 scripts/check_repository.py
git diff --check
python3 scripts/sync_feature_registry.py --check
PYTHONPATH=src python3 -m unittest discover -s tests -q
PYTHONPATH=src python3 -m stylemate_memory.cli demo --synthetic
PYTHONPATH=src python3 scripts/evaluate_offline.py
node tests/check_consumer_http_browser.mjs
node tests/check_hypothesis_browser.mjs
node --test tests/test_naver_crawler.mjs
# graph 엔진(선택 의존성, 저장소 밖 venv 예: ~/.venvs/lumi-graph)
PYTHONPATH=src ~/.venvs/lumi-graph/bin/python -m unittest tests.test_graph_engine tests.test_graph_logic -q
LUMI_GRAPH_PYTHON=~/.venvs/lumi-graph/bin/python node tests/check_graph_browser.mjs
LUMI_GRAPH_PYTHON=~/.venvs/lumi-graph/bin/python node tests/check_chat_browser.mjs   # 채팅형 화면, 데스크톱·모바일 캡처
```

[graph 순수 로직 검사](../tests/test_graph_logic.py)는 의존성 없이 돌고, [graph 통합 검사](../tests/test_graph_engine.py)는 langgraph가 없으면 skip한다. CI는 graph 의존성을 설치해 두 검사를 모두 실행한다. 각본 모델과 합성 상품이므로 실제 가설 품질·추천 품질을 보이지 않는다.

브라우저 검사는 설치된 Node·Playwright·Chromium을 사용하며 의존성을 자동 설치하지 않는다. [서비스 검사](../tests/test_consumer_service.py)·[HTTP 검사](../tests/test_consumer_http.py)·[가설 검사](../tests/test_hypotheses.py)와 두 브라우저 검사는 접수·후보 확인·PI 비교·선택+이유·종료 후 동의·재시작·새 요청·삭제·늦은 응답을 검사한다. 브라우저 그림과 상품은 합성 자료다.

[수집기 검사](../tests/test_naver_crawler.mjs)는 합성 SmartStore DOM·옵션·이미지와 차단 응답으로 수집·출력·재개를 검증한다. 실제 네이버 접근 성공·상품 정보 정확도·60건 수집을 보장하지 않는다.

[오프라인 평가](../scripts/evaluate_offline.py)는 [기억 fixture](../tests/fixtures/evaluation/memory_cases.jsonl)와 상품 fixture의 회수·오탐·근거 완전성·필수 조건·unknown 오인·중복/없는 비교를 검사한다. `--fixtures DIR`로 입력, `--output FILE`로 저장소 밖 출력 파일을 지정할 수 있다. 의미 검색은 각본 fake이며 실제 API 토큰·비용은 관측하지 않는다. CLI 데모의 Relaxed/Navy→이번 Slim→새 요청 Relaxed는 기존 17개 사전 호환 검증이다. v1의 Navy/Wide→이번 Slim→새 요청 Wide는 [목표 테스트](../tests/test_inference.py)의 별도 합성 사례다.

### 검증 범위와 한계

- 구조·상태·원자성·최신성·삭제 경계의 합성 통과와 실제 모델 의미 품질·상품 추천 품질·사용자 효과를 구분한다. 실제 모델·실제 상품·참여자 연구는 별도 검증이다.
- 실제 provider의 계정 접근권한·응답 호환성은 별도로 확인해야 한다. [Responses adapter](../src/stylemate_memory/llm.py)의 strict schema·store=false·timeout·안전한 오류는 fake transport 검사와 구분해 읽는다.
- 문서 검사기는 코드 블록 밖 인라인 Markdown 링크·지원하는 제목 앵커·남아 있는 HTML 내장 원문 쌍·Issue/PR 템플릿 기본 구성을 검사한다. archive는 제외하며 이미지·참조형/HTML 링크·외부 URL·화면 품질은 검사하지 않는다.
- 현재 CI 정의는 repository-checks의 문서/템플릿 검사, memory-tests의 Python 3.11/3.14 오프라인 테스트·가상 데모다. 로컬 통과만으로 원격 CI·브랜치 보호·승인 규칙 활성화를 주장하지 않는다.
- 과거 작업 단계·테스트 개수·실행 결과는 해당 Git 커밋·PR에서 확인한다. 이 문서는 현재 실행 계약을 갱신하고 매 작업의 검사 보고서를 누적하지 않는다.

## 다음 작업

| 미구현·미검증 범위 | 필요한 확인 |
|---|---|
| 질문 루프 | v1은 구현·기본 on([ADR 0020](adr/0020-question-loop-v1.md)). 최종 카탈로그로 축 중요도 생성·팀 검토, 실제 DeepSeek 방식 선택 품질, 글 답 보강, 말과 선택 충돌 질문([#41](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/41)) |
| 상품 카탈로그 | 통합 v5.1 최신 17,438개를 별도 SQLite/Map으로 연결한다([설정 안내](specs/catalog-setup.md)). 모델 보완값 사람 검수 30개 일치율([#41](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/41)). PI 오류 분석과 보정·축 개선 제안은 [PI 수정 및 축 개선안](specs/pi-revision.md)(검토 중) |
| DeepSeek(OpenCode Go) 품질·한도 | 합성 한국어 추출 16개×2회: 검증 통과 31/32, 중앙 지연 약 3초([ADR 0011](adr/0011-use-deepseek-api-for-real-model.md)). 참가자 말투·선택 이유·FEA→PI 가설 품질과 사용량 한도는 미평가 |
| 써 보기 | 실제 DeepSeek로 요청 3~4회를 써 보고 ADR 0015의 수치·새로움 칸 비율·프로필 말투·값 라벨을 정한다 |
| 실제 의미 검색 | 모델 선정 후 관련 근거 회수·오탐·근거 완전성·삭제/재색인·비용 비교 |
| 사용자 연구 | 새 코드 전환은 [ADR 0030](adr/0030-study-conditions.md)·[공동 명세](specs/study-systems.md)가 우선이다. 아래 기존 조건/지표 구현은 새 정의의 완료가 아니다. [ADR 0025](adr/0025-rq-and-three-condition-study.md)의 3조건(B·L1·L2) 설정([#49](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/49))·지표 추출([#66](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/66))은 구현. 설문 문항·과제 뒤 의도 카드 다시 쓰기 절차 확정, 전후 카드 비교 계산(미구현), 실제 DeepSeek로 조건별 대화 확인, 시나리오·의도 카드·설문·동의서·파일럿 준비. 참여자 자료는 저장소 밖 관리 |
| Proposed ADR | 0013·0014·0015·0016·0018·0019·0020·0021·0022·0023이 Proposed다. 구현이 들어간 0013~0016은 써 보기 결과와 함께 승인·수정 여부를 정한다 |

### 지금 할 일 (2026-12-02 기준)

현재 우선 작업은 [ADR 0031](adr/0031-pipeline-and-panel-study.md)의 통합 파이프라인·패널 비교 검증이다. 공통 선호 상태·조건 경계·질문/후보 정책은 [study-systems.md](specs/study-systems.md#공통-pr에서-고정할-세부-사항)의 표로 고정했다. L1(#81)은 이 모듈을 엔진에 연결했고 L2(#82)는 시각 보완 네 경로를 붙였다. 다음은 로그·지표(#83), 실제 모델·SigLIP·카탈로그 파일럿 점검, 일반(최종) LUMI의 같은 코어 이관이다. 게시된 B 프로토타입도 이 계약에 연결하며, L1/L2 담당별 구현 뒤 [시나리오](specs/agent-scenario.md)로 교차 점검한다.

새 조건 구현은 [상위 #79](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/79)·[B #80](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/80)·[L1/공통 #81](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/81)·[L2 #82](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/82), 연구 과제·설문 운영은 [#74](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/74)·[PR #75](https://github.com/jongrionro-debug/HCI_HANDSOME/pull/75), 실제 시각 판단·추천 품질 확인은 [#56](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/56)과 연결한다. 참가자 자료·실행 DB·키는 저장소 밖에 둔다. 새 조건 구현/파일럿 검증 뒤에 연구용 버전을 고정한다.

요구별 PI 표현 범위(exact/partial/none), 부분 표현의 SigLIP 보완, 부정 요청과 미확인 결과 설명은 [공동 계약](specs/study-systems.md#요구별-pi-표현-범위와-시각-보완)을 따른다.
