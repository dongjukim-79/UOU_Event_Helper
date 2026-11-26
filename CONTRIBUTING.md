# 공동개발자 안내서

이 저장소에 새로 초대받은 개발자를 위한 안내서입니다. 파이썬과 리액트는 알지만 이 프로젝트와 울산대 행정 맥락은 처음인 분을 독자로 잡았습니다.

- 사용자용 설치·사용 안내는 [`README.md`](README.md)에 있습니다. 이 문서는 그 내용을 되풀이하지 않고 필요한 곳만 링크합니다.
- 문장 끝의 `(파일:줄)`은 그 사실의 근거입니다. 코드가 바뀌면 줄 번호가 조금 어긋날 수 있습니다.
- **추측**이라고 표시한 것은 코드를 보고 추론했지만 실행해서 확인하지 않은 내용입니다.

---

## 1. 이 프로젝트는 무엇인가

- **행사도우미(가칭)**: 울산대 교직원이 학교 행사(세미나·공유회·경진대회 등)를 계획부터 마무리까지 치르며 만드는 행정 산출물을 돕는 앱입니다. 계획서·공문, 명단·명패, 홍보물, 참석자 페이지, 영수증 정리, 결과보고 같은 일을 합니다(`docs/decisions.md:8-12`).
- **로컬 웹앱**: 각 교직원 PC에서 FastAPI 백엔드가 `127.0.0.1`에만 열리고, 빌드된 React 화면을 내줍니다. 시작할 때 만든 토큰이 있어야 `/api`를 쓸 수 있습니다(`backend/app/main.py:1`, `:427-444`).
- **사용자**: 생성형 AI에 익숙하지 않은 교직원까지 쓸 수 있게 만드는 것이 기준입니다(결정 41, `docs/decisions.md:78`).
- **단계별 공개**: 기능은 1~7단계로 나뉘어 있고, 지금은 **2단계까지** 모두에게 공개돼 있습니다(`IMPLEMENTED_STAGE = 2`, `backend/app/modules/registry.py:18`). 3단계 이후는 '미리 써 보기 모듈'로만 엽니다(`docs/decisions.md:88-` 3장). 자세한 내용은 4-5절에 있습니다.
- **범위 밖**: 품의·지출 결의(UWIN 연동)는 2026-11-20에 앱에서 뺐습니다. 사람이 학교 회계 시스템에서 직접 합니다(`docs/decisions.md:6`, `:12`).

---

## 2. 처음 하루

받기 → 훅 켜기 → 개발용 설치 → 실행 → 시험 통과 확인 순서로 합니다.

### 2-1. 준비물

| 도구 | 판 | 근거 |
|---|---|---|
| Python | 3.11 이상 (설치 스크립트가 3.13 → 3.12 → 3.11 순서로 찾음. 자동 설치는 안 함) | `backend/pyproject.toml:5`, `scripts/install.sh:31-46`, `scripts/install.ps1:48-65` |
| Node.js + npm | 20 이상 | `scripts/install.sh:49-60` |
| Node (프런트 순수 로직 시험) | 22.6 이상. 없으면 해당 pytest를 건너뜀 | `backend/tests/test_changes_frontend.py:63-65` |
| git | 훅 연결에 필요 | `scripts/install.sh:114-125` |

Node는 22.6 이상을 권합니다. 그보다 낮으면 프런트 로직 시험이 조용히 건너뛰어집니다.

### 2-2. 맥

```bash
# 1) 받기 — 주소는 저장소 관리자가 보낸 초대(GitHub 비공개 저장소)에서 확인
git clone <저장소 주소> UOU_Event_Helper
cd UOU_Event_Helper

# 2) 훅 켜기 (설치 스크립트도 걸어 주지만, 먼저 켜 두면 확실함)
git config --local core.hooksPath .githooks

# 3) 개발용 설치: 가상환경, pip install -e "backend[dev]", 내보내기 도구, 프런트 빌드
bash scripts/install.sh --dev

# 4) 실행 (터미널에 접속 주소가 찍히고 브라우저가 열림)
bash scripts/run.sh

# 5) 시험 (다른 터미널에서)
cd backend
.venv/bin/python -m pytest -q
```

- `install.sh`는 다시 실행해도 안전합니다. 깨졌거나 판이 낮은 가상환경은 지우고 다시 만듭니다(`scripts/install.sh:62-74`).
- `--no-mcp`를 주면 MCP 연결 다리 설치를 건너뜁니다. `[mcp]` 설치는 실패해도 앱 설치를 계속합니다(`scripts/install.sh:84-94`).
- 훅 연결은 `core.hooksPath`에 이미 다른 값이 있으면 바꾸지 않습니다(`scripts/install.sh:114-125`). 그래서 2)를 직접 해 두는 편이 안전합니다.

### 2-3. 윈도우 (PowerShell)

```powershell
git clone <저장소 주소> UOU_Event_Helper
cd UOU_Event_Helper
git config --local core.hooksPath .githooks

powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Dev
powershell -ExecutionPolicy Bypass -File scripts\run.ps1

cd backend
.venv\Scripts\python.exe -m pytest -q
```

- `install.ps1`의 옵션은 `-Dev`, `-NoMcp` 둘입니다(`scripts/install.ps1:7-12`). `run.ps1`에는 옵션이 없습니다. Chromium 받기를 빼려면 `scripts\install_exporter.ps1 -NoBrowser`를 따로 실행합니다(`scripts/install_exporter.ps1:3-8`). `install.ps1 -NoBrowser`는 매개변수 오류가 납니다.
- 가상환경 파이썬은 `backend\.venv\Scripts\python.exe`입니다(`scripts/install.ps1:22`).
- 줄 끝 주의: 저장소에는 `.gitattributes`가 없고 스크립트는 모두 LF입니다. **추측**: `core.autocrlf=true`로 받으면 `.sh`와 훅이 CRLF로 바뀌어 깨질 수 있습니다. 받기 전에 `git config --global core.autocrlf input` 또는 `false`를 권합니다.
- `.ps1` 파일은 UTF-8 BOM으로 저장돼 있습니다. **추측**: PowerShell 5.1이 한글을 읽으려면 BOM이 필요하므로, 고칠 때 BOM을 지우지 마세요.

### 2-4. 하루가 끝났을 때 확인할 것

- [ ] `git config core.hooksPath` 결과가 `.githooks`다.
- [ ] `bash scripts/run.sh`로 앱이 뜨고 첫 설정 화면이 보인다.
- [ ] `pytest -q`가 통과한다. 건너뛴 시험(skipped)은 있어도 된다(6절).
- [ ] `cd frontend && npm run build`가 통과한다.

처음 실행하면 앱이 행사 폴더 위치를 묻습니다. **실제 행사 폴더를 고르지 말고** 시험용 빈 폴더를 고르세요. 더 안전한 방법은 3-3절에 있습니다.

---

## 3. 개발하며 띄우기

### 3-1. 백엔드 + 프런트 dev 서버

```bash
# 터미널 1 — 백엔드 (개발 모드)
UOU_EVENT_HELPER_DEV=1 bash scripts/run.sh

# 터미널 2 — 프런트 (고친 코드가 바로 반영됨)
cd frontend
npm run dev
```

윈도우 터미널 1: `$env:UOU_EVENT_HELPER_DEV = '1'; .\scripts\run.ps1` (`README.md:178-191`)

| 항목 | 값 | 근거 |
|---|---|---|
| 백엔드 주소 | `127.0.0.1`만. 기본 8765, 사용 중이면 8774까지 차례로 시도 | `backend/app/main.py:77-78`, `:427-444` |
| 시작 포트 바꾸기 | `UOU_EVENT_HELPER_PORT`. 단 vite 프록시는 8765에 고정돼 있어, `npm run dev`와 함께 쓸 때는 바꾸지 마세요 | `main.py:80`, `:465`, `frontend/vite.config.ts:5` |
| 프런트 dev 서버 | `127.0.0.1:5173`, `strictPort` | `frontend/vite.config.ts:5-17` |
| 프록시 | `/api`, `/auth` → `http://127.0.0.1:8765` | `frontend/vite.config.ts:5-17` |
| 개발 모드가 바꾸는 것 | CORS로 5173 허용, Host 포트 5173 허용, `frontend/dist`가 없다는 알림 생략 | `main.py:79`, `:113`, `:236`, `:310-315`, `scripts/run.sh:14-16` |

### 3-2. 접속 열쇠(토큰)

