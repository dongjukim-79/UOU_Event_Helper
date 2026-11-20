# 1단계(뼈대) 설계

`docs/decisions.md`의 결정을 전제로 한다. 1단계는 뒤의 모든 모듈이 올라갈 바탕이며, 사용자가 직접 쓸 수 있는 산출물은 D-day 일정표 하나다.

## 1. 1단계가 끝나면 되는 것

1. 앱을 띄우고 행사를 만든다. 기본정보를 입력하면 행사 폴더와 `event.json`이 생긴다.
2. 행사 화면에서 D-day 일정표를 본다. 오늘 할 일과 기한이 지난 일이 맨 위에 나온다.
3. 설정에서 모델 공급자를 등록하고 연결 시험을 한다. 전역 기본과 모듈별 지정을 고른다.
4. 내부 기능으로 다음이 동작한다(2단계부터 화면에 드러남):
   - 외부 모델 호출 시 개인정보 가림·복원
   - 생성 문서와 `event.json`의 사실 대조
   - 모듈 등록부(모듈이 자기 입력·허용 모델·일정을 선언)
   - 기본정보 변경 시 영향받는 산출물 표시
5. 맥과 윈도우에서 같은 명령으로 설치·실행된다.

## 2. 저장소 구조

```
backend/                    Python 3.12, FastAPI
  app/
    main.py                 앱 생성, 라우터 연결, 정적 파일(빌드된 프런트) 제공
    settings.py             사용자 설정 읽기·쓰기 (비밀이 아닌 것)
    secrets.py              keyring 래퍼 (맥 키체인 / 윈도우 자격 증명 관리자)
    events/
      schema.py             event.json 모델(Pydantic)
      store.py              행사 폴더 만들기·읽기·쓰기·목록
      artifacts.py          산출물 메타와 '기본정보 바뀜' 판정
    modules/
      registry.py           모듈 선언 모음
      manifest.py           모듈 선언 형식
    llm/
      base.py               공급자 공통 인터페이스
      openai_compat.py      온프레미스(OpenAI 호환 HTTP)
      cli.py                claude / codex / gemini CLI 하위 프로세스
      api.py                개인 API 키 (Anthropic / OpenAI / Gemini)
      router.py             전역 기본 + 모듈별 지정 → 공급자 선택, 외부 허용 검사
      masking.py            가림·복원
      queue.py              생성 작업 줄 세우기(동시 실행 수 제한)
    checks/
      facts.py              사실 대조
      format_rules.py       학교 서식 규칙 검사
    schedule/
      template.py           기본 D-day 업무 목록
      planner.py            행사일 기준 날짜 계산·상태
    api/                    HTTP 엔드포인트(행사, 일정, 설정, 공급자)
  tests/
frontend/                   React + Vite + TypeScript
prompts/                    기본 지침 (2단계부터)
examples/                   지어낸 예시 행사와 예시 양식 묶음
docs/
scripts/                    설치·실행 스크립트 (맥 .sh / 윈도우 .ps1)
```

실행은 백엔드 하나가 빌드된 프런트를 함께 제공하는 방식이다. 주소는 `http://127.0.0.1:<포트>`이고, 외부 인터페이스에는 열지 않는다.

## 3. 행사 폴더

```
<행사 루트>/
  2026-12-04_연구성과공유회/
    event.json              기본정보 (원본)
    schedule.json           D-day 일정표의 행사별 상태
    outputs/
      <모듈 id>/
        <산출물 파일들>
        meta.json           생성 기록 (어떤 기본정보를 썼는지, 모델, 시각)
    receipts/               영수증 원본 (6단계)
    private/                개인정보 (명단·서명·차량번호) — 3단계부터
    log/
      deletions.jsonl       개인정보 삭제 기록 (7단계)
```

