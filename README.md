# 행사의 여왕 (UOU_Event_Helper)

![행사의 여왕 시연 — 기본 정보 입력 → D-day 일정표 → 계획서 AI 초안](docs/readme-demo.gif)

**[▶ 소개 영상 보기(약 5분, 음성·자막)](https://dongjukim-79.github.io/UOU_Event_Helper/)** — 무엇을 해 주는지 소개하고, 지어낸 행사로 실제 화면을 시연합니다. 화면 속 행사·사람 이름·번호는 모두 예시입니다. 위 그림은 시연 1~3(공개된 1·2단계)을 빠르게 돌린 것입니다.

울산대학교 교직원이 학교 행사(세미나·공유회·경진대회 등)를 계획부터 마무리까지 치르는 동안 필요한 행정 산출물을 만들고 반복 작업을 대신하는 로컬 웹앱이다(옛 이름 '행사도우미' — 앱 화면·기본 행사 폴더 이름·일부 안내 문구에는 아직 옛 이름이 나온다).
행사 기본정보를 한 번 입력하면 일정표·문서 등 각 모듈이 그 정보를 가져다 쓴다.
각자 PC에 설치해 쓰며, 화면은 이 PC에서만 열리는 주소(`http://127.0.0.1:<포트>`)로 뜬다.

> 함께 개발하는 분은 [`CONTRIBUTING.md`](CONTRIBUTING.md)(공동개발자 안내서)부터 읽는다.

현재 모두에게 공개된 것:

- **1단계** — 행사 폴더와 기본정보, D-day 일정표, AI 공급자 설정, 사실 대조
- **2단계** — 글 문서 6종(계획서·예산표·협조 공문·장소 확보·시나리오·보도자료) 원고 쓰기와 HWPX·PDF 내보내기
- **선택: Claude 데스크톱·Claude Code 커넥터**(아래 절)와 앱 전역의 기능 요청 탭

3~7단계 모듈(명단·명패·자리배치·주차, 홍보물, 참석자 페이지와 행사 소개 페이지, 영수증, 결과보고·회고)은 **아직 공개 전**이다.
설정 화면의 '미리 써 보기 모듈'에서 고른 PC에서만 열리며, 화면·저장 형식이 바뀔 수 있다.

## 설치

필요한 것: **Python 3.11 이상**, **Node.js 20 이상**. 설치 스크립트는 이 둘을 확인만 하고 자동으로 설치하지 않는다. 없으면 안내를 보여주고 멈춘다.
설치 스크립트는 여러 번 실행해도 안전하다(이미 있는 가상환경은 그대로 쓴다).

### 1) 앱 폴더 받기

받은 압축 파일(zip)을 풀어 원하는 곳(예: 문서 폴더)에 둔다. git을 쓰면 `git clone <저장소 주소>`로 받아도 된다.
아래 명령은 모두 **이 앱 폴더 안에서** 실행해야 한다(다른 곳에서 실행하면 "No such file or directory"가 난다).

### 2) 터미널 열고 앱 폴더로 이동

- **맥**: Finder > 응용 프로그램 > 유틸리티 > **터미널**을 연다. `cd `(cd와 빈칸 하나)를 친 뒤 Finder에서 앱 폴더를 터미널 창으로 끌어다 놓고 Enter.
- **윈도우**: 시작 메뉴에서 **PowerShell**을 연다. `cd `를 친 뒤 앱 폴더 경로를 붙여 넣고 Enter(파일 탐색기 주소 칸에서 경로를 복사할 수 있다).

```bash
cd ~/Documents/UOU_Event_Helper      # 예시 — 실제로 앱 폴더를 둔 곳
```

`ls`(윈도우는 `dir`)를 쳐서 `scripts`·`backend`·`frontend` 폴더가 보이면 맞는 곳이다.

### 3) 설치 스크립트 실행

맥:

```bash
bash scripts/install.sh
```

윈도우 (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

실행 정책 때문에 막히면 `Set-ExecutionPolicy -Scope Process Bypass`를 먼저 입력한 뒤 `.\scripts\install.ps1`을 실행한다. `-Scope Process`는 그 창에만 적용되며 시스템 설정을 바꾸지 않는다.

설치 스크립트가 하는 일: `backend/.venv` 가상환경 만들기 → `pip install -e backend` → `frontend`에서 `npm ci`(잠금 파일이 없으면 `npm install`) → `npm run build`. 이어서 Claude 데스크톱 커넥터용 연결 다리(`pip install -e 'backend[mcp]'`)도 설치를 시도한다(실패해도 앱 설치는 계속된다). 건너뛰려면 맥은 `--no-mcp`, 윈도우는 `-NoMcp`.
시험 도구(pytest)까지 설치하려면 맥은 `--dev`, 윈도우는 `-Dev`를 붙인다.

## 실행

설치 때처럼 터미널을 열고 앱 폴더로 이동(`cd`)한 뒤:

```bash
bash scripts/run.sh                                        # 맥
powershell -ExecutionPolicy Bypass -File scripts\run.ps1   # 윈도우
```

백엔드 하나가 빌드된 화면을 함께 제공한다. 실행하면 브라우저가 저절로 열린다. 안 열리면 터미널에 나온 `http://127.0.0.1:…/auth?t=…` 주소를 복사해 브라우저 주소 칸에 붙여 넣는다.
**앱을 쓰는 동안 터미널 창은 닫지 않는다.** 끄려면 터미널에서 `Ctrl+C`.

- 브라우저만 닫았다가 다시 열 때: 앱(터미널 창)이 켜져 있으면 전에 쓰던 주소(보통 `http://127.0.0.1:8765/`, 즐겨찾기해 두면 편하다)로 그대로 열린다.
- "접속 확인이 끊겼습니다"가 나오면: 앱을 다시 켰거나 다른 브라우저로 연 것이다. 터미널에 나온 `…/auth?t=…` 주소로 다시 연다. 터미널 창을 닫았다면 앱을 다시 실행한다(새 주소로 브라우저가 열린다).

앱이 시작할 때마다 임의 토큰을 만들어 요청을 검사하므로, 같은 PC의 다른 프로그램이 마음대로 API를 부를 수 없다. 토큰은 앱을 켤 때마다 바뀌므로 앱을 끄면 예전 접속은 쓸 수 없다.

## 처음 설정

처음 실행하면 '처음 실행' 화면이 나온다.

1. **행사 루트 고르기** — 행사 폴더들이 들어갈 곳. 칸에는 이 PC의 문서 폴더 아래 `행사도우미`(맥 `/Users/<이름>/Documents/행사도우미`, 윈도우 `C:\Users\<이름>\Documents\행사도우미`)가 미리 채워져 있고, 없으면 [시작하기]가 만든다. 바꾸려면 맨 앞부터 적은 전체 경로를 넣는다(맥은 `~/Documents/…`도 된다). 동료와 함께 보려면 OneDrive나 NAS 폴더를 고른다. 행사 1건이 폴더 1개(`event.json` 등)다.
2. **프로필** — 문서에 들어갈 이름·부서·연락처.
3. **AI 공급자** — 기본은 구독 CLI **클로드**(`claude`)다. 설정 파일이 없으면 앱이 클로드 CLI 하나를 기본 공급자로 만들어 둔다. 처음 실행 화면과 설정의 [연결 시험]이 설치·판 번호·로그인 여부를 짧은 실제 호출로 확인하고, 안 되면 설치·로그인 방법과 다른 선택지를 안내한다. 모듈별로 다른 공급자를 지정할 수 있다.

   클로드 CLI 설치(공식 설치 스크립트, Node.js가 없어도 된다. [연결 시험]이 보여 주는 안내와 같다):

   ```bash
   curl -fsSL https://claude.ai/install.sh | bash            # 맥 (터미널)
   irm https://claude.ai/install.ps1 | iex                   # 윈도우 (PowerShell)
   ```

   Node.js 18 이상이 있으면 `npm install -g @anthropic-ai/claude-code`로도 설치할 수 있다(맥에서 권한 오류가 나면 위 방법을 쓴다).
   설치한 뒤 터미널에서 `claude`를 한 번 실행해 구독 계정으로 로그인(`/login`)하고, 앱에서 [연결 시험]을 다시 누른다.
   API 키 공급자(고급·옵션)를 고르면 모델 이름과 API 키를 꼭 넣어야 [시작하기]가 된다.

| 구분 | 종류 | 입력 | 미리 해 둘 것 | 기본 제한 시간 |
|---|---|---|---|---|
| **기본** | 구독 CLI 클로드 (`cli_claude`) | 종류만 고르면 된다 | `claude` CLI 설치 + 로그인 | 300초 |
| 대등한 선택지 | 구독 CLI 코덱스·제미나이 (`cli_codex` / `cli_gemini`) | 종류만 고르면 된다 | 그 CLI 설치 + 로그인 | 300초 |
| 고급·옵션 | API 키 (Anthropic / OpenAI / Gemini) | 모델 이름, API 키 | 각 회사에서 발급한 본인 키 | 180초 |
| 고급·옵션 | OpenAI 호환 API 주소 (`openai_compat`) | API 주소 예: `https://<API 주소>/v1`, 모델 이름, 필요하면 토큰 | 그 주소가 OpenAI 호환 `/chat/completions`를 제공해야 한다 | 180초 |

- CLI 셋은 대등하다. 하나가 실패해도 다른 공급자로 자동으로 넘기지 않는다.
- `openai_compat`은 OpenAI 호환 API 주소일 뿐 학내 서버를 뜻하지 않는다. 앱은 학내 LLM이 없는 것을 기본 전제로 한다.
- 모든 공급자를 똑같이 다룬다. 학내/학외 구분, 공급자에 따른 입력 가림·차단은 없다(2026-11-20 대표 결정, `docs/decisions.md`). 영수증 인식(그림 입력 포함)·만족도 주관식 요약·기능 요청 분석도 모든 공급자에서 쓸 수 있다. 서명 그림과 결과보고 현장 사진은 어떤 공급자에도 보내지 않는다.
- 키·토큰은 설정 파일에 저장되지 않고 **맥 키체인 / 윈도우 자격 증명 관리자**에 저장된다. 화면에는 "저장됨"만 보인다.
- 설정 형태의 예시는 [`examples/providers.example.json`](examples/providers.example.json)을 본다.
- 설정 파일 위치: 맥 `~/Library/Application Support/UOU_Event_Helper/`, 윈도우 `%LOCALAPPDATA%\UOU_Event_Helper\`(`AppData\Local`, Roaming 아님).

### 설정 화면에서 알아 둘 것

- **바로 저장** — 고르는 칸(선택·체크)은 바꾸는 즉시, 글자 칸은 칸을 벗어날 때 저장되고 카드 제목 옆에 '저장됨'이 잠깐 뜬다. [설정 저장] 막대는 저장 안 된 것이 남았을 때만 보인다. API 키는 그 칸의 [저장]으로 따로 저장한다.
- **글꼴** — 학교 서체(윤고딕 YDYGO135·155·165)나 부서 글꼴(.ttf·.otf·.ttc)을 '글꼴' 칸에 끌어다 놓거나 [파일 선택]·[폴더 선택]으로 넣는다. 앱이 설정 폴더 안 `fonts/`에 복사해 화면·인쇄·PDF에 쓴다(파일 하나 60MB, 모두 300개까지). 사용권을 가진 글꼴만 넣는다. 예전에 지정한 서체 폴더(`brand_font_dir`·`font_dirs`)는 그대로 계속 쓴다.
- **공휴일** — 관공서 공휴일(대체공휴일 포함)은 앱에 들어 있다(`backend/app/schedule/data/kr_holidays.json`, 지금 2026·2027년). 새 해는 앱 업데이트로 더한다. 학교 자체 휴일만 고급 설정의 '학교 휴일'에 넣는다.

예시 행사로 살펴보려면 [`examples/sample-event`](examples/sample-event) 폴더를 행사 루트에 복사한다([`examples/README.md`](examples/README.md)).

## 새 행사 — 자료에서 가져오기

'새 행사' 화면 맨 위 **자료에서 가져오기** 칸에 이미 만든 계획서·예산안, 지난 행사 폴더, 예전 문서(HWP·HWPX·DOCX·XLSX·PPTX·PDF·그림·zip)를 끌어다 놓거나 [파일 선택]·[폴더 선택]으로 고른 뒤 [분석해서 채우기]를 누른다. 고른 AI가 행사 이름·날짜·장소·프로그램·예산 등을 읽어 확인 판에 출처와 함께 보여 주고, 체크한 값만 칸에 들어간다. 자료에 없거나 직접 정해야 하는 것(날짜 등)은 '정해야 할 것'으로 남는다. 지난 행사 폴더의 명단·영수증은 읽지 않으며, 원하면 가져온 문서를 새 행사의 참고 자료로 남겨 계획서 초안 작성에 쓴다. 자세한 동작은 [`docs/event-import-design.md`](docs/event-import-design.md).

## 문서 고치기 — 화면에서 한글 문서 그대로

문서 화면 위쪽 **문서 고치기** 칸에서 AI 초안을 한글 문서 모양 그대로 보면서 고친다(한글 편집기 rhwp, 이 PC 안에서만 돈다). 다 고치면 [저장](⌘S)을 누른다. 저장하면 행사 기본정보와 맞는지 다시 검사하고, [HWPX·PDF 만들기]는 고친 문서를 그대로 내보낸다. 공문의 전자결재 본문 복사도 고친 글에서 만든다. AI가 문서를 새로 만들면 알림이 뜨고 [새 초안으로 다시 시작](고친 문서는 행사 폴더에 보관)과 [지금 편집본 계속 쓰기] 중에 고른다. 예전처럼 원고(MD)를 직접 고치려면 아래 접힌 '고급'을 연다. 편집기는 `vendor/rhwp-studio/`에 들어 있고 다시 만들 때는 `bash scripts/build_rhwp_studio.sh`. 자세한 동작은 [`docs/hwpx-edit-design.md`](docs/hwpx-edit-design.md).

## 기능 요청 — AI로 정리

앱 상단의 기능 요청 탭에는 한 칸에 편하게 적는다. AI가 정해져 있으면 [AI로 정리]가 요청서(제목·불편한 점·바라는 것·재현 순서·관련 화면·종류 추정)를 만들어 주고, 칸마다 고칠 수 있다. 보낼 때는 정리본과 원문을 함께 보내며(합쳐 2,000자), 전화번호 등 개인정보 검사는 합친 글에 다시 돌린다. AI가 없으면 원문만 보낸다. 관리자는 요청함 화면에서 1건씩 AI 추천(고칠 만함·검토 필요·보류·범위 밖, 중복 추정은 앱이 판단)과 이유를 보고 상태는 직접 정한다. 요청함 주소·이슈 저장소 설정은 설정 화면이 아니라 요청함 화면 안(관리 열쇠가 있는 PC)에 있다.

## 선택: Claude 데스크톱·Claude Code 커넥터

Claude 데스크톱(또는 Claude Code) 대화창에서 "2차 공유회 계획서 초안 써서 저장해 줘"처럼 말하면, Claude가 행사의 여왕의 행사 사실·작성 지침을 읽고 계획서·협조 공문 초안을 **새 초안(생성본)** 으로 저장하게 하는 MCP 커넥터다. 설계는 [`docs/mcp-design.md`](docs/mcp-design.md).

- 커넥터(`backend/mcp_bridge`)는 얇은 다리다. 판정·검사·표 끼우기는 켜져 있는 앱이 한다. **앱을 먼저 켜 둬야 한다**(꺼져 있으면 "행사도우미 앱을 먼저 켜 주세요"로 끝나고, 앱을 대신 띄우지 않는다).
- 저장은 늘 초안이다. 문서가 아직 없으면 첫 초안이 바로 현재본이 되고, 현재본이 있으면 앱 화면에서 사람이 고른다: [행사 목록] → 문서 카드 [열기] → '새 생성본이 있습니다' 알림의 [새 생성본 보기] → [현재본으로 바꾸기]. 저장 뒤 앱이 자기 AI 공급자로 검토·재작성을 한 번 더 돌린다. 내보내기·결재·발송은 지금처럼 사람이 한다.
- 커넥터가 할 수 있는 범위는 [설정] 화면 아래쪽 **'Claude 데스크톱 연결 (MCP)' 칸의 허용 범위**(끄기 · 읽기만 · 읽기 + 작성 지침·검사 · 읽기 + 작성 지침·검사 + 초안 저장, 기본 읽기만)가 정한다. 범위를 고른 뒤 그 칸의 [이 범위로 적용]을 눌러야 바뀐다([설정 저장]과 따로). 범위를 바꾸면 커넥터 토큰이 새로 발급된다. 토큰은 앱이 `session.json`(설정 폴더, 0600)에 쓰고 커넥터가 호출마다 다시 읽으므로 등록 문구에는 비밀값이 없다.

### 1) 설치 (한 번)

설치 스크립트가 이미 설치했다면 건너뛴다([설정] 화면의 MCP 칸에 '연결 다리 설치됨'이 보이면 된 것이다). 직접 설치하려면:

```bash
cd backend
.venv/bin/pip install -e '.[mcp]'          # 윈도우: .venv\Scripts\pip.exe install -e ".[mcp]"
```

같은 가상환경에 `uou-event-helper-mcp` 실행 파일이 생긴다(`python -m mcp_bridge`로도 돈다). 공식 MCP Python SDK `mcp==1.30.0`(MIT)을 쓴다.

### 2) 등록

아래 경로는 이 저장소를 `/Users/<이름>/Dev/UOU_Event_Helper`에 둔 맥 기준이다. 다른 곳에 두었으면 앞부분을 바꾼다(앱의 `GET /api/mcp/access`가 이 PC의 실제 경로로 된 등록 문구를 돌려준다). 앱은 사용자 설정 파일을 고치지 않는다 — 아래 내용을 직접 넣는다.

**Claude 데스크톱** — `~/Library/Application Support/Claude/claude_desktop_config.json`(윈도우 `%APPDATA%\Claude\claude_desktop_config.json`)의 `mcpServers`에 추가하고 데스크톱을 다시 켠다.

```json
{
  "mcpServers": {
    "uou-event-helper": {
      "command": "/Users/<이름>/Dev/UOU_Event_Helper/backend/.venv/bin/uou-event-helper-mcp",
      "args": [],
      "env": { "UOU_EVENT_HELPER_MCP_LEVEL": "draft" }
    }
  }
}
```

**Claude Code**

```bash
claude mcp add uou-event-helper -s user -e UOU_EVENT_HELPER_MCP_LEVEL=draft -- \
  /Users/<이름>/Dev/UOU_Event_Helper/backend/.venv/bin/uou-event-helper-mcp
```

- `UOU_EVENT_HELPER_MCP_LEVEL`: `read`(행사 찾기·개요·문서 읽기 3개만, 기본값) 또는 `draft`(작성 지침·검사·초안 저장까지 6개). 실제 허용은 'Claude 데스크톱 연결 (MCP)' 칸의 허용 범위가 정한다(초안 저장은 '읽기 + 작성 지침·검사 + 초안 저장' 범위).
- 앱 설정 폴더를 바꿔 쓰는 경우(`UOU_EVENT_HELPER_CONFIG_DIR`)에는 같은 값을 `env`에 넣는다.
- 앱 안 [만들기]가 띄우는 클로드 CLI는 사용자 MCP를 끄고 돌므로, 전역으로 등록해도 앱이 이 커넥터를 다시 부르지 않는다.

### 3) 써 보기

앱을 켠 뒤 대화창에서 "이번 주 행사의 여왕 할 일 알려 줘"(읽기), "○○ 공유회 계획서 초안 써서 저장해 줘"(초안). Claude는 저장 전에 무엇을 어디에 저장하는지 요약을 보이고 승인을 받는다. 데스크톱 `+` 메뉴(Claude Code는 `/mcp__uou-event-helper__write_plan`)에 `write_plan`·`write_doc`·`weekly_checkup` 프롬프트가 있다.

## 개발

백엔드는 개발 모드(`UOU_EVENT_HELPER_DEV=1`)로, 프런트는 Vite 개발 서버로 따로 띄운다.

```bash
# 터미널 1 — 백엔드 (개발 모드)
UOU_EVENT_HELPER_DEV=1 bash scripts/run.sh

# 터미널 2 — 프런트 (바뀐 코드가 바로 반영됨)
cd frontend
npm run dev
```

윈도우에서는 터미널 1을 `$env:UOU_EVENT_HELPER_DEV = '1'; .\scripts\run.ps1`로 띄운다.

## 시험

```bash
bash scripts/install.sh --dev        # 처음 한 번 (윈도우: install.ps1 -Dev)
cd backend
.venv/bin/python -m pytest -q        # 윈도우: .venv\Scripts\python.exe -m pytest -q
```

시험은 실제 AI 서버·외부 API·학교 시스템에 접속하지 않으며, 보안 저장소에 실제 값을 쓰지 않는다.

커밋 전 개인정보 형태 검사: 설치 스크립트가 `git config core.hooksPath .githooks`를 걸어, 커밋할 때 추가된 줄에서 전화·주민번호·차량번호·학번·키·메일 형태를 찾으면 커밋을 막는다(`scripts/pii_precommit.py`, 허용 목록은 그 파일 머리말). 시험 표본은 `tests/fixtures/` 아래 `010-0000-xxxx`·`example.com`·`가상NN` 같은 지어낸 값만 쓴다. 지어낸 값이 확실한데 걸리면 확인 뒤 한 번만 `git commit --no-verify`로 건너뛴다. 저장소 전체 점검은 `python3 scripts/pii_precommit.py --all`.

## 폴더 구조

```
backend/            Python(FastAPI) 백엔드
  app/
    main.py         앱 생성, 라우터 연결, 빌드된 화면 제공
    contracts.py    영역 사이의 계약(설정·일정·산출물·사실 대조·API 응답 형태)
    settings.py     사용자 설정(비밀이 아닌 것)
    secrets.py      보안 저장소(키체인 / 자격 증명 관리자)
    events/         event.json 모델, 행사 폴더 읽기·쓰기, 산출물 '기본정보 바뀜' 판정
    modules/        모듈 선언 형식과 등록부
    llm/            AI 공급자(CLI·API·OpenAI 호환), 라우터, 연결 점검 안내
    checks/         사실 대조, 학교 서식 규칙 검사
    schedule/       D-day 기본 업무, 날짜 계산, 공휴일
    api/            HTTP 엔드포인트
  mcp_bridge/       선택: Claude 데스크톱·Claude Code 커넥터(stdio MCP 서버, app.*를 import하지 않는 얇은 다리)
  tests/
frontend/           React + Vite + TypeScript 화면
examples/           지어낸 예시 행사와 공급자 설정 예시
docs/               설계 문서
scripts/            설치·실행 스크립트 (맥 .sh / 윈도우 .ps1), 커밋 전 개인정보 형태 검사, 한글 편집기 빌드
vendor/rhwp-studio/ 한글 편집기(rhwp-studio 0.9.1 빌드본, MIT) — 앱이 /rhwp/로 내준다
.githooks/          커밋 전 훅(core.hooksPath로 연결)
```

## 문서

- [`docs/decisions.md`](docs/decisions.md) — 설계 합의(무엇을 왜 이렇게 정했는지)
- [`docs/stage1-design.md`](docs/stage1-design.md) — 1단계(뼈대) 설계

## 저장소에 넣지 않는 것

`.gitignore`로 막아 두었다.

- 참고자료(`1. Procedure/`)와 조사 원본(`_local/`) — 개인정보와 계정 정보가 들어 있다
- 행사 데이터(`events/`) — 행사 폴더는 저장소 밖(행사 루트)에 둔다
- 비밀값과 개인 설정 — `.env`, `.env.*`(`.env.example` 제외), `*.key`, `*.pem`, `config.local.*`
- 가상환경·빌드 산출물 — `.venv/`, `node_modules/`, `dist/`, `*.egg-info/`, 각종 캐시
- 운영체제·편집기 파일 — `.DS_Store`, `Thumbs.db`, `.idea/`, `.vscode/`

이 밖에 실제 결재 문서·과거 행사 문서·참석자 명단, 외부 엔진 코드, 키·비밀번호·서버 주소·부서 코드도 넣지 않는다(`docs/decisions.md` 4장).

## 라이선스

미정. 정해지기 전까지 무단 사용·배포를 허락하지 않는다.

<!-- family:start -->
## 함께 만든 도구

같은 제작자(Kim DongJu · dongjukim@ulsan.ac.kr)가 만들어 공개한 도구입니다.

- **[UWIN MCP](https://github.com/dongjukim-79/uwin-mcp-dist)** — UWIN ERP 업무를 AI 앱에 말로 시키는 자동화 도구 — 품의·예산·출장 등 저장까지 · [소개 페이지](https://dongjukim-79.github.io/uwin-mcp-dist/intro.html)
- **[울산대 규정 MCP](https://github.com/dongjukim-79/uou-rule-mcp)** — 울산대학교 현행 규정 전체를 AI에서 조문 근거로 검색·인용하는 MCP 서버 · [소개 페이지](https://dongjukim-79.github.io/uou-rule-mcp/)
- **[가명화 MCP](https://github.com/dongjukim-79/pseudonymizer-mcp)** — 생성형 AI로 민감자료를 다룰 때 개인정보를 내 PC에서 가역 가명화하는 엔진 + MCP 서버 · [소개 페이지](https://dongjukim-79.github.io/pseudonymizer-mcp/)
- **[주차등록 자동화 도우미](https://github.com/dongjukim-79/uou-parking-helper)** — QR로 모은 행사 참석자 차량번호를 nicepark 웹할인시스템에 일괄 등록하는 Windows·macOS 프로그램 · [소개 페이지](https://dongjukim-79.github.io/uou-parking-helper/)
- **[UOU 디자인 문법 (정본)](https://github.com/dongjukim-79/uou-design-md)** — 울산대 업무용 화면·문서·홍보물 디자인 규칙(DESIGN-UOU.md)과 학교 로고 SVG
- **[UOU 디자인 문법 · 울리니 공식형](https://github.com/dongjukim-79/uou-design-ulrinee-classic)** — 정본 디자인 문법 + 공식 마스코트 울리니(공식형)
- **[UOU 디자인 문법 · 울리니 모던형](https://github.com/dongjukim-79/uou-design-ulrinee-modern)** — 모던형 디자인 문법 + 공식 마스코트 울리니
<!-- family:end -->