- 앱은 시작할 때마다 토큰을 새로 만들어 `http://127.0.0.1:<포트>/auth?t=<토큰>`을 터미널에 찍고 브라우저로 엽니다(`main.py:471-481`).
- `/auth`가 쿠키 `ueh_session`(httponly, samesite=strict, 30일)을 심습니다. `/api`는 이 쿠키나 `X-Session-Token` 헤더가 있어야 씁니다(`main.py:292-327`).
- 브라우저 자동 열기를 끄려면 `UOU_EVENT_HELPER_NO_BROWSER`에 아무 값이나 넣습니다(`main.py:82`, `:480`).
- **추측**: 쿠키는 포트를 가리지 않습니다(`main.py:120` 주석). 그래서 터미널에 찍힌 8765 `/auth` 주소를 한 번 연 뒤 `http://127.0.0.1:5173`을 열면 같은 쿠키로 접속됩니다.
- 백엔드가 8765가 아닌 포트로 뜨면(포트가 사용 중일 때, `UOU_EVENT_HELPER_PORT`를 줬을 때) vite 프록시가 8765에 고정돼 있어 5173 화면의 `/api`·`/auth`가 연결되지 않습니다(`frontend/vite.config.ts:5`). 이럴 땐 8765를 쓰는 다른 앱 사본부터 끄세요.

### 3-3. 실제 설정을 건드리지 않고 띄우기

내 PC에서 앱을 실제로도 쓰고 있다면, 개발용 앱은 다른 설정 폴더로 띄우세요.

```bash
UOU_EVENT_HELPER_CONFIG_DIR=/tmp/ueh-cfg \
UOU_EVENT_HELPER_CACHE_DIR=/tmp/ueh-cache \
UOU_EVENT_HELPER_PARKING_DATA_DIR=/tmp/ueh-parking \
UOU_EVENT_HELPER_DEV=1 bash scripts/run.sh
```

| 환경변수 | 쓰임 | 근거 |
|---|---|---|
| `UOU_EVENT_HELPER_CONFIG_DIR` | 설정 폴더(settings.json·session.json 등). MCP 다리도 같은 변수를 읽음 | `backend/app/settings.py:15,24`, `backend/mcp_bridge/session.py:23,55` |
| `UOU_EVENT_HELPER_CACHE_DIR` | 명단 원본 임시 사본 폴더 | `backend/app/roster/importer.py:36,57` |
| `UOU_EVENT_HELPER_PARKING_DATA_DIR` | 주차 세션 폴더 | `backend/app/parking/engine.py:24,56` |
| `UOU_EVENT_HELPER_MODULES` | 쉼표로 나열한 모듈 id를 미리 공개. 지금은 2단계까지 열려 있으니 3단계 이후 모듈에만 의미가 있음(예: `roster,seating`). `registry.py:21`의 주석 예시 `budget_table,plan`은 2단계 공개 전 것 | `backend/app/modules/registry.py:18-29` |
| `UOU_EVENT_HELPER_NODE` | node 경로. 설정의 `exporter.node_path`가 우선 | `backend/app/exporter/kordoc.py:20,53` |
| `UOU_EVENT_HELPER_KORDOC_CLI` | kordoc `cli.js` 경로 | `backend/app/bundles/kordoc_adapter.py:18,38` |
| `UOU_EVENT_HELPER_MCP_LEVEL` | MCP 다리 도구 범위: `read`(기본)·`draft` | `backend/mcp_bridge/__main__.py:17,57` |