- 행사 루트는 처음 실행할 때 사용자가 고른다. 기본값은 `문서/행사도우미`. 동료와 공유하려면 OneDrive나 NAS 폴더를 고르면 된다.
- 폴더 이름은 `행사 시작일_행사명`(파일명에 못 쓰는 문자는 뺌). 폴더 이름이 바뀌어도 행사는 `event.json`의 `id`로 식별한다.
- 동시 편집 충돌은 1단계에서 막지 않는다. 저장할 때 `event.json`의 `revision`이 읽을 때와 다르면 덮어쓰지 않고 다시 불러오게 한다.

## 4. event.json

```json
{
  "schema_version": 1,
  "id": "e_01JD3...",
  "revision": 7,
  "title": "2026 연구성과 공유회",
  "kind": "공유회",
  "purpose": "…",
  "summary": "…",
  "starts_at": "2026-12-04T14:00:00+09:00",
  "ends_at":   "2026-12-04T17:00:00+09:00",
  "venue": { "name": "○○관 101호", "kind": "강의실", "map_url": null },
  "audience": { "description": "교원·직원·대학원생", "capacity": 40, "external": false },
  "organizer": { "department": "○○센터", "co_hosts": [] },
  "program": [
    { "start": "14:00", "end": "14:10", "title": "개회 및 인사말", "owner": "센터장" }
  ],
  "budget": {
    "source": "○○사업비",
    "items": [
      { "name": "다과비", "unit_price": 5000, "quantity": 40, "unit": "명", "note": "" }
    ]
  },
  "template_bundle": "example-default",
  "modules": ["schedule"],
  "notes": "",
  "created_at": "…",
  "updated_at": "…"
}
```

- 합계·요일·소요 시간처럼 계산할 수 있는 값은 저장하지 않고 코드가 매번 계산한다. AI에게 줄 때도 코드가 계산한 값을 넣는다.
- 담당자 이름·전화는 행사가 아니라 사용자 설정(`profile`)에 둔다. 문서에 필요할 때 거기서 가져온다.
- `kind`는 고정 목록(세미나, 공유회, 경진대회, 설명회, 워크숍, 기타)이며 D-day 기본 업무를 고를 때 쓴다.
- 필드를 추가할 때는 `schema_version`을 올리고 이전 버전을 읽어 올리는 변환 함수를 함께 둔다.

## 5. 모듈 선언

모듈은 코드에 다음을 선언한다. 등록부가 이것을 모아 화면과 일정표와 모델 라우터에 쓴다.

```python
ModuleManifest(
    id="plan",
    name="계획서(안)",
    stage=2,
    requires=["title", "starts_at", "venue.name", "purpose"],   # 없으면 생성 버튼이 막히고 무엇이 빠졌는지 표시
    uses=["program", "budget", "audience"],                      # 바뀌면 '기본정보 바뀜' 판정에 씀
    reads_artifacts=["budget_table"],                           # 다른 모듈 산출물, 있으면 씀
    external_model_allowed=True,                                 # decisions.md 9·14번
    handles_personal_data=False,                                 # True면 외부 호출 전 가림 필수
    schedule=[ScheduleTask(key="plan", title="계획(안) 작성·내부결재", offset_days=-40)],
)
```

**기본정보 바뀜 판정**: 산출물을 만들 때 `meta.json`에 `uses`·`requires` 필드들의 값 해시를 기록한다. 행사 화면을 열 때 현재 값의 해시와 비교해 다르면 그 산출물에 "기본정보 바뀜(일시)" 같은 표시를 붙인다.

## 6. AI 호출 계층

### 공통 인터페이스

```python
class Provider(Protocol):
    id: str
    locality: Literal["onprem", "external"]
    async def generate(self, req: GenRequest) -> GenResult: ...
    async def check(self) -> ProviderStatus: ...       # 설정 화면의 연결 시험

GenRequest:  system, messages, json_schema (선택), temperature, max_tokens, timeout
GenResult:   text, parsed (json_schema를 줬을 때), model, usage, elapsed
```

