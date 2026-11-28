# 0022 · 글이 있는 턴은 에이전트를 한 번 부르고, tool 제안을 코드가 하나씩 확인한다

- Status: Proposed
- Date: 2026-11-28
- Related Work: [agent-pipeline.md](../specs/agent-pipeline.md)(PR #44) ⑤·⑥, 2026-11-28 사용자 요청(Phase 2), 후속 [#41](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/41)
- Approval: 미승인. 사용자 요청으로 구현했다. 실제 DeepSeek 응답 품질은 확인하지 않았다
- Supersedes: [ADR 0020](0020-question-loop-v1.md) 결정 5의 "실제 모델이면 매 턴 방식 선택 LLM" 중 글이 있는 턴 부분. 글이 없는 턴의 방식 선택과 0020의 나머지는 그대로다

## 맥락

지금 코드는 글이 있는 턴에 `parse_turn`, FEA가 바뀔 때의 가설 생성, 질문 방식 선택을 각각 따로 부른다(최대 3회). [agent-pipeline.md](../specs/agent-pipeline.md)는 글이 있는 턴을 에이전트 1회로 합치고 `update_pi`·`add_impression`·`add_visual_condition`·`ask_question`·`critique`를 tool로 두기로 했다. 결과에 따라 달라지는 문장은 코드 템플릿이다.

## 결정

1. **출력은 공급자의 tool 호출 기능이 아니라 JSON 스키마 출력이다.** `{"situations": [...], "tools": [{"name", "args"}]}`를 기존 `llm.py`의 JSON 경로로 받는다. 어느 provider와 fake gateway에서도 같은 형식이다. `situations`는 parse v2와 같은 상황 사실이다(장기 기억의 상황 범위에 쓴다).
2. **parse 검증을 그대로 쓴다.** `update_pi`·`add_impression`은 parse v2 `wishes`로 바꿔 `validate_parse_v2`(원문 인용·출처 alias·금지 키·품목별 사전 값)를 통과해야 반영된다. 원문 인용이 사용자 글에 없거나 사전 밖 값이면 그 tool만 버리고 이유를 남긴다. 같은 축을 다시 `update_pi`로 말하면 이전 선호 값을 뺀다(교체).
3. **가설은 에이전트가 낸다.** `add_impression`의 `hypotheses`를 `validate_hypotheses`로 확인하고, 그 턴에는 별도 가설 호출을 하지 않는다. 한 축에 값이 2개 이상이면 기존 단어 정렬 트리거가 그대로 잡는다. 고른 사진 기반의 가설 갱신(F1)은 그대로 둔다.
4. **질문 후보는 글을 반영하기 전에 계산해 넘기고, 반영 뒤 다시 계산한다.** `ask_question`이 새 목록에도 있으면 `questions.choose`와 같은 검증(허용 방식, 근거 신호 사실 확인, 1위가 아니면 신호 필수)을 거쳐 쓰고, 없으면 규칙 결정과 `stale_candidate`를 기록한다. 규칙 결정은 항상 그림자로 남는다. 에이전트는 질문 문구(`prompt`, 120자 이내)만 쓴다.
5. **시각 조건은 저장만 한다.** `add_visual_condition`은 이해 칩과 결정 로그(`status: unchecked`)에 남고, VLM 판정 전에는 상품을 거르지 않는다. 사용자가 칩 ×로 뺄 수 있다(`adjust_intent` `visual_remove`).
6. **`critique`는 기준 이미지 조정과 같은 이동이다.** 기준 상품이 직전 화면(마지막 그리드, 열린 질문의 사진·기준)에 있고 축이 Fit·Tone·Length·Weight일 때 v3 점수 ±0.5/±1.0(Tone L* ±5/±15) 목표로 L2 soft 반영한다. 결과 문장은 템플릿이다: 그 방향 상품이 다음 화면에 있으면 "톤만 더 밝은 카디건을 찾았어요", 없으면 "그 방향으로는 더 없어요".
7. **재시도는 답 전체가 틀렸을 때 1회.** JSON·스키마·위조 인용으로 답 전체가 실패하면 같은 입력으로 1회 다시 부르고, 또 실패하면 기존 pending 처리와 규칙 결정으로 간다. provider 오류(시간 초과 등)는 다시 부르지 않는다. 개별 tool 거절은 재시도하지 않는다.
8. **모든 모델 호출을 결정 로그에 남긴다.** 턴마다 `question_log`에 `llm_call`(종류: agent·agent_retry·choose·parse·hypotheses·clarify·situation_link, 응답 시간 ms, 성공 여부)과 `agent`(채택·거절 tool과 이유)를 남긴다. 숫자 상한은 두지 않는다.
9. **에이전트는 실제 provider에서만 켠다.** fake·스크립트 gateway(`FakeModelGateway` 하위 클래스)는 기존 `parse_turn`과 규칙 선택을 그대로 쓴다. 테스트는 `agent = True`로 켠다.

## 대안

- **DeepSeek tool 호출 기능을 쓴다**: OpenCode Go 경로는 JSON 모드만 확인됐고, provider마다 형식이 다르다. 같은 JSON 경로가 fake gateway 테스트와 검증 재사용에 유리하다.
- **parse 검증을 새로 만든다**: 인용·alias·금지 키 규칙이 두 갈래가 된다. 변환해서 한 경로를 지킨다.
- **에이전트 출력 전체를 재시도한다(tool 하나가 틀려도)**: 호출이 늘고 맞는 tool까지 버린다. 거절은 tool 단위로 한다.
- **시각 조건을 바로 필터로 쓴다**: 확인 수단(VLM)이 없어 사실과 다른 제외가 생긴다. Phase 4까지 표시만 한다.

## 영향

- 글이 있는 턴의 모델 호출이 기본 1회(답 전체 실패 시 2회)다. 글이 없는 턴은 후보·방식이 2개 이상일 때만 방식 선택 1회다. F4의 값 귀속 질문(`clarify`)과 F1 가설 갱신은 기존 조건에서 추가로 부를 수 있고, 둘 다 로그에 남는다.
- `graph_view`에 `notices`(이번 턴 결과 문장)와 `visual_conditions`가 생겼다. 채팅형 화면(Phase 3)이 읽는다.
- 검증: `tests/test_agent.py`(tool별 통과·거절, 인용 없는 PI 거절, 교체, 가설→단어 정렬, 시각 조건 칩, critique 이동과 결과 문장, `stale_candidate`, 근거 신호 없는 선택 거절, 재시도 1회, provider 오류 미재시도, fake 경로 유지, 호출 로그). 실제 DeepSeek의 tool 출력 품질·거절률·응답 시간은 확인하지 않았다.