- 설정 폴더 기본값은 맥 `~/Library/Application Support/UOU_Event_Helper/`, 윈도우 `%LOCALAPPDATA%\UOU_Event_Helper\`(`AppData\Local`)입니다. `platformdirs.user_config_dir`를 `roaming` 없이 부르므로 윈도우에서는 Roaming이 아니라 Local 폴더를 씁니다(`backend/app/settings.py:23-27`, `backend/mcp_bridge/session.py:58`).
- 첫 실행 화면에서 행사 루트도 시험용 빈 폴더로 고르세요(`backend/app/api/system.py:149-175`).
- **주의**: 비밀값(API 키 등)은 운영체제 보안 저장소의 서비스 이름 `UOU_Event_Helper`에 고정돼 있고, 바꾸는 환경변수가 없습니다(`backend/app/secrets.py:12`). 설정 폴더를 바꿔도 개발 중에 저장한 키는 실제 키체인·자격 증명 관리자에 섞입니다. 개발 중에는 진짜 키를 넣지 마세요.

### 3-4. 알아 둘 함정

- **한글 편집기(rhwp)는 5173에서 안 보일 수 있습니다.** vite 프록시에 `/rhwp`가 없습니다. **추측**: 5173에서는 편집기 대신 MD 편집으로 돌아갈 가능성이 큽니다(`frontend/src/pages/doc/HwpEditor.tsx:58-67`). 편집기 작업은 `npm run build` 뒤 8765에서 확인하세요.
- **`uvicorn app.main:app`은 안 됩니다.** 모듈 수준 `app` 객체가 없고 팩토리 `create_app(...)`만 있습니다(`main.py:188-190`). 진입점은 `app.main:run`이고, 콘솔 스크립트 `uou-event-helper`로도 띄울 수 있습니다(`backend/pyproject.toml:46-47`).
- **rhwp 편집기는 빌드하지 않아도 됩니다.** 빌드본 `vendor/rhwp-studio/`(0.9.1)가 커밋돼 있습니다. `scripts/build_rhwp_studio.sh`는 판을 올릴 때만 씁니다(`scripts/build_rhwp_studio.sh:11`, `vendor/rhwp-studio/VERSION.json`).
- **내보내기 도구(kordoc·Chromium)**: `install.sh`가 `scripts/install_exporter.sh`를 부릅니다. kordoc은 `backend/app/exporter/node/`에 4.24.80으로 고정해 `npm ci`로 받고, 전역 kordoc은 쓰지 않습니다(`scripts/install_exporter.sh:6`, `:36-47`). 다시 설치할 때는 `bash scripts/install_exporter.sh`를 쓰고, 브라우저를 빼려면 `--no-browser`를 줍니다.

---

## 4. 코드 지도

### 4-1. 저장소 최상위

| 경로 | 내용 |
|---|---|
| `backend/app/` | FastAPI 앱 |
| `backend/mcp_bridge/` | 선택 기능. Claude 데스크톱·Claude Code용 MCP 다리(stdio). `app.*`를 import하지 않음 |
| `backend/tests/` | pytest와 도우미(`pipeline_fixtures.py` 등), 표본 `fixtures/`, 골든 결과 `golden/`, Apps Script 하네스 `gas/`(참석자 웹 앱)·`gas_fr/`(요청함) |
| `frontend/` | React 18 + Vite 5 + TypeScript 5 |
| `docs/` | 설계 문서와 결정 기록(5절) |
| `scripts/` | 설치·실행(맥 `.sh` / 윈도우 `.ps1`), 개인정보 형태 검사, rhwp 빌드 |
| `vendor/rhwp-studio/` | 한글 편집기 빌드본(편집기 코드는 MIT, 함께 든 웹 글꼴은 글꼴마다 라이선스가 다름, 10-4절). 앱이 `/rhwp/`로 내줌 |
| `.githooks/` | 커밋 전 훅 |
| `Claude_Design_MD_UOU/` | 학교 디자인 규칙(`DESIGN-UOU.md`)과 CI 자료 |
| `examples/` | 지어낸 예시 행사, 공급자 설정 예시 |
| `1. Procedure/`, `_local/` | 무시 목록에 든 개인 자료(개인정보·계정 정보). 저장소에 없고, 여러분 PC에도 없는 게 정상입니다(8절) |
| `patches/` | 무시 목록에 든 작업용 diff 사본. 저장소에 없습니다 |

근거: `README.md:205-228`, `.gitignore`.

### 4-2. 백엔드 패키지

| 패키지·파일 | 하는 일 |
|---|---|
| `main.py` | 앱 만들기·실행, 라우터 연결, 오류를 ErrorBody로 바꾸기, 토큰 미들웨어, `/rhwp/` 제공, SPA 폴백 |
| `contracts.py` | 영역 사이의 계약(설정·일정·산출물·바뀜·사실 대조·API 응답·단계별 입력). 4-3절 참고 |
| `settings.py` / `secrets.py` | settings.json 읽기·쓰기(비밀값 없음) / 보안 저장소 래퍼 |
| `events/` | event.json 모델, 행사 폴더 만들기·읽기·쓰기·목록, 산출물 meta |
| `modules/` | 모듈 선언(`manifest.py`)과 등록부(`registry.py`) |
| `llm/` | AI 공급자 추상화. CLI(claude·codex·gemini)가 기본, API는 고급 옵션. `router.py`가 고르고 `queue.py`가 줄을 세움 |
| `prompting/` + `prompts/` | 지침 조립기와 지침 MD. `prompts/<모듈 id>/` 외에 공용 `common/`, 가져오기 `event_import/`, 결과보고 요약 part `report_summary/`, 홍보물 공용 `promo/`가 있음 |
| `pipeline/` | 문서 생성: 입력 검사 → 지침 조립 → AI 초안 → 검사 → 검토·재작성. 표 다시 채우기·내보내기도 여기서 함 |
| `docs/` | 글 문서 저장소, 바뀜 판정, 화면 편집기 편집본(`hwpx_edit.py`, `hwpx_api.py`) |
| `blocks/` | 숫자·개인정보가 들어가는 표·칸을 **코드가** 만들어 AI 원고에 끼움 |
| `checks/` | 사실 대조, 학교 서식 규칙, 품질 검사 |
| `exporter/` | Markdown → HWPX(kordoc)·PDF(Playwright Chromium) |
| `bundles/` | 양식 묶음 |
| `changes/` | '기본정보가 바뀌었음' 판정과 화면 문구·처방 |
| `jobs/` | 생성 작업 관리자 |
| `schedule/` | D-day 일정, 공휴일 내장 데이터(`data/kr_holidays.json`) |
| `importer/` | 새 행사 '자료에서 가져오기' |
| `roster/` `printing/` `seating/` `parking/` `notice/` `privacy/` | 3단계: 명단, 명패·서명부 출력, 자리배치, 주차, 안내 문안, 개인정보 보존·삭제 |
| `promo/` | 4단계 홍보물 |
| `attendee/` | 5단계 참석자 페이지와 Apps Script 웹 앱(`gas/`) |
| `accounting/` | 6단계 영수증 인식 |
| `report/` `retro/` `feedback/` | 7단계 결과보고, 회고, 기능 요청·요청함 |
| `api/` | 공통 엔드포인트(행사·설정·폴더 선택 창·학교 서체·글꼴·공휴일·MCP 접근)와 5단계 참석자 페이지 웹 앱 설정(`attendee_pages.py`), `deps.py`(ApiError) |
| `mcp_access.py` | MCP 커넥터용 범위 제한 토큰과 수준(off·read·brief·write, 설정 폴더 `mcp_access.json`). 다리 쪽 `UOU_EVENT_HELPER_MCP_LEVEL`(read·draft)과는 다른 축 |
| `oslocal.py` | 폴더 선택 창·폴더 열기(시험에서는 바꿔 끼움, 6-3절) |
| `artifacts_meta.py` | 다른 모듈이 읽는 산출물 메타 요약 디스패처 |
| `textsafe.py` · `numbers.py` · `images.py` | CSV·XLSX 수식 주입 막기 / 행정 문서 사사오입 / 그림 판별·메타 걷기 |
| `assets/fonts/pretendard/` | 함께 배포하는 Pretendard 원본과 LICENSE |

근거: 패키지·파일 docstring(있는 곳. `llm`·`checks`·`events`·`modules`·`api`·`schedule`의 `__init__.py`는 비어 있음), `README.md:205-228`, `docs/stage1-design.md:18-49`.

`main.py`의 라우터 연결 규칙(`backend/app/main.py:329-382`):

- `create_app()` 안에서 단계 순서대로 `include_router()`를 부릅니다.
- 모든 라우터는 SPA 폴백 `/{path:path}`(`:403`)보다 먼저 등록합니다.
- 모듈 전용 고정 경로는 공통 경로(`…/{module}/…`)보다 먼저 둡니다(`:352`, `:358`, `:366` 주석).
- 닫힌 모듈은 각 라우터가 `registry.require_enabled(...)`를 불러 404로 막습니다(예: `backend/app/accounting/api.py:41`).

### 4-3. contracts.py는 함부로 바꾸지 않는다

- 머리말에 "여러 사람이 동시에 구현하므로 이 파일의 이름·필드를 바꾸지 않는다. 바꿔야 하면 먼저 합의한다"고 적혀 있습니다(`backend/app/contracts.py:1-3`). 공동개발에서는 이 규칙이 더 중요합니다.
- **이름 바꾸기·필드 지우기**는 PR 전에 이슈로 먼저 합의하세요.
- **새 칸**에는 기본값을 두어 옛 파일·응답과 호환되게 합니다(`contracts.py:556` 주석).
- 프런트 타입은 코드 생성 없이 `frontend/src/api.ts`에 사람이 옮겨 적습니다(`api.ts:1`). 어긋남은 백엔드 pytest가 TS 원문을 읽어 잡습니다(`backend/tests/test_stage3_frontend_contract.py:1-8`, 같은 꼴 `test_stage4~7_frontend_contract.py`, `test_mcp_frontend_contract.py`). 계약을 바꾸면 이 시험이 깨지는 게 정상이고, 기대값을 함께 고칩니다.

### 4-4. 프런트 구조

| 경로 | 내용 |
|---|---|
| `src/App.tsx` | 라우팅(`:166-194`): `/setup`, `/events/:id/...`, `/bundles`, `/settings`, `/requests` 등 |
| `src/api.ts` | 백엔드 계약을 옮긴 타입과 fetch 래퍼. 단계별 구획 주석이 있음. 공통 래퍼는 `request<T>()` |
| `src/pages/` | 최상위 페이지 + `doc/`, `event/`, `bundles/`, `stage3/`~`stage7/` |
| `src/components.tsx`, `src/components/` | ErrorBox·Badge·DropZone·FolderField·AiStatusChip 등 공통 컴포넌트와 `*Logic.ts` |
| `src/ProviderEditor.tsx`, `src/*Logic.ts`, `src/format.ts` | AI 공급자 편집, 설정·처음 실행 화면 로직(`aiSettingsLogic.ts`·`setupLogic.ts`·`settingsSaveLogic.ts`), 표시 형식 |
| `public/brand/` | 학교 로고 SVG |
| `src/hooks/` | `useJob`, `useLeaveGuard` |
| `src/josa.ts` | 한국어 조사 붙이기 |
| `src/styles.css` | 학교 디자인 변수(`DESIGN-UOU.md` 키 이름 그대로) |
| `tests/*.test.mjs` | `*Logic.ts` 순수 함수 시험(node:test) |

관례:

- 화면 계산은 `*Logic.ts` 순수 함수로 떼어 `frontend/tests/`에서 시험합니다. `*Logic.ts`는 `src/`·`src/components/`·`src/pages/*/`에 흩어져 있습니다.
- 스타일 규칙(`frontend/src/styles.css:1-6`): 버튼 모서리 4px, 본문 15px/1.7, 굵기 400·600·700만 씁니다. 노랑은 강조·포커스에만, 짙은 초록 띠는 화면당 하나 이하로 씁니다. 학교 홈페이지 머리글·푸터를 흉내 내지 않습니다.

### 4-5. 행사 폴더 저장 구조

데이터베이스가 없습니다. 행사 하나가 폴더 하나입니다(`backend/app/events/store.py:27-29`, `docs/stage1-design.md:58-77`).

```
<행사 루트>/<행사 시작일>_<행사명>/
  event.json            기본정보(원본, revision으로 충돌 감지)
  schedule.json         D-day 일정 상태
  references/index.json 가져오기로 붙인 참고자료 목록
  references/<ref_id>.md 가져오기로 읽은 글
  outputs/<모듈 id>/
    document.md         AI 초안(MD). 사람은 '고급'의 MD 편집으로만 고침
    generations/        AI 생성본(한 번 쓰면 바꾸지 않음)과 채택 때 보존한 사용자판(u_*), 생성 당시 해시·검사 결과
    inputs.json         문서별 입력(contracts.DOC_INPUTS)
    meta.json           ArtifactMeta
    exports/            내보낸 HWPX·PDF·평문
    edited.hwpx · edited.md · edited.json · edited_old/ · editor_cache/
                        화면 편집기 편집본. edited.hwpx가 있으면 내려받기의 정본
  receipts/             영수증 원본
  photos/               결과보고 현장 사진(메타 걷은 사본). private/ 밖, 삭제 범위 'photos'
  private/              개인정보(명단·자리·주차·서명·만족도 등)
  private/outputs/<모듈>/ 이름이 든 출력물(명패·서명부 등)
  log/                  삭제·보존 기록