### 구현 3종

| 종류 | 방식 | 차이를 흡수하는 곳 |
|---|---|---|
| `openai_compat` | `httpx`로 `POST {base_url}/chat/completions`, Bearer 토큰 | 옵션 `disable_thinking: true` → `chat_template_kwargs.enable_thinking=false`. 구조화 출력은 `response_format`. 본인 기본(DGX)은 생각 모드가 기본 켜짐이라 설정값으로 끈다 |
| `cli` | `claude -p --output-format json`, `codex exec`, `gemini -p`를 하위 프로세스로 | 도구 사용 금지 옵션, 작업 폴더는 빈 임시 폴더. 구조화 출력은 claude는 지시·스키마를 표준 입력에 넣고 결과에서 JSON을 찾는다(윈도우 `.cmd`의 cmd.exe 재해석을 피하려고 명령줄에 두지 않음), codex `--output-schema`, gemini는 지원이 없어 결과 문자열에서 JSON을 찾는다 |
| `api` | `httpx`로 각 사의 HTTP API를 직접 호출(SDK 의존 없음) | 인증 헤더, 생각 모드 끄기, 구조화 출력 방식이 각자 다르다 |

CLI와 API는 모두 `locality="external"`이다. `openai_compat`는 주소(`base_url`의 호스트)가 학내(`ulsan.ac.kr`)·tailnet(`100.64.0.0/10`, `*.ts.net`)·사설망·이 PC(`localhost` 등)일 때만 `"onprem"`이고, 그 밖의 주소(예: 학외 OpenAI 호환 서비스)는 `"external"`로 보아 가림과 외부 금지 검사를 한다. 사용자가 직접 바꿀 수 없고, 화면에는 판정 결과만 보여 준다.

### 라우터

1. 모듈별 지정이 있으면 그 공급자, 없으면 전역 기본.
2. 모듈이 `external_model_allowed=False`인데 공급자가 external이면 막고 이유를 표시한다.
3. 공급자가 external이고 요청에 개인정보가 들어갈 수 있으면(`handles_personal_data=True`이거나 명단이 문맥에 있으면) 가림 단계를 거친다.
4. 생성 작업은 `queue.py`를 지난다. 공급자별 동시 실행 수를 설정값으로 둔다(DGX 기본 2, CLI 1, API 3).

### 가림·복원

외부 공급자로 나가는 모든 요청이 지나는 한 곳이다.

| 대상 | 찾는 방법 | 바꾸는 값 |
|---|---|---|
| 이름 | 행사의 명단(3단계부터)과 사용자 프로필의 이름을 사전으로 정확히 일치 | `[이름1]` |
| 휴대전화·유선전화 | `01[016789]-?\d{3,4}-?\d{4}`, `0\d{1,2}-\d{3,4}-\d{4}` | `[전화1]` |
| 이메일 | 일반 이메일 형태 | `[메일1]` |
| 차량번호 | `(\d{2,3}|[가-힣]{2}\d{2})[가-힣]\d{4}` | `[차량1]` |
| 주민등록번호 | `\d{6}-[1-4]\d{6}` | `[주민번호]` (복원하지 않음) |

- 같은 값은 한 요청 안에서 같은 기호를 쓴다. 응답이 오면 기호를 원래 값으로 되돌린다.
- 보내기 직전에 원래 값이 하나라도 남아 있으면 보내지 않고 오류를 낸다(이중 확인).
- 응답에 없는 기호(예: `[이름7]`)가 나오면 그대로 두고 사실 대조에서 표시한다.
- 무엇을 몇 개 가렸는지 산출물 `meta.json`에 기록한다(값은 기록하지 않음).
- 이름 사전 방식이라 명단에 없는 이름은 가려지지 않는다. 사용자가 자유 입력란에 다른 사람 이름을 적으면 그대로 나간다. 설정 화면에 이 점을 적어 둔다.

