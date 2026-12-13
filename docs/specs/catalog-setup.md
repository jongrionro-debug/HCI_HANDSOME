# 최신 통합 카탈로그로 B·L1·L2 실행하기

현재 데이터는 29CM 전체본 **`lumi-full`**(31,053개)에서 대표 이미지가 0바이트 값으로 채워진 상품 2,101개를 뺀 **28,952개**다([ADR 0035](../adr/0035-full-catalog-28952.md)). 2026-12-13 VibeHub 배포 앱과 같은 데이터다. `lumi-full`에는 SQLite가 아니라 완성된 상품·PI JSONL, 가져오기 조각, 실행 사전, 상품별 대표 이미지가 들어 있다. 이를 실행용 SQLite와 상품 Map으로 변환한다. 이 절차는 재크롤링이나 유료 LLM 보완을 하지 않는다.

## 데이터 버전과 준비물

| 항목 | 값 |
|---|---|
| 원본 폴더 | `lumi-full/` (`catalog/`·`feature-map/`·`images/lumi-pi-unified/`) |
| `catalog/lumi-pi-unified.jsonl` SHA-256 | `df92c9bf75c5a57325d689e2b3168fcb93796cb8c8507c5edfd7841b19d50457` (31,053줄) |
| 제외 | `lumi-29cm-shirts` 출처 2,101개(여성 1,468·남성 633). 대표 이미지가 전부 0바이트 값 |
| 실행 상품·이미지 | 각각 28,952개 |
| 품목 | 상의 10,137 · 하의 10,141 · 아우터 6,000 · 스커트 2,674 |
| 성별 | 여성 15,766 · 남성 13,129 · 공용 57 |
| 사전 | `lumi-pi-v5.1`, `lumi-full/feature-map/lumi-pi-v5.1.json`(제외 전 31,053개 분포). Git 사전은 아직 이전 17,438개 분포 |
| 이전 데이터 | `lumi-pi-unified 2.zip` 17,438개([ADR 0034](../adr/0034-latest-unified-catalog.md)). 전체본은 이 상품을 모두 포함 |

`lumi-full`은 팀 공유 경로에서 별도로 받는다. Git에는 상품 원본·이미지·SQLite·벡터를 올리지 않는다. 실행 사전의 값·분포와 이 안내만 관리한다. 폴더 이름이나 PI 버전만으로 데이터 동일성을 판단하지 않고 SHA-256을 확인한다.

Python 3.11+와 현재 `main`, 팀 공유 `lumi-full` 폴더가 필요하다. B는 `graph,shopping`, L1/L2는 추가로 `vision` 의존성과 SigLIP 이미지·텍스트 모델이 필요하다. 실제 대화 API 설정은 [기존 실행 안내](../project.md#b-쇼핑-에이전트-써-보기)를 따른다. API 키를 문서나 Git에 적지 않는다.

## 1. 저장소 밖의 새 경로에 복사하고 손상 이미지 상품 빼기

다음은 macOS/Linux 예시다. `LUMI_FULL`은 실제로 받은 위치로 바꾼다. 기존 카탈로그나 실행 중인 DB 위에 덮어쓰지 않는다. 아래 셸은 저장소 루트에서 실행한다.

```sh
set -eu
LUMI_PY="${LUMI_PY:-$HOME/.venvs/lumi-graph/bin/python}"
LUMI_FULL="$HOME/Downloads/lumi-full"
LUMI_CATALOG_ROOT="$HOME/Documents/LUMI-data/full-28952"

shasum -a 256 "$LUMI_FULL/catalog/lumi-pi-unified.jsonl"
# 위 표의 SHA-256과 같은 파일인지 확인한 후 진행
mkdir -p "$LUMI_CATALOG_ROOT/data/catalog" "$LUMI_CATALOG_ROOT/data/images"
cp -R "$LUMI_FULL/images/lumi-pi-unified" "$LUMI_CATALOG_ROOT/data/images/"

"$LUMI_PY" - "$LUMI_FULL" "$LUMI_CATALOG_ROOT/data/catalog" <<'PY'
import json, sys
from pathlib import Path
src, out = Path(sys.argv[1]), Path(sys.argv[2])
kept = dropped = 0
for part in sorted((src / "catalog").glob("lumi-pi-v5.1-import-*.jsonl")):
    with part.open() as f, (out / part.name).open("w") as w:
        for line in f:
            record = json.loads(line)
            image = (src / "images" / record["images"][0]["location"]).read_bytes()
            if not image.strip(b"\0"):
                dropped += 1
                continue
            w.write(line)
            kept += 1
assert (kept, dropped) == (28952, 2101), (kept, dropped)
print(kept, dropped)
PY
```

이미지 root는 **`<새 경로>/data/images`**다. 그 아래 `lumi-pi-unified/29cm-상품ID.jpg` 등의 파일이 있어야 한다. 제외는 이미지 바이트만 보고 정하며, 손상된 셔츠 이미지를 다시 구하면 같은 절차로 다시 들어간다. 기존 폴더를 재사용하면 이전 가져오기 조각·이미지·DB가 섞일 수 있으므로 다른 빈 경로를 선택한다.

## 2. 실행 사전·가져오기·Map 생성

`lumi-full`에 이미 있는 가져오기 조각과 사전을 그대로 쓴다. `build_lumi_pi_unified.py`로 다시 빌드하거나 `fill_pi_unified.py`로 LLM을 다시 호출하지 않는다. Git의 사전은 아직 17,438개 분포이므로 배포와 같은 사전을 로컬에 복사해 패키지 사본까지 맞춘다. 이 두 사전 파일 변경은 Git에 커밋하지 않는다(맞추는 일은 별도 작업, [ADR 0035](../adr/0035-full-catalog-28952.md)).

```sh
"$LUMI_PY" -m pip install -e '.[graph,shopping]'
cp "$LUMI_FULL/feature-map/lumi-pi-v5.1.json" output/feature-map/lumi-pi-v5.1.json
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

가져오기 조각은 9개다. `catalog-import`는 원문·이미지 참조를, `catalog-map`은 출처를 보존한 실행용 상품 PI를 만든다. 모델로 추론된 상품 PI는 `inferred`를 유지하며 사람 검수값으로 바꾸지 않는다. 임포트용 `STYLEMATE_DB`와 상품 `STYLEMATE_CATALOG_DB`는 서로 다른 파일이어야 한다.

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
assert (products, maps, images, integrity) == (28952, 28952, 28952, 'ok')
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

기본 20배치마다 결과를 원자적으로 저장한다. 중단된 경우 같은 출력에 `--reuse`로 이어간다. `--limit` 결과와 중간 체크포인트는 전체 완료가 아니다. 최종 28,952개 이미지·벡터, 1,152차원, 텍스트 인코더 준비를 확인한다. 두 구조화 조건은 준비되지 않은 상태로 정상 추천을 시작하지 않는다.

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

[연구 질문](research-questions.md) · [조건 계약](study-systems.md) · [원자료·PI 수집 계약](crawling.md)