<행사 루트>/지운 행사/     지운 행사를 옮겨 두는 곳
```

- **정본 규칙**(결정 49, `docs/decisions.md:86`, `docs/hwpx-edit-design.md:20-29`): 편집본 `edited.hwpx`가 있으면 내려받기(HWPX·PDF)와 평문은 편집본을 씁니다. 결정 20의 '정본은 MD'가 이렇게 바뀌었습니다. 편집본이 없으면 `document.md`가 정본입니다.
- **사용자 수정본 보호**(`backend/app/docs/store.py:16-25`): 고쳤는지는 `sha(document.md) ≠ generated_sha256`으로 판정합니다. 저장할 때 base 해시가 다르면 409 `doc_conflict`를 냅니다. 사람이 고친 글을 AI가 조용히 덮어쓰면 안 됩니다. 편집본은 따로 `edited.json`의 초안 해시(`from_md_sha256`)로 초안이 바뀌었는지 알리고, [새 초안으로 다시 시작]하면 예전 편집본을 `edited_old/`로 치웁니다(`backend/app/docs/hwpx_edit.py:1-12`).
- 개인정보 경로는 `backend/app/privacy/__init__.py` 머리말에 모두 모여 있습니다. 개인정보를 새로 저장한다면 `private/` 아래에 두고 이 목록에 넣으세요. 현장 사진 `photos/`는 일부러 `private/` 밖에 두고 삭제 범위를 따로 둔 예외입니다(`:20-21`).

행사 밖 데이터는 설정 폴더(3-3절)에 둡니다: `settings.json`, `session.json`(토큰·포트, 0600), `mcp_access.json`, `bundles/`(양식 묶음), `fonts/`(설정 > 글꼴), `feature_requests/`·`feature_inbox/`(7단계 요청), `retro_library/`(가져온 회고). 근거: `backend/app/bundles/store.py:278`, `backend/app/feedback/__init__.py:3-8`, `backend/app/retro/__init__.py:12`, `backend/app/mcp_access.py:3-6`, `docs/decisions.md:83`. 앱 단위 모듈(`scope='app'`)과 MCP 작업에서는 이 자리를 씁니다.

### 4-6. 모듈 하나를 새로 넣을 때 건드리는 곳

실제 예시는 커밋 `1108c94`(행사 소개 페이지 `event_page`)입니다.

| 순서 | 파일 | 할 일 |
|---|---|---|
| 1 | `docs/<기능>-design.md`, `docs/decisions.md` | 설계를 쓰고 결정 번호를 더함(5절) |
| 2 | `backend/app/modules/registry.py` | `ModuleManifest(...)` 추가(예: `:398-413`). 필요하면 `KIND_DEFAULT_MODULES`·`ROSTER_MODULES`·`ATTENDEE_PAGE_MODULES` 등(`:552-600`)에도 넣음 |
| 3 | `backend/app/contracts.py` | 모델·칸 추가, 문서형이면 `DOC_INPUTS`(`:721`) |
| 4 | `backend/app/checks/fact_dates.py` | 근거 날짜 공급 함수를 `TABLE`(`:91-`)에 넣음 |
| 5 | `backend/app/prompts/<모듈>/*.md` | AI 지침 |
| 6 | `backend/app/pipeline/ext.py` | 글 문서 기계에 끼어들 로직을 표(FACTS·VALUES·BLOCKS·CHECKS 등, `:10-37`)에 등록 |
| 7 | `backend/app/<영역>/api.py`(영역에 라우터가 여럿이면 `<기능>_api.py`) + `main.py` | 라우터를 만들고 해당 단계 구획에 `include_router`. 모듈 전용 고정 경로는 공통 경로보다 먼저 등록(4-2절) |
| 8 | `frontend/src/api.ts` | 타입·호출 함수. 새 화면 종류면 `moduleScreenPath()`와 `App.tsx` Route |
| 9 | `frontend/src/pages/stageN/` | 페이지와 `*Logic.ts` |
| 10 | `backend/tests/test_<기능>*.py`, `frontend/tests/<기능>.test.mjs` | 새 시험. 계약 대조 시험과 `test_registry.py`의 기대값도 고침 |
| 11 | 필요하면 | `README.md`, `THIRD_PARTY_NOTICES.md`(외부 코드), `scripts/install.*`, `backend/pyproject.toml` |

**미리 써 보기**: 공개 단계(`IMPLEMENTED_STAGE`) 밖의 새 모듈은 기본으로 닫혀 있습니다. 개발 중에는 `UOU_EVENT_HELPER_MODULES=<id>`나 설정 화면의 '미리 써 보기 모듈'로 여세요(`registry.py:23-30`, `contracts.py:113`). 앱 단위 모듈(`scope='app'`)은 예외입니다(`registry.py:51-55`).

**추측**: 지금까지는 커밋 하나에 설계 문서·백엔드·프런트·시험을 함께 담는 '세로 묶음'이 관례였습니다(최근 5개 커밋 모두). 명시된 규칙은 없습니다.

---

## 5. 설계 문서와 결정 기록 읽는 법

### 5-1. docs/ 지도

| 문서 | 다루는 것 | 언제 읽나 |
|---|---|---|
| `decisions.md` | 설계 합의. **현재 유효한 상태만** 둠 | 맨 먼저 |
| `stage1-design.md` | 뼈대: 저장소·행사 폴더·event.json·모듈 선언·AI 호출 계층·사실 대조·일정·설정·API | 둘째로 |
| `stage2-design.md` | 글 문서 6종, 고정 블록, 양식 묶음, HWPX·PDF 내보내기, 수정본 보호 | 문서 기능 작업 시 |
| `stage3-design.md` ~ `stage7-design.md` | 단계별 기능 설계. `stage7`에는 `IMPLEMENTED_STAGE`를 올리는 순서(9장). 단, 9-1 '지금 상태'는 2단계 공개 전 기록(`= 1`)이니 현재 값은 `decisions.md` 3장과 `registry.py:18`을 보세요 | 해당 단계 작업 시 |
| `stage5/6/7-user-checks.md` | 개발자가 아닌 담당자가 실제 구글·영수증·한글로 따라 하는 확인 절차서 | 공개 전 확인 |
| `changes-design.md` | 바뀜 판정 | |
| `event-page-design.md` | QR·링크 행사 소개 페이지 | |
| `event-import-design.md` | 새 행사 '자료에서 가져오기', 화면 금지 표현(1-4절) | |
| `mcp-design.md` | MCP 커넥터(백엔드·다리·등록) | |
| `hwpx-edit-design.md` | 화면 편집기(rhwp) 1차와 알려진 한계 | |

### 5-2. decisions.md 구조

- 장 구성(`docs/decisions.md`): 1장 무엇을 만드는가(`:8`), 2장 결정 사항(`:14`), 3장 릴리스 단계(`:88`), 4장 저장소에 넣지 않는 것(`:104`), 5장 세부 기본값(`:113`), 6장 아직 확인하지 못한 것(`:253`)
- 2장은 소제목(범위와 형태 / AI / 산출물 / 외부 연동 / 운영) 아래 `| # | 결정 | 이유 |` 표입니다(`docs/decisions.md:18`, `:33`, `:48`, `:61`, `:71`). 지금 마지막 번호는 49입니다(`:86`).
- 머리말의 굵은 항목(`:4-6`)은 최근의 큰 방향 전환입니다. LLM 기본을 클로드 CLI로 바꾼 것, 품의·지출 기능을 뺀 것이 여기 있습니다.
- 문서는 이력이 아니라 **현재 상태**를 적습니다. 이력은 git이 기억합니다(`:3`).

### 5-3. 새 결정을 더하는 법

1. 2장에서 알맞은 소제목 표를 찾아 **다음 번호**(지금은 50)로 한 줄을 더합니다.
2. `결정` 칸은 한 줄 요약, `이유` 칸은 날짜·누가 정했는지(예: "대표 결정", "대표 피드백")·이유·관련 설계 문서 경로를 적습니다.
3. 기존 결정을 바꾸면 그 줄을 고치고, 어느 결정이 바꿨는지 적습니다(예: 결정 42가 결정 20을 바꾼 방식, `:79`).
4. 결정을 없애면 그 줄을 지우고, 머리말에 무엇을 왜 지웠는지 적습니다. 나머지 결정의 번호는 **당겨 매기지 않고**, 지운 번호를 새 결정에 다시 쓰지도 않습니다(`:6`. 지금 14·29·31·32가 빠져 있음).
5. 세부 값(기본값·한도·문구)은 5장에, 아직 모르는 것은 6장에 둡니다.
6. **공동개발부터 새로 정하는 규칙**(지금까지의 문서·`decisions.md`에는 없음): 결정 추가는 PR 본문에 "결정 NN 추가"라고 밝히고, 저장소 관리자 승인 뒤 병합합니다. 두 PR이 같은 번호를 쓰면 나중에 병합하는 쪽이 번호를 올립니다.

---

## 6. 시험·점검

### 6-1. 명령

```bash
# 백엔드 전체
cd backend
.venv/bin/python -m pytest -q

# 파일 하나 / 시험 하나
.venv/bin/python -m pytest -q tests/test_registry.py
.venv/bin/python -m pytest -q tests/test_registry.py -k <이름 일부>

# 표식으로 고르기
.venv/bin/python -m pytest -q -m "not exporter"
.venv/bin/python -m pytest -q -m parking

# 프런트 타입 검사·빌드
cd frontend
npm run typecheck
npm run build

# 프런트 순수 로직 시험 하나 직접 (저장소 루트에서, Node 22.6 이상)
node --experimental-strip-types --no-warnings --test frontend/tests/changes.test.mjs

# Apps Script 하네스 직접
node backend/tests/gas/run.js --list
```

- pytest 설정: `asyncio_mode = "auto"`, `testpaths = ["tests"]`(`backend/pyproject.toml:78-86`)
- 표식(`pyproject.toml:82-86`):
  - `exporter`: kordoc 필요
  - `parking`: Node 필요
  - `live`: 실제 AI 필요. `UOU_EVENT_HELPER_LIVE_RECEIPTS` 또는 `UOU_EVENT_HELPER_LIVE_FEEDBACK`을 줄 때만 돎. **공동개발자는 켜지 마세요.**
- `frontend/package.json`에는 `test` 스크립트가 없습니다. 프런트 시험 20개 중 5개(changes, docgen, eventpage, stage3b, stage7fr)는 pytest가 node로 대신 부릅니다(`backend/tests/test_changes_frontend.py:64-66`). **추측**: 나머지도 위 명령 꼴로 직접 돌릴 수 있습니다.
- 린트·포매터 설정(ruff, black, eslint, prettier 등)과 CI(`.github/`)는 **없습니다**. 품질 점검은 로컬 pytest, 프런트 빌드, 커밋 전 훅뿐입니다. PR을 올리기 전에 위 명령을 직접 돌려 주세요.

### 6-2. 도구가 없으면 건너뛰는 시험

| 없으면 건너뜀 | 예 |
|---|---|
| Node / Node 22.6 이상 | `test_parking_wrapper.py`, `test_stage7_gas_fr.py`, 프런트 node 시험 |
| kordoc | `test_exporter.py` |
| Playwright Chromium | `test_exporter.py`, `test_print.py`, `test_stage4_slides.py` |
| `pdffonts`·`pdftotext` | `test_print.py`, `test_stage4_slides.py` |
| 윤고딕(학교 서체) | `test_promo_render_jobs.py::test_per_font_results_are_separate` 하나(`:63-70`). 나머지 렌더 시험은 Chromium과 동봉된 Pretendard만 있으면 돎 |
| `mcp` 패키지, 8792~8799 포트 | `test_mcp_bridge.py` |
| `zxing-cpp`(`pip install -e "backend[test]"`) | QR 판독 시험 |

`skipped`가 있어도 실패가 아닙니다. 고친 영역의 시험이 건너뛰어진다면 그 도구를 설치해 돌려 보세요.

### 6-3. 픽스처 원칙

- **실제 설정을 쓰지 않습니다.** `backend/tests/conftest.py`의 autouse 픽스처가 캐시·주차 폴더를 임시 폴더로 돌리고(`:25-31`), 모듈 전역을 시험 앞뒤로 비우며(`:12-38`), 폴더 선택 창이 실제로 뜨지 않게 막습니다(`:41-50`).
- **설정 폴더는 시험이 직접 넘깁니다.** conftest가 설정 폴더를 전역으로 바꾸지는 않습니다. `tmp_path / "config"`를 `create_app(config_dir=...)`로 넘기세요(`backend/tests/pipeline_fixtures.py:121-128`). **추측**: `config_dir`를 넘기지 않는 새 시험은 실제 설정 폴더를 읽거나 쓸 수 있습니다.
- **보안 저장소는 `MemoryKeyring`** 으로 바꿉니다(`pipeline_fixtures.py:48-54`).
- **AI는 대본 공급자** 로 바꿉니다. `monkeypatch.setattr(llm_router, "make_provider", ...)`(`pipeline_fixtures.py:136-139`). 시험은 실제 AI·외부 API·학교 시스템에 접속하지 않습니다(`README.md:201`).
- **표본은 지어낸 값만** 씁니다. 표본은 `backend/tests/fixtures/`, 기대 결과는 `backend/tests/golden/`에 둡니다. 이름은 `가상NN`, 전화는 `010-0000-` 다음에 네 자리, 메일은 `example.com`을 씁니다(`scripts/pii_precommit.py:414-415`). 이름은 훅이 잡지 못하니(`:16`) `가상NN`을 지키는지는 리뷰에서 사람이 확인합니다.
- 새 시험은 `pipeline_fixtures.py`, `pipeline_support.py`, `print_support.py`, `cli_fake_support.py`에 이미 있는 도우미부터 찾아 쓰세요.

### 6-4. 불안정할 수 있는 시험(추측)

- `tests/test_promo_render_jobs.py::test_png_blank_detect_and_retry` (`:41-47`, blank/error 두 경우)
  - 실제 Chromium을 띄우고, 가짜 렌더러가 그림 아래쪽을 일부러 흰색으로 덮거나 예외를 내서 '빈 그림 감지 → 재시도'를 일으킵니다(`:1-5`, `:27-38`).
  - 저장소 안에는 불안정하다는 기록이 없습니다. 이 절 전체가 **추측**입니다.
  - **추측**: 실제 Chromium 렌더에 기대므로 전체 시험과 함께 돌 때 렌더 시간·자원 경합으로 흔들릴 수 있습니다.
  - 대처: 이것만 실패하면 단독으로 다시 돌려 보세요(`pytest -q tests/test_promo_render_jobs.py`). 단독으로도 실패하면 진짜 문제입니다.

---

## 7. 커밋·브랜치·PR 규칙

### 7-1. 지금까지

- 지금까지는 한 사람이 `main`에 직접 커밋했습니다(브랜치는 `main` 하나, `git log`로 확인).
- 첫 커밋 `56e02bf`는 품의·결의 기능을 빼면서 그 전 이력을 하나로 합친 것입니다(커밋 본문).

### 7-2. 앞으로(권장 규칙)

공동개발이 시작되므로 **`main`에 직접 push하지 않습니다.**

```bash
git switch main
git pull --rebase
git switch -c <종류>/<짧은-이름>      # 예: feat/seating-drag, fix/export-pdf-font, docs/decisions-50

# … 작업, 커밋 …

git push -u origin <브랜치>
# GitHub에서 PR 열기 → 리뷰 → 승인 뒤 병합
```

| 규칙 | 내용 |
|---|---|
| 브랜치 | `main`에서 따서 작업. 접두사 `feat/`·`fix/`·`docs/`·`test/`·`chore/` 권장 |
| PR 크기 | 기능 하나. 설계 문서·백엔드·프런트·시험을 한 PR에 묶어도 됨(4-6절 관례) |
| 리뷰 | 저장소 관리자 1명 이상 승인 뒤 병합 |
| 병합 전 | `main`을 rebase 또는 merge로 따라잡고, 6-1절 명령(pytest, `npm run build`)을 다시 돌림 |
| `contracts.py` 이름·필드 변경 | PR 전에 이슈로 합의(4-3절) |
| 단계 공개(`IMPLEMENTED_STAGE` 올리기) | 저장소 관리자만 함. 단계마다 커밋을 따로 내고 시험 기대값·README·`decisions.md` 5장을 함께 고침(`docs/stage7-user-checks.md:240-243`, `:261-262`) |
| force push | 자기 기능 브랜치에서만. `main`에는 금지 |

**추측**: GitHub 브랜치 보호 규칙은 아직 걸려 있지 않을 수 있습니다. 걸려 있지 않아도 위 규칙을 지켜 주세요.

### 7-3. 커밋 메시지(기존 관례)

모든 커밋이 같은 꼴입니다(`git log`).

```
첫 줄: 한국어로 무엇을 했는지 한 줄 (대표 지시였으면 끝에 괄호로)

- 바뀐 영역을 글머리로 나열
- 결정 번호와 설계 문서 경로를 적음 (예: 결정 49, docs/hwpx-edit-design.md)
```

- 커밋 메시지·코드 주석·문서는 **한국어**로 씁니다. 식별자·명령·오류 원문은 그대로 둡니다.
- AI 도구와 함께 쓴 커밋은 끝에 그 도구의 `Co-Authored-By:` 줄을 붙여 온 관례가 있습니다. **커밋 메시지는 훅이 검사하지 않습니다**(`.githooks/`에는 `pre-commit` 하나뿐이고 `commit-msg` 훅은 없으며, `pre-commit`은 스테이징된 파일만 봅니다. `scripts/pii_precommit.py:4`, `:331-334`). 그러니 메시지에는 `noreply@` 같은 자동 발신 주소만 쓰고, 실제 사람의 메일·이름·전화는 넣지 마세요. 확인은 각자의 몫입니다.

### 7-4. PR 본문에 적을 것

- 무엇을, 왜 바꿨나(관련 결정 번호·이슈)
- 화면이 바뀌었다면 바뀐 화면 설명. 캡처는 실제 이름·전화 등이 보이지 않는 시험 데이터로만 찍습니다.
- 돌린 시험과 건너뛴 시험(무엇이 없어서 건너뛰었는지)
- 9절 화면 원칙을 어떻게 지켰는지(화면 변경일 때)

---

## 8. 절대 커밋하지 말 것과 개인정보 훅

### 8-1. 넣지 않는 것

| 대상 | 이유 | 근거 |
|---|---|---|
| `1. Procedure/`, `_local/` | 개인정보와 계정 정보. 공동개발자에게는 없는 폴더이고, 받을 필요도 없음 | `.gitignore:1-3`, `docs/decisions.md:106` |
| `patches/` | 작업 중 떠 둔 diff 사본 | `.gitignore:54-55` |
| `.playwright-mcp/` | Playwright MCP 작업 파일 | `.gitignore:21-22` |
| `.env`, `.env.*`(`.env.example`은 넣음), `*.key`, `*.pem`, `config.local.*` | 비밀값·개인 설정 | `.gitignore:5-11` |
| `/events/`, 실제 행사 폴더 | 행사 데이터는 저장소 밖에 둠 | `.gitignore:24-25` |
| 윤고딕 서체 `Claude_Design_MD_UOU/UOU_CI_font/` | 상용 서체, 재배포 불가 | `.gitignore:13,16` |
| CI 원본 `UOU_CI/ai/`, `legacy_gif/`, `svg/sheets/` | 원본·대형 파일 | `.gitignore:14-19` |
| `.claude/settings.local.json` | 개인 도구 설정 | `.gitignore:47-48` |
| 실제 결재 문서, 과거 행사 문서, 참석자 명단 | 개인정보·내부 문서 | `docs/decisions.md:107` |
| 주차 엔진 코드 | 외부 엔진, 저장소 밖 | `docs/decisions.md:108` |
| 키, 비밀번호, 서버 주소, 부서 코드 | 각자 설정·보안 저장소에만 | `docs/decisions.md:109` |
| 요청함 이슈 저장소 이름(`owner/repo`) | 관리자 설정 `issue_repo`에만 둠 | `docs/stage7-design.md` 3-3-6 |
| 한컴 글꼴 등 PC에 있는 상용 글꼴 | 재배포 불가 | `docs/decisions.md:143` |

`git add -A`보다는 `git add <파일>`로 필요한 것만 올리고, 커밋 전에 `git status`와 `git diff --cached`로 확인하세요.

### 8-2. 커밋 전 개인정보 형태 검사

`.githooks/pre-commit`이 `scripts/pii_precommit.py`를 돌립니다. 파이썬 3.8 이상을 `backend/.venv` → `python3`/`python` → `py -3` 순서로 찾고, 없으면 커밋을 막습니다(`.githooks/pre-commit:10-29`).

- **보는 것**: 스테이징된 파일 내용의 추가된 줄. `.xlsx`·`.xlsm`은 셀 글자까지 풀어 보고, `.xls`는 풀 수 없어 무조건 막습니다. UTF-16 글(엑셀 '유니코드 텍스트')은 파일 전체를 풀어 봅니다(`scripts/pii_precommit.py:99-101`, `:303-321`, `:444-455`).
- **막는 형태**(`:45-72`): 휴대·국제·지역 전화, 주민번호, 차량번호, 학번(문맥이 있을 때), 키(`sk-`·`ghp_`·`github_pat_`·`AKIA`·`AIza`·개인 키 블록), 예시 도메인이 아닌 메일
- **보지 않는 것** — 훅을 통과했다고 개인정보가 없다는 뜻이 아닙니다:
  - **이름**: 사람 이름은 형태로 찾지 않습니다(`:16`). 실명 명단도 전화 같은 다른 형태가 없으면 통과합니다.
  - **확장자로 건너뛰는 파일**: `.hwp`·`.hwpx`·`.docx`·`.pptx`·`.pdf`·`.zip`, 그림(`.png`·`.jpg`·`.jpeg`·`.gif`·`.webp`·`.ico`), 글꼴(`.woff`·`.woff2`·`.ttf`·`.otf`)(`:95-98`, `:226-227`). 실제 결재 문서나 과거 행사 문서를 올려도 막지 않습니다.
  - **그 밖의 바이너리**: UTF-16 글이 아닌 바이너리는 건너뜁니다(`:254`, `:316`).
  - **위 목록에 없는 형태**: 주소, 계좌·카드 번호 등.
  - **파일·폴더 이름과 커밋 메시지**: 내용의 줄만 봅니다(7-3절).
  - 이런 파일·값은 지어낸 견본인지 직접 확인한 뒤에만 올리세요.
- **통과시키는 것**(`:76-93`, `:135-175`):
  - 뻔한 자리표시 전화: 국번이 0으로만 된 `010-0000-xxxx`·`052-000-0000`, 1씩 오르거나 한 숫자를 되풀이하는 값 등. **경로와 상관없이** 통과합니다(`:135-164`). `tests/fixtures/` 아래의 `010-0000-xxxx`는 따로 명시 허용돼 있습니다(`:76`, `:168-169`).
  - 예시용 메일 도메인: `example.com`·`.org`·`.net`, 'example' 단을 품은 도메인(예: `example.ac.kr`), `.example`·`.test`·`.invalid`·`.localhost`(`:77-79`)
  - `noreply@`·`no-reply@` 주소(`:85`)
  - 그 밖의 고정 허용(`_SOURCE_ALLOW`, `:83-93`): `backend/tests/test_pipeline.py`의 표기 변형 표본, `vendor/rhwp-studio/` 안의 전화·메일 꼴(외부 빌드본)
- 걸린 값은 앞 몇 글자만 남기고 가려서 보여 줍니다(`:403-412`).

```bash
python3 scripts/pii_precommit.py --all          # 저장소 전체 점검
python3 scripts/pii_precommit.py <파일> ...      # 특정 파일만
```

### 8-3. 걸렸을 때

1. **진짜 값이면**: 그 값을 지우고 지어낸 값으로 바꿉니다. 이미 커밋했다면(훅을 우회한 경우 등) push하지 말고 바로 저장소 관리자에게 알리세요. 이력에서 지워야 합니다.
2. **지어낸 값이면**: 허용 형태(`010-0000-`·`example.com`·`가상NN`)로 바꿉니다. `010-0000-xxxx`는 어디서나 통과하지만(8-2절), 시험 표본은 관례대로 `tests/fixtures/` 아래에 둡니다.
3. **허용 형태로 바꿀 수 없는 정당한 값이면**(예: 공개된 외부 라이브러리 원문): 우회하지 말고 이슈나 PR에서 `scripts/pii_precommit.py`의 허용 목록을 고치자고 제안합니다. 허용 목록 변경은 저장소 관리자가 리뷰합니다.
4. 시험이 '걸려야 하는 값'을 다뤄야 하면 `backend/tests/test_precommit_hook.py`처럼 값을 조각으로 나눠 두었다가 실행 중에만 이어 붙입니다(`:3-4`).

**`git commit --no-verify`는 공동개발자에게 금지입니다.** 이것은 **공동개발부터 새로 정하는 규칙**입니다. `README.md`, 훅, `docs/decisions.md` 어디에도 아직 적혀 있지 않고, 오히려 아래 기존 안내와 반대입니다.

- 기존 안내 "지어낸 값이 확실하면 확인 뒤 한 번만 `--no-verify`"가 남아 있는 곳(모두 혼자 개발하던 시절의 안내):
  - `README.md:203` — 개발 안내 본문
  - `.githooks/pre-commit:5` — 훅 머리 주석
  - `.githooks/pre-commit:28` — **파이썬 3.8 이상을 못 찾았을 때** 훅이 내는 메시지 "(확인 뒤 한 번만 건너뛰려면 'git commit --no-verify')"
  - `scripts/pii_precommit.py:417-418` — 개인정보 형태가 **걸렸을 때** 내는 메시지
- 위 메시지가 화면에 떠도 따르지 말고 1~3을 따릅니다. 파이썬을 못 찾았다면 11절의 해당 Q를 보세요. 훅이 없거나 꺼진 PC에서 커밋하지 마세요.
- 기존 안내 문구를 이 규칙에 맞게 고치는 일(그리고 `decisions.md`에 올리는 일)은 저장소 관리자가 따로 결정합니다.

---

## 9. 화면·문구 원칙

기준은 **결정 41: 교직원 70%** 입니다(`docs/decisions.md:78`). 생성형 AI에 익숙하지 않은 교직원이 설명 없이 쓸 수 있어야 합니다.

| 원칙 | 구체적으로 | 근거 |
|---|---|---|
| 타이핑 대신 선택·끌어다 놓기 | 경로·모델은 선택 창, 목록, 끌어다 놓기로 받음. 행사 폴더 칸에서 '직접 입력'을 뺐고, 선택 창이 안 열릴 때만 붙여 넣는 칸을 보임 | 결정 41·45 (`docs/decisions.md:78`, `:82`) |
| 고급은 아코디언 | 동시 실행 수, 제한 시간, Node 경로, 도구 이름, 모듈별 모델, 양식 편집, MD 편집은 접힌 '고급'에 둠 | 결정 41·49 (`:78`, `:86`) |
| 있는 자료는 읽어서 채움 | 사람은 바뀌는 값만 고침. AI가 채운 값은 출처를 붙여 사람이 체크해 반영 | 결정 41·43·45 (`:78`, `:80`, `:82`) |
| 화면에서 바로 편집 | 문서는 한글 편집기로 화면에서 고치고, HWPX·PDF는 내려받기만 함 | 결정 42·49 (`:79`, `:86`) |
| 즉시 저장 | 설정에서 고르는 칸은 즉시, 글자 칸은 벗어날 때 저장하고 '저장됨'을 1.5초 보임(API 키·폴더 만들기는 예외) | 결정 46 (`:83`) |
| 쉬운 말 | 화면에 쓰지 않는 말: 마크다운, MD, 파싱, OCR, 업로드, 작업 id, JSON, 스키마. 대신 "읽은 글", "그림으로 읽음", "AI 사용량", "참고 자료" | `docs/event-import-design.md:129-132` |
| 조사 | 이름 뒤 '을/를', '이/가'는 `frontend/src/josa.ts`로 붙임 | 같은 곳 |
| 오류 문구 | 첫 줄은 쉬운 말, 원문은 접힌 '자세히'. pydantic 영어 오류는 한국어로 바꿔 보임 | `backend/app/llm/cli.py:320`, `backend/app/main.py:134-175` |
| 이탈 경고 | 저장하지 않은 변경이 있으면 떠나기 전에 경고(`useLeaveGuard`) | `frontend/src/hooks/useLeaveGuard.tsx:1-3` |
| 학교 디자인 | `Claude_Design_MD_UOU/DESIGN-UOU.md`와 `styles.css` 변수 사용 | `frontend/src/styles.css:1-6` |

- 금지어를 자동으로 막는 시험이나 린트는 없습니다. 리뷰에서 사람이 봅니다. 화면 문구를 바꾼 PR은 리뷰어가 위 표로 점검합니다.
- 새 설정 칸을 만들 때는 먼저 물어보세요. "교직원이 이 칸의 뜻을 아는가? 모르면 기본값으로 숨기거나 '고급'에 넣을 수 있는가?"

---

## 10. 안전·법적 원칙

### 10-1. 사람이 하는 일은 앱이 하지 않는다

- **전자결재 상신은 사람이 합니다.** 일정표의 '내부결재 상신', '결과보고 상신·결재 완료 확인'은 `human_only` 업무입니다(`backend/app/modules/registry.py:111-112`, `:127-129`).
- **품의·지출 결의(UWIN)는 앱 범위 밖입니다.** UWIN 연동 코드를 다시 넣지 않습니다(`docs/decisions.md:6`, `:12`).
- **메일·문자 발송도 사람이 합니다.** 앱은 문안과 파일만 만듭니다(결정 27, `docs/decisions.md:57`).
- **GitHub 이슈도 관리자가 올립니다.** 앱은 초안 파일과 복사용 명령만 만들고 GitHub 자격 증명을 다루지 않습니다(`backend/app/feedback/issue.py:216-240`).
- 기능 요청 분석 지침도 "앱이 직접 발송·상신·외부 계정 연동"을 범위 밖으로 분류합니다(`backend/app/prompts/feedback/analyze.md:21`). 이런 요청은 구현하지 말고 관리자와 상의하세요.

### 10-2. 바깥으로 요청을 보내지 않는다

- 앱은 `127.0.0.1`에만 엽니다. Host·same-origin 검사와 시작 토큰을 우회하는 코드를 넣지 않습니다(`backend/app/main.py:105-130`).
- 한글 편집기는 이 PC 안의 빌드본만 씁니다. 외부 studio 주소는 금지입니다(결정 42, `docs/decisions.md:79`). 외부 웹 글꼴을 끄고 빌드합니다(`docs/hwpx-edit-design.md:48-49`).
- 가져오기의 문서 읽기는 `KORDOC_OFFLINE=1`로 합니다(`backend/app/importer/convert.py:62`, 전달 방식은 `backend/app/exporter/kordoc.py:102-104`).
- AI가 만든 HTML은 앱 화면에 띄우지 않습니다. 서버가 그린 PNG·PDF로만 보이고, 내려받기에는 CSP sandbox를 겁니다(`docs/decisions.md:186`).
- 앱이 띄우는 CLI(claude·codex·gemini)는 사용자 MCP 서버를 끄고 돌립니다(`docs/decisions.md:209`).
- 새 CDN·분석 도구·원격 글꼴·원격 이미지를 넣지 마세요. 필요한 외부 호출(AI 공급자, 사용자가 배포한 Apps Script 등)은 설계 문서와 결정에 적힌 것뿐입니다.
- 시험에서 실제 네트워크에 나가지 마세요(6-3절).

### 10-3. 개인정보

- **AI 입력은 가리지 않습니다.** 대표 판단은 "행사 AI 입력에는 가릴 개인정보·중요정보가 없다"입니다(D4, `docs/decisions.md:245`). 학내/학외 구분, `onprem_only`, 가림 기능은 없앴습니다(D3, `:244`). 다시 넣지 마세요.
- AI와 무관한 장치는 그대로 지킵니다. 명단 보존·삭제, 서명부, 기능 요청을 보낼 때 전화 등 막기가 그렇습니다. **서명 그림과 결과보고 현장 사진은 어떤 AI 공급자에도 보내지 않습니다**(`README.md:101`).
- 행사가 끝난 뒤 개인정보는 알리고 확인을 받은 뒤 지우며, 삭제 기록을 남깁니다(결정 37, `docs/decisions.md:74`).
- 비밀값은 settings.json이 아니라 운영체제 보안 저장소에 둡니다(결정 36, `:73`).
- CSV·XLSX로 내보낼 때는 `backend/app/textsafe.py`로 수식 주입을 막습니다.

### 10-4. 라이선스·서체·로고

- **앱 라이선스는 미정입니다.** 정해지기 전까지 무단 사용·배포를 허락하지 않습니다(`README.md:247-250`). 저장소는 비공개이고, 학외에 보여도 되는 것만 넣습니다(결정 39, `docs/decisions.md:76`). 초대받은 저장소의 코드를 다른 곳에 올리지 마세요.
- **외부 코드를 넣으면** `THIRD_PARTY_NOTICES.md`에 이름·판·라이선스·쓰는 방식을 적습니다. 지금 적힌 것은 ReportAI(기법만 참고), kordoc, Playwright, python-multipart, pypdfium2, Pretendard입니다.
- **새로 더하는 외부 의존성은 판을 정확히 고정합니다**(파이썬 `==`, npm은 `^` 없이). 예: `backend/pyproject.toml:13-28`, `frontend/package.json:12-24`. 다만 기존 핵심 의존성(fastapi·uvicorn·pydantic·httpx·keyring·platformdirs, `pyproject.toml:7-12`)과 dev 의존성(pytest 등, `:33-34`)은 범위(`>=`)로 남아 있습니다.
- **rhwp-studio**: 편집기 코드는 MIT이고 고지는 `vendor/rhwp-studio/LICENSE.rhwp`에 있습니다. 함께 든 웹 글꼴(`vendor/rhwp-studio/fonts/`, WOFF2 38개)은 글꼴마다 라이선스가 다릅니다(OFL·LPPL·GUST·Cafe24 등). 목록은 `fonts/FONTS.md`, 원문은 `fonts/licenses/`와 `fonts/` 안의 라이선스 파일에 있습니다. 글꼴 파일을 고치거나 서브셋하거나 빼지 말고, 라이선스 파일과 함께 두세요. `THIRD_PARTY_NOTICES.md`에는 아직 rhwp-studio 항목이 없으니, 관련 PR을 할 때 더하면 좋습니다.
- **학교 CI 로고**: 학교 업무용 비상업 도구·문서에서만 씁니다. SVG 원본 경로 그대로 쓰고, 다시 그리거나 색을 바꾸거나 늘리지 않습니다(흰색판은 예외)(`Claude_Design_MD_UOU/DESIGN-UOU.md:375`, `:377`, `:430`, 결정 44).
- **윤고딕**: 저장소에 넣지 않습니다. 없는 PC는 Pretendard로 대신합니다(`docs/decisions.md:174`).
- **Pretendard**는 고치거나 서브셋하지 않은 원본을 LICENSE와 함께 둡니다(`backend/app/assets/fonts/pretendard/`).
- **AI 지침에 외부 글을 옮기지 않습니다.** 참고한 기법은 지침 파일 머리에 출처를 적고, 문장은 새로 씁니다(`THIRD_PARTY_NOTICES.md:7-13`).

---

## 11. 자주 막히는 곳

**Q. 설치 스크립트가 파이썬을 못 찾습니다.**
3.11 이상을 직접 설치해야 합니다. 스크립트는 설치해 주지 않습니다. 윈도우에서는 스토어 바로가기 `python`은 실패로 칩니다. `py -3.12` 등이 되도록 python.org 설치본을 쓰세요(`scripts/install.ps1:27-60`).

**Q. 커밋하려니 "파이썬 3.8 이상을 찾지 못해 커밋을 멈춥니다"가 나옵니다.**
훅이 파이썬을 못 찾은 것입니다. `bash scripts/install.sh --dev`로 `backend/.venv`를 만들면 해결됩니다(`.githooks/pre-commit:26-29`). 이 메시지 끝에 `--no-verify`로 건너뛰라는 옛 안내가 함께 나오지만 따르지 마세요(8-3절).

**Q. 프런트 로직 시험이 모두 skipped입니다.**
Node가 22.6보다 낮습니다(`backend/tests/test_changes_frontend.py:63-65`). Node를 올리세요.

**Q. 5173에서 화면은 뜨는데 `/api`가 403("접속 확인이 필요합니다")입니다.**
쿠키가 없습니다. 앱은 토큰이 없을 때 401이 아니라 403 `forbidden`을 냅니다(`main.py:302-305`). 터미널에 찍힌 `/auth?t=...` 주소를 한 번 여세요. 백엔드를 다시 켜면 토큰이 바뀌므로 다시 열어야 할 수 있습니다(`main.py:471-481`).

**Q. 5173에서 프록시 오류가 납니다.**
백엔드가 8765가 아닌 포트로 떴을 수 있습니다. vite 프록시는 8765에 고정돼 있습니다(`frontend/vite.config.ts:5`). 터미널의 주소를 보고 8765를 쓰는 다른 사본을 끄고, `UOU_EVENT_HELPER_PORT`도 주지 마세요(3-2절).

**Q. 문서 화면에 한글 편집기가 안 나오고 MD 편집만 보입니다.**
5173에서는 그럴 수 있습니다. `npm run build` 뒤 8765로 보세요. 8765에서도 안 보이면 `vendor/rhwp-studio/index.html`이 있는지 확인하세요. 없으면 `/rhwp/`가 404입니다(`backend/app/main.py:389-391`).

**Q. HWPX·PDF 내보내기 시험이 건너뛰어지거나 실패합니다.**
`bash scripts/install_exporter.sh`를 다시 돌리세요. kordoc 판이 고정값(4.24.80)과 다르면 스크립트가 멈춥니다(`scripts/install_exporter.sh:43-47`). 점검 API는 `GET /api/exporter/check`입니다.

**Q. 새로 만든 모듈이 화면에 안 보이고 API가 404입니다.**
공개 단계 밖이라 닫혀 있는 것입니다. `UOU_EVENT_HELPER_MODULES=<id>`로 띄우거나 설정의 '미리 써 보기 모듈'에서 켜세요(4-6절).

**Q. 계약 칸 하나 더했더니 `test_stage*_frontend_contract.py`가 깨집니다.**
정상입니다. `frontend/src/api.ts`의 같은 이름 interface에도 그 칸을 더하세요(4-3절).

**Q. `test_promo_render_jobs.py`만 가끔 실패합니다.**
실제 Chromium 렌더에 기대는 시험이라 흔들릴 수 있습니다(**추측**, 저장소에 기록은 없음). 단독으로 다시 돌려 보세요(6-4절).

**Q. MCP 다리를 고쳤는데 `test_mcp_bridge.py`가 import 때문에 실패합니다.**
`backend/mcp_bridge/`는 `app.*`를 import하면 안 됩니다. AST 시험이 막습니다(`backend/mcp_bridge/__init__.py:6-7`). 설정 폴더 규칙은 `mcp_bridge/session.py`에 따로 적혀 있으니, 앱 쪽 규칙을 바꾸면 거기도 함께 고치세요. 다리의 stdout은 MCP 프로토콜 전용이고, 로그는 stderr로만 냅니다(`backend/mcp_bridge/__main__.py:7-8`).

**Q. 시험용 설정 폴더로 띄운 앱에 MCP 다리를 붙였더니 "앱이 안 떠 있음"이 나옵니다.**
다리에도 같은 `UOU_EVENT_HELPER_CONFIG_DIR`을 줘야 합니다. 다리는 그 폴더의 `session.json`을 읽습니다(`backend/mcp_bridge/session.py:96-120`).

**Q. 윈도우에서 `.sh`나 훅이 이상하게 동작합니다.**
줄 끝이 CRLF로 바뀌었을 수 있습니다(2-3절, **추측**). `core.autocrlf`를 `input`이나 `false`로 바꾸고 다시 받으세요.

**Q. 처음 실행 화면이 계속 나옵니다.**
설정에 행사 루트(`events_root`)가 비어 있으면 `needs_setup`이 참이 됩니다(`backend/app/api/system.py:68`). 설정 파일이 깨져 있으면 덮어쓰지 않고 오류를 내니(`backend/app/settings.py:66-68`), 시험용 설정 폴더라면 지우고 다시 시작하세요.

---

## 12. 도움 받을 곳

| 무엇 | 어디로 |
|---|---|
| 버그·기능 제안·질문 | 이 저장소의 GitHub 이슈. 이 저장소의 라벨 규칙은 저장소 관리자에게 확인하세요. (참고: 앱의 요청함이 만드는 이슈 초안은 `bug`·`enhancement`·`question` 라벨만 씁니다. `backend/app/feedback/issue.py:31`. 이것은 관리자 설정 `issue_repo`로 보내는 초안의 규칙이지 이 개발 저장소의 규칙이 아닙니다.) |
| 설계 판단, `contracts.py` 변경, 새 결정, 단계 공개 | 이슈를 열고 **저장소 관리자**에게 확인 |
| 개인정보가 커밋됐거나 의심될 때 | push하지 말고 바로 **저장소 관리자**에게 |
| 행정 맥락(결재 흐름, 학교 서식 등)이 궁금할 때 | 먼저 `docs/decisions.md`와 해당 `docs/stage*-design.md`를 보고, 없으면 이슈로 질문 |

- 이슈와 PR에는 실제 이름·전화·메일·명단·캡처를 넣지 마세요. 시험 데이터로 재현해 주세요.
- 교직원(사용자)의 요청은 앱의 '기능 요청' 탭으로 들어옵니다. 저장소 관리자가 검토한 뒤 채택한 것만 이슈로 옮깁니다(`docs/stage7-design.md` 3-3, 결정 38·48). 그래서 이슈에 사용자 원문이 없는 것이 정상입니다.