## 7. 사실 대조

문서(Markdown)를 받으면 `event.json`과 코드 계산값으로 검사한다. 결과는 항목 목록이고, 화면은 문서 옆에 표시한다. 문서를 고치지는 않는다.

| 검사 | 내용 | 수준 |
|---|---|---|
| 필수 사실 누락 | 모듈이 지정한 사실(행사명, 일시, 장소 등)이 문서에 없음 | 오류 |
| 요일 | 문서의 모든 날짜를 찾아 요일 표기가 실제 요일과 맞는지 | 오류 |
| 근거 없는 날짜 | 문서의 날짜가 행사 일시·D-day 일정·프로그램에 없음 | 주의 |
| 금액 | 문서의 금액이 예산 항목·단가·합계 중 하나와 맞는지 | 주의 |
| 표 합계 | Markdown 표에 "합계" 행이 있으면 나머지 행의 합과 같은지 | 오류 |
| 인원 | 문서의 인원수가 `audience.capacity`와 다름 | 주의 |
| 남은 기호 | 복원되지 않은 `[이름n]` 등 | 오류 |

날짜는 `2026. 12. 4.`, `2026.12.4`, `2026-12-04`, `12월 4일`, `12. 4.(금)` 형태를 찾는다. 연도가 없으면 행사 연도로 본다.

### 학교 서식 규칙 (`format_rules.py`)

규정에서 확인한 것만 넣는다: 날짜 표기 `2026. 12. 4.`, 시각 24시각제 `14:00`, 본문·붙임 끝의 `끝.`. 위반은 "주의"로 표시한다. 항목 번호 체계는 양식 묶음마다 달라 2단계에서 양식 묶음별 설정으로 넣는다.

## 8. D-day 일정표

### 기본 업무 목록

행사 종류(`kind`)와 켜진 모듈에 따라 고른다. 날짜는 행사 시작일 기준 날 수다. 아래는 초안이며, 사용자는 행사마다 업무를 더하거나 빼거나 날짜를 옮길 수 있다.

| 기준 | 업무 | 연결 모듈 | 선행 |
|---|---|---|---|
| D-45 | 행사 기본정보 확정 | — | |
| D-40 | 계획(안) 작성·예산표 | 계획서, 예산표 | 기본정보 |
| D-35 | 내부결재 상신 (사람) | — | 계획(안) |
| D-30 | 장소 확보 신청 (일찍 예약 권장, 규정 기한 아님) | 장소 확보 | 내부결재 |
| D-28 | 협조 공문 발송 | 협조 공문 | 내부결재 |
| D-25 | 홍보물 시안·발주 | 포스터, 현수막 | 계획(안) |
| D-21 | 참석자 모집 시작 | 모집 페이지 | 홍보물 |
| D-10 | 행사 시나리오 작성 | 시나리오 | |
| D-7 | 장소 신청 기한 (해송홀·학생회관 7일 전, 체육관 1주일 전) | 장소 확보 | |
| D-7 | 모집 마감·명단 정리 | 참석자 명단 | 모집 |
| D-5 | 참석자 안내 메일·문자 | 안내 문자 | 명단 |
| D-3 | 명패·자리배치·서명부 출력 | 명패, 자리배치, 서명부 | 명단 |
| D-2 | 주차 등록 | 주차 | 명단 |
| D-1 | 리허설·최종 점검 | — | 시나리오 |
| D-day | 행사 진행, 서명 받기 | 전자서명부 | |
| D+1 | 만족도조사 발송 | 만족도조사 | |
| D+2 | 영수증·증빙 올리기 | 영수증 인식 | 행사 진행 |
| D+3 | 회고 기록 | 회고 | |
| D+14 | 결과보고 | 결과보고 | 회고, 영수증 |
| D+14 | 개인정보 파기 확인 | — | 결과보고 |

