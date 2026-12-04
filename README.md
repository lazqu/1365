# 자원봉사 탐색기

1365·VMS 봉사 공고와 국제개발 NGO를 탐색하는 정적 웹 서비스입니다. 모집 일정과 신청은 공고 원문에서 확인할 수 있습니다.

[웹 서비스 열기](https://lazqu.github.io/volunteer-hub/)

- **봉사 공고**에서 지역과 일정에 맞는 1365·VMS 공고를 찾습니다.
- **국제개발 NGO**(`ngo/`)에서 단체명, 사업 분야, 해외 사업 권역, 사무소 소재지로 단체를 찾습니다. 결과는 단체명 가나다순·역순으로 정렬할 수 있고 기본 10개씩 표시합니다. 페이지당 표시 개수는 10개·20개·50개 중 고를 수 있습니다. 상세보기에서 소개와 등록 주소를 확인하고, 자원봉사 모집 여부와 신청 방법은 각 단체 사이트에서 확인합니다.
- **소개**(`about/`)에서 만든 이유와 개선 방향을 읽고 이메일로 의견을 보낼 수 있습니다.

## 검색과 개인 설정

- 전체, 1365, VMS 공고를 선택해 검색합니다.
- 여러 시·도와 시·군·구를 선택하고, 활동일과 모집 상태를 지정할 수 있습니다.
- 제목을 기본으로 기관명, 활동 장소, 상세 내용에서 포함·제외 키워드를 검색합니다. 여러 포함 키워드는 하나라도 일치하면 표시합니다.
- 출처별 활동 분야를 선택하고, 모집마감일 등 여러 기준으로 정렬할 수 있습니다. VMS는 대분류 전체 또는 해당 대분류의 소분류를 선택할 수 있습니다.
- 관심·숨김 공고, 검색 조건과 다크·라이트 테마는 브라우저에 저장됩니다.

## 로컬 실행

저장소를 받은 뒤 `index.html`을 브라우저에서 열거나 정적 웹 서버로 제공합니다. JSON과 JavaScript 데이터 파일을 함께 유지하면 파일을 직접 열 때도 공고를 볼 수 있습니다.

NGO 페이지는 정적 서버에서 JSON을 읽습니다. 저장소 루트에서 `python -m http.server 8000`을 실행하고 브라우저에서 `http://localhost:8000/ngo/`를 엽니다.

## NGO 목록 갱신

제공받은 `ngo_final.csv` 원본은 `data/ngo/source.csv`에 보관합니다. 목록은 CRC Korea 자료를 참고했습니다. 원본의 기준일은 미확인이며 일부 정보는 보완 중입니다. 공식 자원봉사 참여 안내를 확인한 경우 `data/ngo/participation.json`에 단체명, URL, 확인일을 기록합니다.

원본 또는 참여 안내를 갱신한 뒤 저장소 루트의 PowerShell에서 `./update_ngo_data.ps1`을 실행합니다. 생성된 `data/ngo/directory.json`의 변경 사항을 검토하고 검색, 필터, 링크를 확인한 뒤 함께 반영합니다.

## 데이터 수집

1365는 공공데이터포털 목록 API와 공고별 상세 API를 사용하며, 상세 캐시가 없는 공고는 공개 상세 페이지의 본문으로 보완합니다. VMS는 목록 API와 공개 상세 페이지에서 활동기간·모집기간·본문을 수집합니다. 수집되지 않은 상세정보는 관련 검색에 반영되지 않으며, 원문에서 최신 내용을 확인할 수 있습니다.

로컬 수집에는 `.env.example`을 참고해 `.env`에 `V1365_SERVICE_KEY`, `VMS_SERVICE_KEY`를 설정합니다. GitHub Actions는 같은 이름의 저장소 Secret을 사용합니다. 1365의 기존 `SERVICE_KEY`도 호환합니다. 인증키를 저장소에 커밋하지 않습니다.

1365 갱신은 한국 시간 06:17과 13:17, VMS 갱신은 06:37과 13:37에 예약되어 있습니다. 예약 실행은 GitHub 사정에 따라 지연될 수 있습니다. 각 실행의 수집 현황은 저장소 **Actions → 해당 워크플로 → 실행 항목 → Summary**에서 확인합니다.

1365는 상세가 없거나 목록 정보가 바뀐 공고를 상세 API로 조회합니다. 예약 실행마다 목록·상세·재시도를 합쳐 HTTP 요청을 최대 400회 보냅니다. VMS 예약 실행은 목록만 갱신하며, 같은 공고에 저장된 상세 본문과 일정은 유지합니다.

VMS 목록 API의 소분류명 `actTypeName`은 그대로 보존합니다. VMS 공개 모집 목록과 공고 번호로 대조한 대분류는 `activityMajorCode`와 `activityMajorSource: official`로 저장합니다. 이후 목록 갱신은 소분류가 그대로인 공고의 확인값을 유지하고, 새 공고에는 [소분류별 후보표](data/vms-activity-categories.json)를 적용합니다. 후보가 하나일 때만 `mapping`으로 대분류를 기록합니다. 대분류 미확인 생활지원은 시설봉사와 재가봉사 검색에 모두 포함되고, 전체 목록에는 한 번만 표시됩니다. 정기 갱신에서는 목록 API와 저장된 후보표를 사용합니다.

### 로컬 웹 상세 갱신

최신 `main`을 받아 저장소 루트에서 실행합니다.

```sh
python -m collectors.backfill_web_details
```

| 모드 | 목록 | 웹 상세 대상 |
|---|---|---|
| 1. 상세 채우기 (기본값) | 저장된 목록 | 빈 상세 |
| 2. 모집 중 상세 점검 | 저장된 목록 | 모집 중 공고 전체, 빈 상세 우선 |
| 3. 목록·상세 갱신 | 공식 목록 API | 빈 상세 또는 목록 정보가 바뀐 공고 |

모드를 바로 지정하려면 `--mode 1`, `--mode 2`, `--mode 3` 중 하나를 사용합니다. 3번에만 두 서비스의 목록 API 키가 필요합니다. 모든 모드에서 상세는 웹으로 수집하며, 1365는 본문, VMS는 본문과 모집·활동 일정을 갱신합니다.

명령이 끝나면 서비스별 결과와 `git diff --stat`을 확인합니다. 변경을 반영할 때는 1365의 `data/1365.json`, `data/1365.js`, `data/1365-details.json`과 VMS의 `data/vms.json`, `data/vms.js` 중 변경된 파일을 해당 서비스 단위로 함께 커밋합니다. 실패와 미시도 건이 남으면 이전에 저장된 값이 유지되며, 이후 다시 실행해 처리할 수 있습니다.

## 파일 구성

- `index.html`, `css/`, `js/`, `area_mapper.js` — 검색 화면과 지역 매핑
- `ngo/index.html`, `css/ngo.css`, `js/ngo.js` — NGO 검색 화면
- `data/ngo/`, `update_ngo_data.ps1` — NGO 원본, 참여 링크, 게시용 데이터 생성
- `data/` — 1365와 VMS의 정적 데이터 및 1365 상세 수집 캐시
- [`collectors/`](collectors/) — 1365·VMS 목록과 상세 수집
  - [`collectors/update_data.py`](collectors/update_data.py), [`collectors/update_vms.py`](collectors/update_vms.py) — 1365·VMS 목록 갱신
  - [`collectors/collect_1365_details.py`](collectors/collect_1365_details.py), [`collectors/collect_1365_web.py`](collectors/collect_1365_web.py) — 1365 API·웹 상세 수집
  - [`collectors/backfill_web_details.py`](collectors/backfill_web_details.py) — 1365·VMS 웹 상세의 로컬 갱신 진입점
  - [`collectors/merge_1365_web.py`](collectors/merge_1365_web.py) — 수집된 1365 웹 상세의 목록과 캐시 병합
  - [`collectors/collection_summary.py`](collectors/collection_summary.py) — 요청 집계와 실행 요약
- `.github/workflows/` — 출처별 갱신 작업
- `docs/ARCHITECTURE.md` — 데이터 흐름과 운영 관련 사항
- `docs/IMPLEMENTATION_PLAN.md` — 구현 계획과 확인 항목
- `docs/NGO_DIRECTORY_PLAN.md` — NGO 페이지 구축과 데이터 보완 계획
- `docs/NGO_UI_UX_IMPROVEMENT_PLAN.md` — NGO 화면과 탐색 기능 개선 계획

VMS API에서 선택한 조회 범위가 전체 모집 공고를 포함하는지는 확인되지 않았습니다. 원문에 날짜가 없거나 유효하지 않은 공고의 해당 날짜는 미확인으로 표시됩니다.

## 버전 관리

릴리스 시 검증된 커밋에 `vMAJOR.MINOR.PATCH` 형식의 Git 태그를 붙입니다. 페이지에 버전 문자열을 직접 넣지 않으므로 태그를 바꿀 때 화면을 수정할 필요는 없습니다. 기존 `v1.0.0`, `v2.0.0` 태그는 유지합니다.
