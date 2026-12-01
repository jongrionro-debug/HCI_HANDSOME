# 0025 · RQ를 가설 질문과 이해 패널로 다시 잡고, 기능을 하나씩 더하는 3조건으로 평가한다

- Status: Accepted (RQ·3조건 설계). 문항·시간·인원은 파일럿 전에 정한다. 결정 5(심어 둔 오해)는 2026-12-01 사용자 결정으로 쓰지 않는다
- Date: 2026-11-30 (main 반영 2026-12-01)
- Related Work: 2026-11-30 사용자 요청(포스터·CHI 제출을 위한 RQ 재설정과 실험 설계), [#53](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/53), [ADR 0024](0024-chat-single-session.md)
- Approval: 2026-11-30 사용자가 채팅에서 RQ1(FEA→PI 가설 질문)·RQ2(이해 패널)와 B·L1·L2 3조건 설계로 진행하기로 했고, 2026-12-01 "RQ를 이미 다시 잡았다"며 이 두 RQ로 간다고 확정했다
- Supersedes: [중간보고서](../sources/Team4_mid-term_report.pdf) 2장·4~5장의 RQ1(Memory reflection and user control)·RQ2(Taste expression and specification)와 ChatGPT+Musinsa Baseline 평가 계획. 보고서 원문은 보존하고 시스템 설계(3장)와 메모리 계약은 바꾸지 않는다

## 맥락

보고서의 RQ는 장·단기 메모리와 표현을 함께 다뤄 포스터 범위에 비해 크다. 또 Baseline(ChatGPT+Musinsa)은 LLM·상품 풀·UI·검색 방식이 모두 달라 효과가 어느 기능에서 왔는지 말할 수 없고, RQ가 둘인데 비교 대상이 하나라 둘을 나눠 증명할 수 없다.

LUMI의 핵심 주장은 두 가지다. ① 에이전트가 추상적인 말(FEA)을 몰래 확정하지 않고 PI 가설로 세워 이미지 대조·질문으로 확인하면 의도에 맞는 추천이 나온다(시스템이 먼저 움직임). ② 에이전트가 지금까지 이해한 것을 우측 패널(「지금까지 이해한 것」: 꼭·확인함·추정, 출처)로 보여 주고 사용자가 빼기·고정·추정 확인으로 직접 고치면 오해를 바로잡고 주도권을 갖는다(사용자가 먼저 움직임).

## 결정

1. **RQ를 둘로 다시 잡는다.**
   - **RQ1.** How does hypothesis-driven elicitation — translating users' abstract expressions (FEA) into tentative product-attribute hypotheses (PI) and verifying them through image contrasts and questions — help users specify their intent and receive recommendations that match it?
     (추상적인 표현을 PI 가설로 바꾸고 이미지 대조·질문으로 확인하는 방식이 원하는 것을 구체화하고 의도에 맞는 추천을 받는 데 어떻게 돕는가)
   - **RQ2.** How do users inspect and steer the agent's understanding through an editable intent panel (must / confirmed / inferred), and does it help them detect and correct misinterpretations with a sense of control?
     (에이전트가 이해한 것을 패널에서 보고 직접 고칠 수 있을 때 오해를 발견·수정하고 통제감을 느끼는가)
2. **외부 Baseline 대신 같은 LUMI에서 기능을 하나씩 더하는 3조건 참가자 내 설계로 비교한다.** 세 조건은 LLM(DeepSeek)·카탈로그(`lumi-pi-v5.1`)·이미지 임베딩([ADR 0026](0026-siglip2-vision.md))·채팅 화면 틀·추천 4장·후보함·과제 시간이 같다.

   | 조건 | 구성 | 비교 |
   |---|---|---|
   | **B** 기본 대화형 추천 | 글을 PI로 바꿔 바로 반영한다. FEA→PI 가설은 묻거나 보여 주지 않고 "원함" 강도로 바로 반영한다. 글로만 다시 요청한다. 질문·이미지 대조 귀속·이해 패널 없음 | — |
   | **L1** 가설 질문 | B + 가설 질문(이미지 대조·사진 선택지·글 선택지)과 이미지 선택의 대조 귀속. 이해 패널은 숨긴다 | RQ1: B ↔ L1 |
   | **L2** LUMI 전체 | L1 + 우측 이해 패널(꼭·확인함·추정, 빼기·고정·추정 확인) | RQ2: L1 ↔ L2 |

3. **메모리는 모든 조건에서 끈다.** 선호 기억 불러오기(warm start)와 종료 요약의 동의 단계를 쓰지 않는다. 채팅 화면은 [ADR 0024](0024-chat-single-session.md)로 이미 장기 기억을 쓰지 않으므로 세 조건 모두 이 동작을 그대로 쓴다. 메모리 기능과 동의·삭제 계약([ADR 0001](0001-memory-boundaries.md)·[0007](0007-joint-feedback-and-end-consent.md)·[0015](0015-top-memory-warm-start.md))은 시스템에 남고 이번 연구에서 평가하지 않는다.
4. **과제:** 상의 품목, 상황 시나리오 3개(예: 출근·데이트·여행). 과제마다 시작 전에 의도 카드(자유 서술 + 꼭/원함 항목)를 쓴다. 조건×시나리오는 라틴 방격으로 배정하고 조건 순서를 교차 균형화한다. 참가자는 온라인 패션 구매 경험이 있는 성인 18 또는 24명(6의 배수)이다.
5. **심어 둔 오해(seeded misinterpretation):** 세 조건 모두 같은 시점(예: 두 번째 에이전트 턴 뒤)에 의도 카드에 없는 PI 값 하나를 "꼭"으로 넣는다. B·L1에서는 추천 결과와 에이전트의 말로만, L2에서는 패널에도 보인다. 과제 뒤 디브리핑으로 알리고, 동의서에 시스템 오류가 일부러 포함될 수 있음을 적는다. (2026-12-01 정정: 사용자 결정으로 오해 주입은 하지 않는다. #65로 넣었던 구현은 제거했다.)
6. **측정:**
   - RQ1(주): 최종 선택 상품의 의도 적합도(참가자 평정, 의도 카드의 꼭/원함 PI를 최종 상품의 카탈로그 PI가 만족한 비율), 원하는 스타일의 구체화, 이해받는 느낌, 표현 부담(Raw NASA-TLX). 보조: 가설 확인·기각 비율, 수렴까지 턴 수(결정 로그).
   - RQ2(주): 심어 둔 오해의 발견률과 수정까지 걸린 시간·턴. 통제감·투명성·신뢰 문항. 보조: L2 패널 조작 로그(빼기·고정·추정 확인 횟수와 시점). (2026-12-01 정정: 오해 주입을 하지 않으므로 발견률·수정 시간 대신 쓸 RQ2 주 지표를 다시 정해야 한다. 미정.)
   - 세 조건 공통: SUS, 과제 뒤 짧은 인터뷰.
7. **분석:** 계획한 비교는 B↔L1(RQ1)과 L1↔L2(RQ2) 두 개다. 대응 검정(Wilcoxon 부호 순위, 발견률은 McNemar)과 효과크기를 보고하고 측정 묶음마다 Holm 보정한다. 인터뷰는 주제 분석으로 보조한다.

## 대안

- **ChatGPT+Musinsa Baseline(보고서 원안)**: 생태적 타당도는 높지만 LLM·상품 풀·UI가 모두 달라 질문·패널 어느 쪽의 효과인지 분리할 수 없다. 채택하지 않았다.
- **2조건(B ↔ L2)**: 가볍지만 RQ1과 RQ2를 나눌 수 없다.
- **2×2 요인(질문 유무 × 패널 유무)**: 두 기능의 상호작용까지 보지만 조건이 4개라 포스터 규모에 무겁다.
- **B에서 가설을 "꼭"으로 확정**: 비교 대상을 지나치게 약하게 만든다. "원함"으로 반영한다.

## 영향

- 보고서의 RQ·Baseline·과제(자유·상황 요청 2회, 평소 취향 등록)·측정 대응 문항은 이 ADR로 대체된다. [project.md](../project.md) 연구 절과 [AGENTS.md](../../AGENTS.md)의 기준 문장을 함께 고친다.
- 구현이 필요하다: 조건 B·L1을 켜는 실험 조건 설정, 오해 주입, 결정 로그에서 RQ별 지표를 뽑는 추출 스크립트, 조건별 브라우저 검사. 화면·계약의 기본값(L2)은 바뀌지 않는다. (2026-12-01 정정: 조건 설정은 #49, 지표 추출은 #66으로 main에 구현했다. 오해 주입(#65)은 넣었다가 사용자 결정으로 제거했다. `feat/agent-v2` 브랜치의 이전 구현은 합치지 않았다. 현재 상태는 [project.md](../project.md) 연구 절.)
- 연구 준비가 필요하다: 시나리오·의도 카드·설문 문항 확정, 동의서·디브리핑, 파일럿. 참여자 자료는 저장소 밖에 둔다.
- 위험: 조건 순서 학습 효과(교차 균형화로 줄임), 심어 둔 오해의 윤리(디브리핑), 실제 DeepSeek 가설 품질이 낮으면 L1·L2 효과가 가려질 수 있다(파일럿에서 확인).