- 선행 관계는 알려주기만 하고 막지 않는다(결정 6번).
- "사람" 업무(내부결재 상신 등)는 앱이 할 일이 없다는 표시만 하고, 사용자가 완료를 체크한다.
- 주말·공휴일에 떨어지는 날짜는 행사 전 업무(D-n)는 앞 평일로 당기고, 행사 뒤 업무(D+n)는 다음 평일로 미룬다. 행사 당일 업무(D-day)는 행사가 주말이어도 행사일 그대로 둔다. 어느 쪽도 행사일을 넘어 옮기지 않는다. 공휴일 목록은 앱에 연도별로 내장하고 사용자가 추가할 수 있다. 업무 날짜가 내장 목록에 없는 연도에 걸리면 일정 화면에 알린다(`ScheduleView.uncovered_years`).
- 이 행사에서 뺀 업무는 일정표 아래 '뺀 업무' 목록에 남아 다시 넣을 수 있다(`ScheduleView.removed`).
- 행사일이 바뀌면 사용자가 날짜를 직접 옮기지 않은 업무만 다시 계산한다.

### 상태

`schedule.json`에 업무별 `status`(예정·진행 중·완료·건너뜀), 직접 바꾼 날짜, 메모를 둔다. 상태는 사용자가 바꾸고, 모듈이 산출물을 만들면 해당 업무를 "진행 중"으로 올린다.

## 9. 설정

