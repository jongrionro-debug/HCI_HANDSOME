# LUMI · HCI_HANDSOME

LUMI는 대화·이미지 선택으로 의류 선호를 구체화하고 상품을 탐색하는 패션 추천 연구 프로젝트다. 새 연구는 일반 LLM 쇼핑(B), FEA·PI·SigLIP 통합 추천(L1), 동일 코어와 편집 패널(L2)을 비교한다.

현재 구현·동작·실행·검증의 유일한 문서 정본은 [docs/project.md](docs/project.md)다. 과거 결정과 승인·대체 관계는 [docs/adr/](docs/adr/), 개발 작업 규칙은 [AGENTS.md](AGENTS.md)에서 관리한다. 연구 설계 원문인 중간보고서와 현재 구현의 범위도 project.md에서 구분한다.

## 연구 질문

**RQ1. 의도 추정 구조화 모듈은 패션 아이템 추천 성능을 향상 시키는가?** (B ↔ L1)

**RQ2. 의도 해석 패널은 사용자의 자기 선호 이해와 시스템 사용에 대한 통제감을 향상시키는가?** (L1 ↔ L2)

[확정 RQ와 비교·평가 범위](docs/specs/research-questions.md)를 별도 문서로 제공한다.

## 최신 DB 연결

현재 데이터는 **`lumi-pi-unified 2.zip`의 17,438개 상품·이미지**다. [압축 해제 → SQLite/Map → SigLIP 준비 → B·L1·L2 실행 안내](docs/specs/catalog-setup.md)를 따른다. 기존 소규모 임베딩 Release만으로 새 L1/L2를 실행할 수 없다. 원본 ZIP·이미지·실행 DB는 팀 공유 파일로 별도 전달한다.

## 최종 LUMI 작업 버전

`main`(작업 브랜치 `feat/lumi-polish`)에서 최종 LUMI를 사용할 수 있다. 실행 명령은 [최종 LUMI 앱 실행](docs/specs/catalog-setup.md#5-최종-lumi-앱-실행)을 따른다. 기존 [graph/chat 실행 설정](docs/project.md#로컬-실행)에 `LUMI_APP=on`을 추가하는 방식이다. 조건을 지정하지 않으면 L2와 같은 추천 코어·편집 패널을 사용한다. 시작 화면에서 성별과 찾는 옷을 입력하고, 이해한 것 패널을 수정한 뒤 **이 조건으로 다시 찾기**로 새 추천을 받는다. [최신 DB 연결](docs/specs/catalog-setup.md)의 카탈로그·이미지·SigLIP과 실제 모델 설정이 필요하다.

## B·L1·L2 팀 구현 시작

**B 쇼핑 에이전트 프로토타입을 실행할 수 있다.** [B 실행 안내](docs/project.md#b-쇼핑-에이전트-써-보기)에 따라 상품 DB·이미지와 로컬 API 키를 연결한다. B는 원문 검색·사진 확인·LLM 비교/추천을 사용하며 FEA·PI·SigLIP은 사용하지 않는다.

현재 연구 설계는 `pipeline-panel-1`이다. `?condition=L1`은 전체 추천 코어, `?condition=L2`는 동일 코어와 조회·편집 패널이다. 게시 상태와 실제 API 검증은 [현재 구현](docs/project.md)에서 구분한다.

1. [B·L1·L2 공동 구현 명세](docs/specs/study-systems.md): 조건표·입출력·점수 대신 값/상태/근거·담당/브랜치·완료 기준
2. [공통 파이프라인](docs/specs/agent-pipeline.md): LLM 제안과 코드 검증·선호 갱신·질문·시각 보완
3. [동일 점검 시나리오](docs/specs/agent-scenario.md): 한 대화와 반례를 세 조건에서 교차 확인
4. [현재 코드와 목표의 차이](docs/project.md#현재-구현과-새-설계의-차이) · [결정 이유, ADR 0030](docs/adr/0030-study-conditions.md)

구현 작업은 [상위 #79](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/79) 아래 [B #80](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/80) · [L1/공통 코어 #81](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/81) · [L2 #82](https://github.com/jongrionro-debug/HCI_HANDSOME/issues/82)로 나눴다. 담당 계정은 아직 미배정이다.

세 조건은 같은 저장소의 조건 프로필로 실행한다. L1/L2는 같은 구조화 코어를 공유하고, L2에만 이해 패널을 제공한다. 모델·카탈로그·기본 UI는 공통이며 장기 기억은 사용하지 않는다. [ADR 0031](docs/adr/0031-pipeline-and-panel-study.md)을 따른다.

## 시작하기

- [현재 시스템](docs/project.md#현재-시스템): graph 엔진 흐름·구현 범위·질문 루프
- [메모리 계약](docs/project.md#메모리-실행-계약) · [Feature Map](docs/project.md#feature-map): PI 축과 실행 사전 `lumi-pi-v5.1`(상·하의·아우터·스커트), FEA 30개 태그
- [로컬 실행](docs/project.md#로컬-실행): 외부 DB·상품·이미지 설정과 시작 명령
- [검증](docs/project.md#오프라인-실행과-검증): 오프라인·브라우저 검사와 한계
- [연구와 평가](docs/project.md#연구와-평가): RQ·3조건 실험 설계([ADR 0030](docs/adr/0030-study-conditions.md), 과제/설문 운영은 ADR 0025·#74·#75)
- [다음 작업](docs/project.md#다음-작업): 미구현·미검증 범위

폐기한 설명 HTML·중복 문서와 지운 실행 경로는 Git 이력에서 확인한다. 실행 화면인 `src/stylemate_memory/consumer.html`은 앱 자원이다.

## 검증

```sh
python3 scripts/check_repository.py
git diff --check
```

기능별 오프라인 검사·브라우저 검사와 실제 품질의 구분은 [현재 검증 안내](docs/project.md#오프라인-실행과-검증)를 따른다.

## 문서

[문서 안내](docs/README.md) · [현재 프로젝트](docs/project.md) · [작업 규칙](AGENTS.md) · [결정 기록](docs/adr/README.md)

작업 요청은 [Issue 템플릿](.github/ISSUE_TEMPLATE/task.yml), 변경·검증 결과는 [PR 템플릿](.github/pull_request_template.md)을 사용한다.
