# LUMI 목업 (3분 영상 녹화용)

실제 LUMI 화면(`src/stylemate_memory`의 화면 파일 그대로)에, 미리 녹화해 둔 응답을 순서대로 내보내는 목업이다.
API 키·LLM·카탈로그 DB·추가 패키지 없이 Python 3 표준 라이브러리만 쓴다. 같은 동작을 하면 매번 같은 화면이 같은 속도로 나온다.
녹화본은 `feat/lumi-polish` `dada13c`의 엔진·화면으로 만들었다.

정해진 장면만 보여 주는 녹화본이므로 실제 시스템 성능이나 배포된 웹 데모로 소개하지 않는다.

## 실행

- Windows: 이 폴더의 `run-lumi-mock.bat` 더블클릭 → 2초 뒤 브라우저가 `http://127.0.0.1:8795/`를 연다.
- macOS·Linux: 저장소 루트에서 `python3 scripts/lumi-mock/mock_server.py` 후 브라우저에서 `http://127.0.0.1:8795/`.

검은 창(터미널)에 **다음에 할 동작**이 한 줄씩 나온다. 녹화 화면 밖에 두고 대본처럼 본다.
브라우저 **F5**는 처음부터 다시, 터미널 Ctrl+C는 종료다.
기다리는 시간은 `run-lumi-mock.bat date 0.6`(더 빨리) · `--speed 1.5`(더 천천히)로 조절한다.

## 시나리오 `date` (예시, 팀 시나리오로 교체 예정)

| 순서 | 하는 일 | 화면 |
|---|---|---|
| 1 | **여성** → `데이트 때 입고 싶은 옷 찾아줘` → **상의** | 약 2~3초 뒤 4벌(블라우스·가디건·니트 2) + LUMI 한마디. 패널: "데이트 때 입고 싶은", 확인할 취향 "밝은 톤" |
| 2 | `포근한 니트가 좋겠어. 색은 아이보리 쪽으로, 로고 있는 건 빼 줘` | 약 2~3초 뒤 아이보리 니트 4벌. 패널: 스웨터·니트(꼭), 포근함, 에크루, 피하고 싶은 것 로고(꼭) |
| 3 | (선택) 패널 "밝은 톤"의 **맞아요** | 원하는 것으로 올라감 |
| 4 | 패널 "에크루" 옆 연필 → **분홍** → 저장 | 색상이 분홍으로, "바꾼 조건으로 다시 찾아볼까요?" |
| 5 | **이 조건으로 다시 찾기** | 약 2~3초 뒤 분홍 니트 4벌 |

- 문장을 조금 다르게 쳐도 말풍선에는 친 문장이 나오고 결과는 녹화본대로다.
- 순서는 지킨다. 대본에 없는 동작(하트, 다른 문장, 다른 색 선택)은 화면을 바꾸지 않는다.

## 구성

| 경로 | 역할 |
|---|---|
| `mock_server.py` | 목업 서버. 화면 파일은 저장소의 `src/stylemate_memory`에서 읽는다 |
| `scenarios/<이름>.json` | 대본: 문장, 에이전트 도구 호출, 보여 줄 상품 4개, LUMI 한마디, 기다리는 시간 |
| `tapes/<이름>.json` | 대본으로 실제 엔진을 돌려 녹화한 API 응답 |
| `images/` | 녹화본에 나오는 상품 사진(29CM 카탈로그, 연구 데모 용도) |
| `tools/engine_server.py` | 실제 엔진·카탈로그에서 모델만 대본으로 바꾼 서버(키 없음) |
| `tools/record.py`, `tools/check_mock.py` | 녹화·재생 점검(Python Playwright) |

## 새 시나리오 녹화

통합 카탈로그(`catalog.sqlite3`, 이미지 루트)와 graph 의존성이 있는 Python이 필요하다.

```sh
PYTHONPATH=src python scripts/lumi-mock/tools/engine_server.py scripts/lumi-mock/scenarios/date.json <catalog.sqlite3> <image root> 8791 /tmp/lumi-mock-rec
python scripts/lumi-mock/tools/record.py scripts/lumi-mock/scenarios/date.json http://127.0.0.1:8791 scripts/lumi-mock/tapes/date.json /tmp/lumi-mock-shots
python scripts/lumi-mock/tools/check_mock.py http://127.0.0.1:8795 /tmp/lumi-mock-check   # mock_server.py 실행 중
```

녹화 뒤 테이프에 나오는 상품 사진을 `images/<image_id>.<확장자>`로 복사한다.
화면 파일이 바뀌면 녹화본과 어긋날 수 있으므로 다시 녹화한다.