설정 파일 위치는 `platformdirs`의 사용자 설정 폴더(맥 `~/Library/Application Support/UOU_Event_Helper/`, 윈도우 `%APPDATA%\UOU_Event_Helper\`).

```
settings.json
  events_root          행사 루트 경로
  profile              이름·부서·전화 (문서용, 외부 전송 시 가림 대상)
  providers[]          id, kind, base_url, model, options, concurrency, locality(자동)
  default_provider     전역 기본
  module_providers{}   모듈별 지정
  engines              주차 엔진 경로 (3단계)
  holidays_extra[]     사용자가 추가한 휴일
  brand_font_dir       학교 서체(윤고딕) 폴더 (선택). 없으면 저장소의 Claude_Design_MD_UOU/UOU_CI_font
```

윤고딕은 상용 서체라 저장소에 넣지 않는다. 각자 PC의 서체 폴더를 백엔드가 `/api/brand/…`로 내주고, 폴더가 없으면 대체 서체(Pretendard·Apple SD Gothic Neo·Noto Sans KR·맑은 고딕)로 그린다.

키·토큰·비밀번호는 여기에 두지 않고 `keyring`에 서비스 `UOU_Event_Helper`, 이름 `provider:<공급자 id>`로 넣는다(`secrets.provider_key`). 설정 화면에는 "저장됨"만 보인다.

## 10. HTTP API (1단계분)

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | `/api/events` | 행사 목록 (루트 아래 폴더를 훑음). **2단계 A0에서 응답이 배열 → `{events, skipped}`로 바뀜, 하위 호환 없음**(stage2-design 1-3) |
| POST | `/api/events` | 행사 만들기 |
| GET / PUT | `/api/events/{id}` | 기본정보 읽기·저장 (`revision` 확인) |
| GET | `/api/events/{id}/schedule` | 일정표 (계산된 날짜·상태) |
| PATCH | `/api/events/{id}/schedule/{task}` | 업무 상태·날짜·메모 |
| GET | `/api/events/{id}/artifacts` | 산출물 목록과 '기본정보 바뀜' 표시 |
| GET | `/api/modules` | 모듈 등록부 |
| GET / PUT | `/api/settings` | 설정 (비밀값 제외) |
| PUT / DELETE | `/api/secrets/{name}` | 비밀값 저장·삭제 |
| POST | `/api/providers/{id}/check` | 연결 시험 |
| GET | `/api/brand/fonts.css` | 윤고딕 `@font-face`(400=YDYGO135, 600=YDYGO155, 700=YDYGO165). 폴더·파일이 없으면 빈 CSS(200) |
| GET | `/api/brand/fonts/{name}` | 서체 파일. 위 세 이름만 허용(그 밖·경로 조작은 404), `font/ttf`, 하루 캐시 |

모든 요청은 앱이 시작할 때 만든 임의 토큰을 요구한다(브라우저 화면에는 첫 접속 때 쿠키로 전달). 같은 PC의 다른 프로그램이 마음대로 부르는 것을 막기 위해서다. 쿠키는 포트를 가리지 않아 127.0.0.1의 다른 포트 페이지도 실어 보내므로, 상태를 바꾸는 요청(POST·PUT·PATCH·DELETE)을 쿠키만으로 받을 때는 `Sec-Fetch-Site: same-origin` 또는 같은 출처 `Origin`을 함께 요구한다. 주차 런처에서 인증 없는 API가 문제로 지적된 것을 반복하지 않는다.

## 11. 화면 (1단계분)

1. **처음 실행**: 행사 루트 고르기, 프로필 입력, 모델 공급자 하나 등록.
2. **행사 목록**: 행사명, 날짜, D-day, 다음 할 일.
3. **행사 만들기·기본정보**: 4장의 항목. 프로그램과 예산 항목은 표 입력. 저장하면 합계·요일을 바로 보여준다.
4. **행사 화면**: 위에 "오늘 할 일·기한 지남", 아래에 D-day 일정표(목록형). 오른쪽에 켜진 모듈 카드(2단계부터 채워짐).
5. **설정**: 공급자 목록(종류·주소·모델·연결 시험), 전역 기본, 모듈별 지정 표, 공휴일, 행사 루트, 학교 서체 폴더(선택).

화면 디자인은 `Claude_Design_MD_UOU/DESIGN-UOU.md`를 따른다(색·글자 변수는 `frontend/src/styles.css`의 `:root`, 이름은 문서 키 그대로). 머리글은 학교 시그니처 SVG(`frontend/public/brand/`, 공식 원본 그대로 복사) + 앱 이름 + 화면 탭만 두고 학교 홈페이지의 상단 메뉴·푸터는 흉내 내지 않는다. 파비콘은 로고마크 SVG. 노랑은 '오늘' 강조와 키보드 초점에만, 오류·주의 색은 문서에 없어 대비 AA를 넘는 두 색(#B3261E, #8A4F00)만 따로 정했다. 폭 375px에서도 화면 전체가 옆으로 밀리지 않는다(넓은 표는 표 칸 안에서만 민다).

## 12. 시험

| 대상 | 시험 |
|---|---|
| event.json | 읽기·쓰기 왕복, 버전 변환, `revision` 충돌 |
| 가림 | 전화·이메일·차량번호·이름 각 형태, 복원 왕복, 원래 값이 남으면 전송 거부 |
| 사실 대조 | 틀린 요일, 틀린 합계, 빠진 장소, 근거 없는 날짜·금액을 일부러 넣은 문서 |
| 일정 | 주말·공휴일 당김, 행사일 변경 시 재계산, 직접 바꾼 날짜 보존 |
| 라우터 | 외부 금지 모듈 + 외부 공급자 → 거부, 모듈별 지정 우선 |
| 공급자 | 가짜 서버로 요청 형식 확인. 실제 DGX 연결은 수동 시험 1회 |
| 설치 | 맥·윈도우에서 설치 스크립트 → 실행 → 행사 하나 만들기 |

## 13. 이 단계에서 하지 않는 것

- 문서 생성 화면, 양식 묶음, HWPX 변환 (2단계)
- 명단·개인정보 폴더 사용 (3단계) — 가림은 프로필 이름과 형태 검사로만 시험
- 엔진 연동 (3단계)
- 인스톨러(.dmg/.exe) — 1단계는 스크립트 설치. 패키징은 동료 배포 전에 따로 정한다
