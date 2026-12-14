# 최신 통합 카탈로그로 B·L1·L2 실행하기

2026-12-02 사용자가 최신 DB로 지정한 **`lumi-pi-unified 2.zip`**을 사용한다. ZIP에는 SQLite가 아니라 완성된 상품·PI JSONL, 사전 설명, 보고서, 상품별 대표 이미지가 들어 있다. 이를 실행용 SQLite와 상품 Map으로 변환한다. 이 절차는 재크롤링이나 유료 LLM 보완을 하지 않는다.

## 데이터 버전과 준비물

| 항목 | 값 |
|---|---|
| 파일 | `lumi-pi-unified 2.zip` (파일명의 공백 포함) |
| 파일 크기 | 7,285,770,055 bytes |
| ZIP SHA-256 | `6533c0f2a50b0fdb9b988e25a0231d032776803680ed461e5b7ece360e15b24c` |
| 상품·이미지 | 각각 17,438개, 중복 상품 ID·누락된 이미지 참조 없음 |
| 품목 | 상의 6,037 · 하의 3,603 · 아우터 6,000 · 스커트 1,798 |
| 사전 | `lumi-pi-v5.1`, 13축(Brand 포함), FEA 30개 태그 |
| 기존 로컬 데이터 대비 | 11,202개 유지 + 6,236개 추가. 기존 상품의 PI 값은 동일 |

ZIP 원본은 팀 공유 경로에서 별도로 받는다. Git에는 상품 원본·이미지·ZIP·SQLite·벡터를 올리지 않는다. 실행 사전의 값·분포와 이 안내만 관리한다. 파일명이나 PI 버전만으로 데이터 동일성을 판단하지 않고 SHA-256을 확인한다.

