# 결정 기록

ADR은 구조·계약·운영·연구 방향에 오래 영향을 주는 선택의 **이유**를 남긴다. 현재 동작은 [project.md](../project.md), 작업은 Issue, 변경과 검증은 PR에서 확인한다. 작은 수정마다 ADR을 만들지 않는다.

## 이름과 수명

- 파일명: `NNNN-short-title.md`. 기존 최대 번호 다음의 4자리 숫자와 소문자 영문·숫자·하이픈을 사용한다. 삭제된 번호도 재사용하지 않는다.
- 상태: `Proposed`, `Accepted`, `Superseded`. 과거 ADR의 기존 표기는 그대로 읽는다. 승인 근거 없이 `Accepted`로 쓰지 않는다.
- 기존 결정이 바뀌면 새 ADR에서 대체 범위를 적고, 이전 ADR에는 상태와 후속 링크를 남긴다. 일부만 바뀌면 기존 결정 전체가 폐기된 것처럼 표시하지 않는다.
- 승인된 본문의 당시 근거·수치를 소급 수정하지 않는다. 문서 이동에 따른 링크 정정과 상태·대체 관계 갱신은 가능하다.
- 같은 결정을 PR에 다시 풀어 쓰지 않고 ADR을 연결한다. Issue·PR 번호는 실제로 있을 때만 적는다.

## 새 결정의 형식

```md
# NNNN · 결정 제목

- Status: Proposed / Accepted / Superseded
- Date: YYYY-MM-DD
- Related Work: 요청 또는 실제 Issue·PR
- Approval: 승인 근거와 날짜, 미승인 시 미승인
- Supersedes: 없음 또는 이전 ADR과 대체 범위

## 맥락
문제·요구사항·제약

## 결정
선택과 적용 범위

## 대안
검토한 대안과 채택하지 않은 이유

## 영향
이점·비용·위험·후속 작업·검증 방법
```

## 기록

- [0001 · 요청 범위·사용자 동의와 삭제 경계](0001-memory-boundaries.md)
- [0002 · 로컬 메모리 프로토타입의 저장·검증·조회](0002-memory-prototype-storage.md)
- [0003 · 소비자용 쇼핑 메모리와 목표 feature 프로토타입](0003-consumer-shopping-prototype.md)
- [0004 · Park et al. (2025) Feature Map 차용](0004-adopt-park-2025-feature-map.md)
- [0005 · 근거와 해석을 분리하는 장단기 메모리](0005-evidence-linked-memory.md)
- [0006 · FEA→PI 가설을 이미지 비교로 구체화](0006-fea-to-pi-hypothesis-comparison.md)
- [0007 · 이미지 선택과 선택 이유의 동시 접수 및 종료 후 장기 동의](0007-joint-feedback-and-end-consent.md)
- [0008 · 현재 구현 문서 단일화와 결정 기록 분리](0008-current-implementation-source-of-truth.md)
- [0009 · 세 저장소의 맥락 문서 경로와 역할을 통일한다](0009-common-context-layout.md)
- [0010 · PI value를 수집한 상품 데이터에서 확정한다](0010-derive-pi-values-from-collected-products.md)
- [0011 · 실제 모델 provider로 DeepSeek API를 사용한다](0011-use-deepseek-api-for-real-model.md)
- [0012 · 29CM 완전 채움 상품으로 수집 기반 실행 사전(lumi-29cm-v1)을 만든다](0012-collected-29cm-value-dictionary.md)
- [0013 · LangGraph 기반 의도 순환 추천으로 흐름 제어를 재구성한다](0013-langgraph-intent-loop.md)
- [0014 · 29CM와 Shopify 크롤링 상품으로 PI v2(11축) 카탈로그를 만든다](0014-crawled-catalog-pi-v2.md)
- [0015 · 상의 첫 빌드: 동의한 기억으로 시작하고 종료 요약에서 다시 동의받는다](0015-top-memory-warm-start.md)
- [0016 · PI v3: 축마다 저장 값과 대화 라벨을 분리하고 값의 형태를 나눈다](0016-pi-v3-value-shapes.md)
- [0017 · 질문 설계를 저장소 안 작업 공간과 파트별 브랜치로 진행한다](0017-question-design-research-workspace.md)
- [0018 · PI v4: 남성 아우터 품목군을 더한다](0018-pi-v4-outer.md)
- [0019 · PI v5: 스커트 품목군을 더한다](0019-pi-v5-skirt.md)
- [0020 · 질문 루프 v1: 방식 6개, 강도 단계 반영, 규칙+LLM 방식 선택을 기본으로 켠다](0020-question-loop-v1.md)
- [0021 · 통합 PI map v5.1을 실행 사전과 카탈로그로 쓴다](0021-pi-v5-1-runtime.md)
- [0022 · 글이 있는 턴은 에이전트를 한 번 부르고, tool 제안을 코드가 하나씩 확인한다](0022-agent-single-call.md)
- [0023 · 소비자 화면을 채팅형으로 바꾸고 추천은 서버가 4장만 발행한다](0023-chat-ui.md)
- [0024 · 채팅 화면은 대화마다 독립이고 장기 기억을 쓰지 않는다](0024-chat-single-session.md)
- [0025 · RQ를 가설 질문과 이해 패널로 다시 잡고, 기능을 하나씩 더하는 3조건으로 평가한다](0025-rq-and-three-condition-study.md)
- [0026 · Phase 4 이미지 판단은 SigLIP2 임베딩으로 하고, 채팅 질문 부담을 줄인다](0026-siglip2-vision.md)
- [0027 · 말로 못 하는 느낌은 사진과 말한 느낌으로 배우고 PI로 번역하지 않는다 (느낌 층, Proposed)](0027-vibe-layer.md)

- [0030 · 팀별 B·L1·L2 구현은 공통 계약과 근거 기반 선호 상태를 따른다](0030-study-conditions.md)

- [0031 · 전체 추천 파이프라인과 편집 가능한 이해 패널의 효과를 분리한다](0031-pipeline-and-panel-study.md)

- [0032 · 패널 편집은 조용히 저장하고 다음 대화에서 사용한다](0032-silent-panel-edits.md)

- [0033 · 요구별 PI 표현 범위와 확정 연구 질문](0033-requirement-coverage-and-research-questions.md)

- [0034 · 최신 통합 패키지 17,438개를 공통 데이터로 사용](0034-latest-unified-catalog.md)
- [0036 · 최종 앱의 명시적 품목 변경은 공통 요구를 이어받은 새 요청으로 연결한다](0036-explicit-category-continuation.md)