Python 3.11+와 현재 `main`, 팀 공유 ZIP이 필요하다. B는 `graph,shopping`, L1/L2는 추가로 `vision` 의존성과 SigLIP 이미지·텍스트 모델이 필요하다. 실제 대화 API 설정은 [기존 실행 안내](../project.md#b-쇼핑-에이전트-써-보기)를 따른다. API 키를 문서나 Git에 적지 않는다.

## 1. 저장소 밖의 새 경로에 압축 해제

다음은 macOS/Linux 예시다. `LUMI_ARCHIVE`는 실제 다운로드 위치로 바꾼다. 기존 카탈로그나 실행 중인 DB 위에 덮어쓰지 않는다. 아래 셸은 저장소 루트에서 실행한다.

```sh
set -eu
LUMI_PY="${LUMI_PY:-$HOME/.venvs/lumi-graph/bin/python}"
LUMI_ARCHIVE="$HOME/Downloads/lumi-pi-unified 2.zip"
LUMI_CATALOG_ROOT="$HOME/Documents/LUMI-data/unified-2"

shasum -a 256 "$LUMI_ARCHIVE"
# 위 표의 SHA-256과 같은 파일인지 확인한 후 진행
mkdir -p "$HOME/Documents/LUMI-data"
mkdir "$LUMI_CATALOG_ROOT"
unzip -q "$LUMI_ARCHIVE" -d "$LUMI_CATALOG_ROOT"
```

압축 안의 `data/`를 그대로 유지한다. 이미지 root는 ZIP을 푼 루트가 아니라 **`<새 경로>/data/images`**다. 그 아래 `lumi-pi-unified/29cm-상품ID.jpg` 등의 파일이 있어야 한다. 기존 폴더를 재사용하면 이전 가져오기 조각·이미지·DB가 섞일 수 있으므로 다른 빈 경로를 선택한다.

## 2. 실행 형식 변환·가져오기·Map 생성

이미 있는 PI를 내보내는 `--export-runtime`을 사용한다. 옵션 없이 원본 수집 패키지에서 다시 빌드하거나 `fill_pi_unified.py`로 LLM을 다시 호출하지 않는다. 현재 Git의 사전은 이 17,438개 데이터에서 재생성되어 있으며, 스커트 `Length=Knee`와 새 브랜드/분포를 포함한다.

```sh
"$LUMI_PY" -m pip install -e '.[graph,shopping]'
"$LUMI_PY" scripts/build_lumi_pi_unified.py \
  --data "$LUMI_CATALOG_ROOT/data" --export-runtime
"$LUMI_PY" scripts/sync_feature_registry.py

export PYTHONPATH=src
export STYLEMATE_CATALOG_DB="$LUMI_CATALOG_ROOT/catalog.sqlite3"
export STYLEMATE_IMAGE_ROOT="$LUMI_CATALOG_ROOT/data/images"
export STYLEMATE_REGISTRY=lumi-pi-v5.1
export STYLEMATE_DB="$LUMI_CATALOG_ROOT/import-run.sqlite3"

for part in "$LUMI_CATALOG_ROOT"/data/catalog/lumi-pi-v5.1-import-*.jsonl; do
  "$LUMI_PY" -m stylemate_memory.cli catalog-import --provider fake --file "$part" \
    >> "$LUMI_CATALOG_ROOT/import.log"
done
"$LUMI_PY" -m stylemate_memory.cli catalog-map --provider fake \
  > "$LUMI_CATALOG_ROOT/catalog-map.log"
```

가져오기 조각은 5개다. `catalog-import`는 원문·이미지 참조를, `catalog-map`은 출처를 보존한 실행용 상품 PI를 만든다. 모델로 추론된 상품 PI는 `inferred`를 유지하며 사람 검수값으로 바꾸지 않는다. 임포트용 `STYLEMATE_DB`와 상품 `STYLEMATE_CATALOG_DB`는 서로 다른 파일이어야 한다.

준비가 끝나면 개수와 무결성을 확인한다.

```sh
"$LUMI_PY" - <<'PY'
import os, sqlite3
from contextlib import closing
from pathlib import Path
path = Path(os.environ['STYLEMATE_CATALOG_DB']).resolve()
with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
    products = db.execute('select count(*) from catalog_products').fetchone()[0]
    maps = db.execute('select count(*) from catalog_products where map_json is not null').fetchone()[0]
    images = db.execute('select count(*) from catalog_images where active=1').fetchone()[0]
    integrity = db.execute('pragma integrity_check').fetchone()[0]
assert (products, maps, images, integrity) == (17438, 17438, 17438, 'ok')
print(products, maps, images, integrity)
PY
```

## 3. L1·L2용 SigLIP 이미지 벡터 준비

**B는 이 단계가 필요 없다.** L1/L2는 같은 모델·벡터 파일을 사용한다. 이전 9,202개/10,202개 Release 파일만으로는 새 카탈로그의 전 이미지 준비 검사를 통과하지 못한다.

```sh
"$LUMI_PY" -m pip install -e '.[graph,shopping,vision]'
export STYLEMATE_IMAGE_EMBEDDINGS="$LUMI_CATALOG_ROOT/siglip2-so400m-256.npz"
"$LUMI_PY" scripts/build_image_embeddings.py \
  --catalog-db "$STYLEMATE_CATALOG_DB" --image-root "$STYLEMATE_IMAGE_ROOT" \
  --out "$STYLEMATE_IMAGE_EMBEDDINGS" --batch 16 --reuse
```

최초에는 로컬 Hugging Face 캐시에 SigLIP 모델을 준비해야 한다. 이후 캐시가 있는 환경에서는 `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1`로 모델 다운로드 없이 실행할 수 있다. 이미지 인코딩은 로컬 연산이며 외부 대화 API를 호출하지 않는다. 준비된 전체 벡터를 팀에 별도 공유할 수도 있지만 모델·카탈로그 이미지의 버전/해시를 함께 유지한다.

기존 캐시를 재사용하려면 위 명령에 `--reuse-from <기존.npz>`를 추가한다. 이미지 **SHA-256과 모델이 같은 벡터만** 재사용하며, 새 DB에서 이미지 버전 번호가 다시 1이 됐다는 이유로 재사용하지 않는다. 해시가 없는 구형 NPZ는 그 벡터를 만들 때 사용한 **원래 카탈로그**를 `--reuse-catalog-db <기존-catalog.sqlite3>`로 함께 지정해야 한다. 새 카탈로그를 이 옵션에 지정하면 안 된다. 증명할 수 없으면 새로 인코딩한다.

기본 20배치마다 결과를 원자적으로 저장한다. 중단된 경우 같은 출력에 `--reuse`로 이어간다. `--limit` 결과와 중간 체크포인트는 전체 완료가 아니다. 최종 17,438개 이미지·벡터, 1,152차원, 텍스트 인코더 준비를 확인한다. 두 구조화 조건은 준비되지 않은 상태로 정상 추천을 시작하지 않는다.

## 4. 세 조건 실행

각 터미널에서 위의 공통 변수와 실제 대화 API 환경을 설정한다. 동일한 카탈로그·이미지·모델 설정을 사용하고, 사용자 대화 DB는 조건별 새 파일로 나눈다. 아래 OpenCode 예시는 로컬에서 `OPENCODE_API_KEY`, `STYLEMATE_MODEL`, `STYLEMATE_OPENCODE_ENDPOINT`를 설정했다는 전제다.

```sh
export LUMI_REVIEW_DB_ROOT="$LUMI_CATALOG_ROOT/review-p01"
mkdir -p "$LUMI_REVIEW_DB_ROOT"
export STYLEMATE_UI=chat
export STYLEMATE_AGENT=on
export STYLEMATE_IMAGE_EMBEDDINGS="$LUMI_CATALOG_ROOT/siglip2-so400m-256.npz"

# 터미널 1: 일반 LLM 쇼핑, FEA/PI/SigLIP/패널 미사용
LUMI_STUDY_CONDITION=B STYLEMATE_DB="$LUMI_REVIEW_DB_ROOT/B.sqlite3" \
  "$LUMI_PY" -m stylemate_memory.consumer --provider opencode-go \
  --model "$STYLEMATE_MODEL" --endpoint "$STYLEMATE_OPENCODE_ENDPOINT" --port 8780

# 터미널 2: FEA+PI+SigLIP 공통 코어
LUMI_STUDY_CONDITION=L1 STYLEMATE_DB="$LUMI_REVIEW_DB_ROOT/L1.sqlite3" \
  "$LUMI_PY" -m stylemate_memory.consumer --provider opencode-go \
  --model "$STYLEMATE_MODEL" --endpoint "$STYLEMATE_OPENCODE_ENDPOINT" --port 8781

# 터미널 3: 동일 코어 + 의도 해석 패널
LUMI_STUDY_CONDITION=L2 STYLEMATE_DB="$LUMI_REVIEW_DB_ROOT/L2.sqlite3" \
  "$LUMI_PY" -m stylemate_memory.consumer --provider opencode-go \
  --model "$STYLEMATE_MODEL" --endpoint "$STYLEMATE_OPENCODE_ENDPOINT" --port 8782
```

접속 주소는 [B](http://127.0.0.1:8780/?condition=B), [L1](http://127.0.0.1:8781/?condition=L1), [L2](http://127.0.0.1:8782/?condition=L2)다. 이 주소는 각 팀원의 로컬 실행 주소이며 공용 웹 호스팅이 아니다.

카탈로그를 바꿨을 때는 세 조건의 서버를 모두 다시 시작하고 **새 대화 DB/새 대화**를 사용한다. 기존 연구 세션이나 원래 DB를 삭제하지 않는다. 카탈로그가 다른 실험 결과를 같은 버전의 결과처럼 섞지 않는다. 기존 사용자 환경으로 돌아가려면 이전 카탈로그·이미지·벡터·대화 DB 경로를 함께 복원한다.

## 5. 최종 LUMI 앱 실행

1~3단계의 공통 변수와 실제 대화 API 환경(`OPENCODE_API_KEY`, `STYLEMATE_MODEL`, `STYLEMATE_OPENCODE_ENDPOINT`)을 설정한 터미널에서 실행한다. 대화 DB는 연구 조건과 다른 새 파일을 쓴다.

```sh
export STYLEMATE_UI=chat
export STYLEMATE_AGENT=on
export STYLEMATE_IMAGE_EMBEDDINGS="$LUMI_CATALOG_ROOT/siglip2-so400m-256.npz"
export STYLEMATE_REASONING_EFFORT=none   # 응답 지연을 줄인다. 지원하지 않는 게이트웨이에서는 빼고 실행
export HF_HUB_OFFLINE=1                  # SigLIP 텍스트 인코더를 한 번 받아 둔 뒤
LUMI_APP=on LUMI_STUDY_CONDITION=L2 STYLEMATE_DB="$LUMI_CATALOG_ROOT/lumi-app.sqlite3" \
  "$LUMI_PY" -m stylemate_memory.consumer --provider opencode-go \
  --model "$STYLEMATE_MODEL" --endpoint "$STYLEMATE_OPENCODE_ENDPOINT" --port 8790 --lan
```

노트북에서는 [http://127.0.0.1:8790](http://127.0.0.1:8790)으로 접속한다. 같은 Wi-Fi의 휴대폰은 서버가 시작할 때 출력하는 `http://<노트북 사설 IP>:8790` 주소로 접속한다. `--lan`은 기기마다 대화를 분리하지만 로그인이 없어 같은 망의 누구나 쓸 수 있고 모델 비용이 든다. 휴대폰 없이 혼자 쓸 때는 `--lan`을 뺀다. 서버를 켠 뒤 상품 정보를 한 번 읽는 데 약 13초가 걸리며 이후 검색은 이 정보를 공유한다.

[연구 질문](research-questions.md) · [조건 계약](study-systems.md) · [원자료·PI 수집 계약](crawling.md)
