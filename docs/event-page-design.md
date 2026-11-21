# 행사 소개 페이지 설계 (QR·링크로 여는 행사 안내)

> 상태: 1차 구현 (2026-11-21). 실기기 확인(B-12~B-14) 전이라 5단계와 같이 미리 써 보기로만 열린다. 구현 뒤 세 관점 검토의 확인된 지적 14건을 고쳤다.
> 전제: `decisions.md`, `stage4-design.md`(홍보물·QR), `stage5-design.md`(참석자가 여는 페이지·Apps Script 웹 앱), `changes-design.md`(바뀜 판정), `mcp-design.md`.
> 참고 조사: 이벤터스(event-us.kr) 행사 6곳의 PC·휴대폰 화면(2026-11-21, playwright로 읽기만 함). 화면 사진은 `.playwright-mcp/eventus/`(저장소 밖, gitignore)에 있다.
> 근거 표기: `파일:줄`은 이 저장소 코드다(경로는 `backend/app/` 기준, 커밋 `6874a47`). **[확인]**은 코드·문서에서 직접 본 것, **(추정)**은 확인하지 못한 판단이다.
> 검토: 초안을 세 관점(코드 사실·구현 가능성·사용자 흐름)으로 검토했다. 지적 47건 중 반박을 견딘 43건을 반영한 판이다. 검토로 새로 생긴 기본값(행사 취소·연기, 외부 신청 주소, 이름 공개 규칙 등)은 12장에 모았다.

---

## 0. 정한 것 (2026-11-21, 대표 결정)

| # | 질문 | 결정 |
|---|---|---|
| E1 | 어디에 올리나 | **둘 다.** 화면 틀은 하나로 만든다. 기본은 기존 Apps Script 웹 앱의 새 페이지 종류로 올린다. 같은 내용을 **HTML 파일로도 내보내** 다른 곳에 올릴 수 있게 한다 |
| E2 | 포스터·현수막 QR이 가리키는 곳 | **소개 페이지.** 소개 페이지의 [신청하기]가 모집 페이지(신청 폼)로 이어진다. 모집을 닫은 뒤에도 소개는 남고 버튼만 '접수 마감'으로 바뀐다 |
| E3 | 열림 기간 | **행사 종료 + 30일**까지 전체 내용을 보인다. 끝난 뒤에는 맨 위에 '종료된 행사입니다' 띠를 둔다. 그 뒤에는 행사명·문의처만 남은 안내 화면으로 바꾼다. 기간은 행사마다 바꿀 수 있고, 사람이 언제든 [닫기]로 먼저 닫을 수 있다 |
| E4 | 소개글 | **AI 초안 + 사람 확인.** AI가 행사 입력과 계획서를 바탕으로 참석자에게 말하듯 쓴다. 사람이 고치고 [확인]을 눌러야 올라간다. 날짜·장소·금액 같은 사실은 소개글에 쓰지 못한다(코드가 정보 칸에 넣는다) |
| E5 | 발표자 공개 | 기본은 **소속·발표 주제만** 보인다. 이름은 행사마다 켜고, 켤 때 '발표자에게 공개 동의를 받았습니다' 확인을 받는다. 사진은 1차에서 뺀다 |
| E6 | 장소·현장 안내 | **소개 페이지 전용 칸.** 행사 입력(`event.json`)은 그대로 둔다. '찾아오는 길' 칸을 두고 3단계 안내 문안 값을 가져올 수 있게 한다. 지도는 끼우지 않고 [지도 보기] 링크로 둔다 |
| E7 | 대표 이미지 | 웹 배너 **새 판형(1200×630)** 을 만든다. 포스터 대표 시안의 테마를 이어받고 행사명·일시·로고만 넣는다. HTML 판의 첫 화면과 카톡 미리보기에 쓴다. 웹 앱판은 사진 없이 글자로 된 첫 화면이다 |
| E8 | 바뀌는 소식 | **알림 칸 + 바뀜 띠.** 첫 화면 바로 아래에 '알림'(날짜 + 한두 줄, 최대 5개)을 둔다. 일시·장소가 바뀌면 앱이 '다시 올리기 필요' 띠를 띄우고 알림 문구 초안을 제안한다 |
| E9 | 공개 시점 | **5단계와 함께.** 모집 페이지 옆의 5단계 모듈로 두고 지금은 '미리 써 보기'로만 연다. 실기기 확인 목록에 소개 화면·카톡 미리보기 항목을 더해, 그 확인이 끝나면 함께 공개한다 |

---

## 1. 범위와 완료 조건

### 1-1. 되는 것

1. **입력**: 행사 화면 **[행사 소개 페이지]** 에서 소개글 초안을 만들고(AI) 고친 뒤 [확인]한다. 찾아오는 길·알림·발표자 공개 범위·행사 상태(정상·취소·연기)를 정한다.
2. **미리보기**: 휴대폰 모양과 PC 모양을 본다. 실제 올릴 화면 틀(`Page.html`의 소개 화면)을 로컬에서 그대로 그린 것이다(5-5).
3. **[페이지 올리기]**
   - 웹 앱에 올린다. 처음에는 `test` 상태라 주소를 아는 사람만 볼 수 있고, 맨 위에 '시험 중' 띠가 붙는다.
   - 담당자가 자기 휴대폰으로 열어 보고 [휴대폰으로 열어 봤습니다]를 누른다. 그러면 [공개]로 `open`이 된다.
4. **QR**: 포스터·현수막 QR 기본값이 소개 페이지 주소가 된다(E2). 이미 인쇄·발주한 것은 바꾸지 않는다(6-4).
5. **[HTML 내보내기]**
   - 한 폴더(`index.html` + 배너 + `.ics`)와 zip을 만든다.
   - 올린 주소를 넣으면 카톡 미리보기용 `og:` 태그가 완성된다(7장).
6. **바뀜**: 일시·장소·식순·모집 주소가 바뀌면 웹 앱판·HTML 판 따로 '다시 올리기' 띠가 뜨고, 알림 문구 초안이 제안된다(9장).
7. **기간이 지나면**: 종료 + 30일이 지나면 웹 앱이 알아서 '안내만' 화면으로 바꾼다. 그 뒤 정한 기한에 웹 앱 저장소에서 지운다(6-3).

### 1-2. 범위 밖 (1차)

- 발표자 사진, 지도 끼워 넣기, 게시판형 공지, 질문 게시판, 다국어(영문판)
- 방문 수 세기(조회수). 웹 앱 할당량을 쓰므로 필요해지면 따로 정한다
- 소개 페이지에서 바로 신청 받기. 신청은 모집 페이지(p=a) 또는 사람이 넣은 외부 신청 주소가 받는다
- 학교 홈페이지 CMS에 자동으로 올리기. 사람이 내보낸 파일을 올린다
- 온라인 행사(Zoom 등) 전용 처리. 앱 전체가 오프라인 행사를 전제로 한다(`events/schema.py:17` VenueKind). 접속 주소는 찾아오는 길 '기타'나 알림에 사람이 적는다

### 1-3. 완료 조건

| # | 조건 | 확인 방법 |
|---|---|---|
| 1 | 실제 행사 1건에서 포스터 QR로 소개 페이지를 열고 [신청하기]로 모집 페이지까지 간다 | 회고, 실기기 확인 B-12 |
| 2 | 모집을 닫은 뒤 같은 QR로 소개 페이지가 그대로 보이고 버튼만 '접수 마감'이다 | B-13 |
| 3 | HTML 판을 한 곳 이상에 올려 카톡에 붙였을 때 배너·행사명이 미리보기로 뜬다 | B-14 |
| 4 | 웹 앱에 올린 소개 설정과 HTML 판에 명단 값이 0건이다. 이름 공개를 켜지 않은 행사는 발표자 이름(`owner`)과 이름 사전의 이름도 0건이다 | 시험(11장) |
| 5 | 1~5단계 시험, 소개 페이지 시험, Apps Script 하네스 시험이 모두 통과한다 | `pytest`, `node tests/gas/run.js` |

---

## 2. 화면 구성

이벤터스 조사에서 가져온 것과 버린 것이다.

- **가져옴**
  - 첫 화면 한 장에 핵심을 넣는다(행사명·한 줄 요약·일시·장소·신청 버튼).
  - 정보 줄(일시·신청 기간·비용·장소)과 [캘린더에 추가].
  - 일정 카드, 발표 카드, 장소 + [지도 보기], 현장 안내(NOTICE), 문의.
  - 휴대폰 아래쪽에 늘 떠 있는 신청 막대.
- **버림**
  - 본문을 긴 포스터 이미지 한 장으로 대신하는 방식. 본 6곳 중 4곳이 이랬다. 검색이 안 되고 휴대폰에서 글자가 작다.
  - 게시판형 공지·질문 게시판(본 곳 모두 비어 있었음), 추천 행사, 구독.

### 2-1. 구간 순서 (휴대폰 기준, 위에서 아래로)

| 순서 | 구간 | 내용 | 비어 있으면 |
|---|---|---|---|
| 0 | 확인 띠 | "울산대학교 {부서} {행사명} 안내 페이지입니다. 이 주소가 맞는지는 부서 공지(공문·홈페이지)에 실린 주소와 비교하거나 {문의처}(으)로 확인하세요." 5단계 사칭 대응 문구(`attendee/gas/Page.html:143`)와 같은 틀이다. 종류 자리(`CTX.label`)에 '안내'를 넣는다 | 늘 보임 |
| 1 | 첫 화면 | 작은 꼬리표(행사 종류), 행사명, 한 줄 요약, 일시(요일), 장소, 상태 배지, [신청하기] | 한 줄 요약이 없으면 줄을 뺌 |
| 2 | 알림 | 날짜 + 한두 줄, 최대 5개, 최근 7일 것은 '새' 표시 | 구간을 숨김 |
| 3 | 정보 | 일시 + [캘린더에 추가] · 신청 기간 · 비용(기본 '무료') · 대상·정원 · 장소 | 신청 기간을 모르면 그 줄을 뺌 |
| 4 | 소개 | 확인한 소개글(두세 문단) | 구간을 숨김. 확인 안 된 글은 내보내지 않는다 |
| 5 | 일정 | 식순 카드: 시각 · 순서명 · (발표면) 소속·주제 · (이름 공개 시) 이름 | 식순이 없으면 숨김 |
| 6 | 발표 | 발표 카드: 주제 · 소속 · (이름 공개 시) 이름 | 발표 행이 없으면 숨김 |
| 7 | 찾아오는 길 | 장소명 · 주소 · [지도 보기] · 주차 · 대중교통 · 도착 시각 · 준비물 · 링크(배치도 등) · 기타 | 항목별로 빈 줄을 뺌 |
| 8 | 신청 유도 | "지금 신청하세요" + [신청하기] | 신청 버튼이 초록일 때만 보임(2-2) |
| 9 | 문의 | 주관 부서 · 부서 대표 전화 · 부서 메일 | 부서명만 |
| 10 | 바닥 | 공동주관, "이 페이지는 행사도우미로 만들었습니다" 한 줄 | — |

- **휴대폰 신청 막대**: 아래에 늘 뜬다. 왼쪽은 상태 배지, 오른쪽은 신청 버튼이다(색·글자는 2-2).
- **PC 화면**: 본문 폭 최대 720px 한 단이다. 이벤터스의 오른쪽 따라오는 상자는 두지 않는다. 웹 앱판은 구글 iframe 안에서 뜨므로 두 단 배치의 이득이 작다(추정).
- **글자**: 본문 16px 이상, 행간 1.7이다. 일시 표시는 `promo/values.py:77` `datetime_text`를 쓴다(여러 날이면 양쪽 날짜, 24시각제, `2026. 12. 10.(목)` 서식).
- **(사용자 검토 반영, 2026-11-21)** 소개글·알림 같은 여러 줄 칸은 문단 안 줄바꿈을 그대로 보인다. [지도 보기]·[캘린더에 추가]·링크 단추는 손가락으로 누르기 쉽게 높이 44px 이상으로 한다. 문의처의 전화번호·메일은 눌러서 바로 걸거나 보낼 수 있게 한다(그 밖의 링크는 https만, 5-4).

### 2-2. 상태별 변화

위 줄일수록 먼저 본다. 판정 함수는 `Page.html` JS 한 곳에 둔다(5-1 ctx 계약).

| 때 | 상태 배지 | 신청 버튼 | 맨 위 띠 |
|---|---|---|---|
| 행사 취소(`event_status="취소"`) | '취소' | 숨김. [캘린더에 추가]·신청 막대도 숨김. 옛 신청 기간 줄을 그대로 두지 않는다 | '취소된 행사입니다 · {status_note}' |
| 행사 연기(`"연기"`) | '연기' | 숨김. 일시 줄은 '추후 안내', 캘린더 숨김. 옛 신청 기간 줄을 그대로 두지 않는다 | '일정이 연기되었습니다 · {status_note}' |
| 종료+30일 뒤(또는 [닫기]) | — | — | 안내만 화면(6-2) |
| 종료 ~ 종료+30일 | '종료' | 숨김 | '종료된 행사입니다' |
| 시작 ~ 종료(여러 날 포함) | '진행 중' | 회색 '접수 마감' | '진행 중인 행사입니다' |
| 시작일 당일, 시작 전 | '오늘' | 모집 상태대로(아래 줄들) | '오늘 {시각}에 시작합니다' |
| 연결된 모집 없음 + 외부 신청 주소(`apply_url`) 있음 | '신청 받는 중' | 초록 [신청하기] → `apply_url` | — |
| 연결된 모집 없음 + 외부 주소도 없음 | 없음 | 숨김. 대신 '신청 방법' 줄(포스터 `apply_text`) | — |
| 모집 전(모집 `draft`·`test` 또는 창 시작 전) | '신청 예정 · {시작일}' | 회색 '신청 예정' | — |
| 대기 접수(정원 참, `on_full=waitlist`) | '대기 접수' | 초록 [대기 신청] → 모집 주소 | — |
| 정원 마감(정원 참, `on_full=close`) | '정원 마감' | 회색 '정원 마감' | — |
| 모집 마감 | '접수 마감' | 회색 '접수 마감' | — |
| 모집 중 | '모집 중 · D-n' | 초록 [신청하기] → 모집 주소 | — |

- **모집 마감**으로 보는 경우는 다음과 같다.
  - 모집 `closed`
  - 창이 지남, 삭제 기한(`purge_by`)이 지남
  - 14세 미만 행사(`under14`)
  - 모집 설정을 웹 앱에서 읽을 수 없음(6-5)
- **'연결된 모집 없음'** 은 소개 설정에 모집 page_id가 아예 없을 때만이다. 모집이 있었는데 지워진 경우는 '모집 마감'이다. 접수가 끝난 행사에 '별도 신청 없이 오시면 됩니다'가 뜨지 않게 하려는 것이다.
- **종료 시각**은 `ends_at`이다. 없으면 `starts_at`으로 본다(`attendee/config.py:74` `_end`와 같은 규칙). '종료' 배지, `visible_until` 기본값, 삭제 시점, `.ics`의 DTEND가 모두 이 값을 쓴다.

---

## 3. 데이터 원천

원칙은 기존과 같다. **사실은 코드가 원천에서 끼우고, AI는 소개글만 쓴다**(결정 21, `pipeline/generate.py:1-15`). 명단(`private/roster/`)은 읽지 않는다. `private/names.json`은 이름 **검사**(4-2)에만 쓰고, 공개 값의 원천으로는 쓰지 않는다.

| 항목 | 원천 | 비고 |
|---|---|---|
| 행사명·종류 | `event.json` title·kind | |
| 한 줄 요약 | 입력 `headline`만 | 비어 있으면 줄을 뺀다. 처음에는 `promo/values.py:160` `brief_suggestion`처럼 summary 첫 문장에서 날짜·시각·장소를 지운 값을 **제안**만 한다. summary를 그대로 내보내지 않는다(옛 날짜가 남는 사고 방지) |
| 일시 | `event.json` starts_at·ends_at | 2-2 종료 규칙 |
| 장소명 | `event.json` venue.name | |
| 대상·정원 | `event.json` audience.description·capacity | 모집 페이지 정원(`RecruitPageInputs.capacity`)이 있으면 그 값 |
| 주관·공동주관 | `event.json` organizer.department·co_hosts | |
| 식순 | `event.json` program(start·end·title·section·affiliation·topic) | `note`(비고·큐)는 내부용이라 쓰지 않는다. `owner`는 이름 공개를 켤 때만 쓴다(8장) |
| 발표 | `blocks/generators.py:191` talk_rows와 같은 판정(소속이나 주제가 있는 행) | |
| 신청 주소·모집 상태 | `outputs/recruit_page/inputs.json`(page_id·window·status·tokens·capacity·on_full) | 모집 주소는 `attendee/tokens.py:107` 조립 함수 그대로. 웹 앱판은 모집 상태를 실시간으로 읽는다(6-5) |
| 외부 신청 주소 | 입력 `apply_url` | 이 앱 모집 페이지가 없을 때만 쓴다(12장 질문 2) |
| 신청 방법(신청 주소가 없을 때) | `outputs/poster/inputs.json` apply_text | |
| 비용 | 입력 `fee`(기본 "무료") | 예산·재원 값은 쓰지 않는다 |
| 소개글 | 입력 `intro`(AI 초안 → 사람 확인) | 4-2 |
| 찾아오는 길 | 입력 `directions` | 3단계 안내 문안(`outputs/notice/inputs.json`)에서 가져올 수 있다(4-1). 지도 링크 기본값은 `venue.map_url` |
| 알림 | 입력 `notices` | |
| 행사 상태 | 입력 `event_status`·`status_note` | `event.json`은 건드리지 않는다(연기는 starts_at이 필수라 표현할 수 없음) |
| 문의 | 포스터 `contact` → 없으면 '부서명 + 설정의 부서 대표 전화' | 담당자 실명·휴대전화는 쓰지 않는다(`stage5-design.md:179`). 판정은 `checks/promo.py:217` `contact_findings`를 쓴다. 소개 페이지에서는 그 '주의'를 '오류'로 올려 [페이지 올리기]·[내보내기]를 막는다 |
| 대표 이미지 | 웹 배너 판형(7-3) | HTML 판만 |

---

## 4. 입력과 소개글

### 4-1. 입력 모델 `EventPageInputs` (`outputs/event_page/inputs.json`, 개인정보 없음)

`PageCommon`(`contracts.py:1760`)을 이어받는다.

- **쓰지 않는 칸**: `max_responses`·`last_seq`·`under14`·`consent_version`. 기본값으로 둔다.
- **`test_checked_at`**: 6-2의 [휴대폰으로 열어 봤습니다] 확인 시각으로 쓴다. 서버 칸이라 PUT inputs로는 바뀌지 않는다.
- **`purge_by`**: 로컬이 계산해 싣는다(6-3).

```text
EventPageInputs(PageCommon):
  headline: str = ""                 # 한 줄 요약(80자). 사람이 확정한 값만 내보냄
  fee: str = "무료"                   # 40자
  apply_url: str = ""                # 외부 신청 주소(구글폼 등). https만. 연결된 모집 페이지가 없을 때만 씀
  event_status: "정상"|"취소"|"연기" = "정상"
  status_note: str = ""              # 80자 (예: "일정은 추후 안내드립니다")
  intro: str = ""                    # 확인한 소개글(1,200자, 빈 줄로 문단)
  intro_draft: str = ""              # AI 초안(확인 전)
  intro_confirmed_at: datetime|None  # [확인] 시각. intro가 바뀌면 None
  intro_source_hash: str = ""        # 확인할 때의 바탕 사실 해시(행사명·종류·목적·개요·식순 주제)
  show_speaker_names: bool = False   # E5
  speaker_consent_at: datetime|None  # 이름 공개를 켤 때 찍음. 켜려면 필수
  directions: Directions
  notices: list[Notice] (≤5)
  visible_until: datetime|None       # None = 종료 + 30일(E3, 종료 규칙은 2-2)
  export_base_url: str = ""          # HTML 판을 올린 주소(7-2). https만
  export_marker: str = ""            # HTML 판 행사 표식(7-2). 내보낼 때 무작위로 만듦. page_id가 아님
  qr_target: "webapp"|"export" = "webapp"   # 포스터 QR이 가리킬 판(6-4)
  noindex: bool = True               # 검색엔진에 싣지 않음(12장 질문 6)

Directions:
  address: str = ""          # 100자
  map_url: str = ""          # https만. 비면 venue.map_url
  parking: str = ""          # 200자
  transit: str = ""          # 200자
  arrive_by: str = ""        # 40자 (예: "13:50까지 도착")
  bring: str = ""            # 200자 (준비물)
  links: list[Link] (≤5)     # Link(name 40자, url https만) — 배치도·주차 안내 등
  etc: str = ""              # 300자

Notice:
  date: date
  text: str                  # 120자
```

- **크기**: 글자 수 상한은 웹 앱 속성 크기(6-1)에서 거꾸로 잡았다. 한글 1자가 UTF-8로 3바이트라, 상한을 모두 채우면 사실 값까지 약 9,000바이트가 된다. 그래서 웹 앱에는 속성 두 개로 나눠 싣는다(6-1).
- **주소 검사**: `apply_url`·`map_url`·`links[].url`·`export_base_url`은 `https://`만 받는다. `javascript:`·`data:`는 422로 막는다. 웹 앱 화면에서도 다시 거른다(5단계 링크 규칙과 같음).
- **안내 문안에서 가져오기**: [안내 문안에서 가져오기] 단추로 한다. 대응은 다음과 같다.
  - address → address
  - parking_note → parking
  - links → links
  - arrive_by(`HH:MM`) → "HH:MM까지 도착"
- **자동 채우기와 어긋남 표시**: 소개 페이지 화면을 처음 열 때 안내 문안 값이 있으면 자동으로 한 번 채운다. 그러나 일정상 소개 페이지는 D-26, 안내 문안은 D-5 무렵에 쓰므로 처음에는 대개 비어 있다. 그래서 안내 문안 값이 생기고 소개 페이지 값과 다르면 찾아오는 길 화면에 '안내 문안과 다름 [가져오기]'를 띄운다. 문자 안내와 웹 안내가 엇갈리지 않게 하려는 것이다.

### 4-2. 소개글 AI 초안 (E4)

글 문서(2단계)와 같은 생성 파이프라인을 쓰되, 문서가 아니라 입력 칸 하나를 채운다.

- **입력**: 행사명·종류·목적·개요·대상, 식순의 순서명·발표 주제·소속, 계획서 현재본의 '추진 배경 및 목적' 절(있으면). 이름·연락처·예산은 넣지 않는다.
- **지침**(`prompts/event_page/intro.md`, 새 파일)
  - 참석 예정자에게 말하듯 '~합니다'체로 두세 문단, 600자 안팎으로 쓴다.
  - 공문체 표현('~하고자 함', '추진', '기대 효과')을 쓰지 않는다.
  - 날짜·요일·시각·장소·금액·인원 수를 쓰지 않는다. 그 값은 정보 칸에 따로 나온다.
  - 사람 이름을 쓰지 않는다. 행사명은 써도 된다.
- **검사**: 생성 직후, 사람이 고친 뒤 [확인] 때, 올리기·내보내기 때 돈다.
  - **사실 원문 섞임**: 4단계 `find_fact_leaks`(`promo/values.py:224`)를 소개글용으로 거른다.
    - 행사명 항목은 뺀다. 그대로 쓰면 행사명을 부르는 거의 모든 소개글이 막힌다.
    - 날짜·요일·시각·장소·전화·메일은 그대로 잡는다.
    - 금액(`\d[\d,]*\s*(만\s*)?원`)과 인원(`\d+\s*명`, `선착순`) 패턴을 더한다.
    - 구현은 `find_fact_leaks`에 종류 거르개 인자를 더하거나 소개글 전용 감싸개를 둔다.
  - **이름**: 이름 사전(`private/names.json`)과 맞춰 본다. 사전 자체는 화면에 보이지 않는다.
  - **문의처 형태**: `contact_findings`(휴대전화·개인 메일)를 오류로 올린다.
  - **길이**: 1,200자 초과면 막는다.
  - 걸리면 그 줄을 짚어 주고 [확인]·올리기를 막는다.
- **검사 대상 넓히기**: 첫 화면과 `og:description`에 바로 나가는 `headline`, 식순 `title`·`section`에도 사실 섞임·이름 검사를 돌린다(올리기·내보내기 관문).
  - `headline`이 걸리면 올리기를 막는다.
  - `title`·`section`의 이름은 이름 공개가 꺼져 있을 때만 막는다. 예: '환영사 — ○○○ 총장'.
  - 날짜 섞임은 주의로 띄운다. 식순 이름에 날짜가 들어가는 일이 드물어서다.
- **공급자**: 설정의 기본 공급자(클로드 CLI, 2026-11-20 결정). 검토·다시 쓰기는 하지 않는다. 짧은 글이고 사람이 반드시 확인하기 때문이다.
- **MCP**: 2차에서 `get_writing_brief`·`check_draft`·`submit_draft`에 대상 `event_page.intro`를 더한다. 저장은 `intro_draft`에만 하고, `intro` 확정은 늘 사람이 한다(`mcp-design.md` 비범위 원칙과 같음).

### 4-3. 화면 (`/events/:id/pages/event_page`)

- **들어가는 길**: 5단계 참석자 페이지 입구(`frontend/src/pages/stage5/AttendeePage.tsx`)의 `switch(module)`에 `case 'event_page'`를 더한다. 새 화면은 `frontend/src/pages/stage5/EventInfoPage.tsx`다.
- **목록 상수**: `frontend/src/api.ts`의 `ATTENDEE_PAGE_MODULES`에 `'event_page'`를, `ATTENDEE_PAGE_MODULE_LABELS`에 `event_page: '행사 소개 페이지'`를 더한다.
- **탭 구성**
  1. **소개글**: [AI로 초안 만들기] · 초안 고치기 · 검사 결과 · [확인]
  2. **찾아오는 길**: 칸들, [안내 문안에서 가져오기], 어긋남 표시
  3. **알림**: 날짜 + 한 줄, 추가·삭제·순서. 바뀜에서 온 초안은 [넣기]를 눌러야 들어간다
  4. **공개 범위**: 이름 공개 스위치(켤 때 동의 확인 창), 행사 상태(정상·취소·연기 + 한 줄)
  5. **미리보기**: 휴대폰 · PC
  6. **올리기**: [페이지 올리기] · [휴대폰으로 열어 봤습니다] · [공개] · [닫기] · 주소 복사 · QR(SVG·PNG) · [HTML 내보내기]
- **행사 상태를 바꿀 때**: 취소·연기로 바꾸면 앱이 모집 페이지 [닫기]를 권한다. HTML 판이 있으면 '다시 내보내기 필요' 띠를 띄운다.

---

## 5. 화면 틀 하나, 두 판

### 5-1. 원칙과 ctx 계약

참석자 화면은 지금도 `attendee/gas/Page.html` 한 파일이 `ctx`(JSON) 하나로 그린다(`Code.gs:83-95`). 소개 화면도 **같은 파일 안의 새 화면**으로 넣는다. 그래서 세 곳이 같은 화면 코드를 쓴다.

| 판 | ctx를 만드는 곳 | `now` | 모집 상태 |
|---|---|---|---|
| 웹 앱판(`doGet p=i`) | `Code.gs` `publicCtx_` | 서버 시각(`now_()`, R6) | 웹 앱이 실시간으로 읽은 값(6-5) |
| HTML 판 | 로컬 Python | `null` → 방문자 기기 시각 | 내보낼 때의 값 |
| 로컬 미리보기 | 로컬 Python(HTML 판과 같은 함수) | 미리보기 시각 | 지금 로컬이 아는 값 |

- **ctx 내용**: 사실과 원시 값만 담는다.
  - 행사 starts_at·ends_at
  - 모집 연결 여부, 모집 window·상태 코드(`none/draft/test/open/closed`), 정원 판정(`full`·`waitlist`)
  - `event_status`, `visible_until`, `now`
- **판정은 한 곳**: 2-2 표의 배지·버튼·띠를 고르는 함수는 `Page.html` JS 한 곳에만 둔다. Python과 `Code.gs`는 판정하지 않고 값만 넣는다.
- **키 맞춤**: Python이 만든 ctx와 `publicCtx_`의 `p=i` ctx는 키 집합이 같아야 한다(11장 시험).

### 5-2. 디자인

- **색**: 학교 토큰을 쓴다. primary `#006B3C`, primary-deep `#004D2B`, accent `#F2A900`(큰 글자만), ink `#1A1A1A`, canvas-warm `#F7F7F5`(`stage4-design.md:130`).
- **강조색 바꾸기**: 지금 `Page.html`은 파란 강조색(`--acc:#0b4ea2`)과 시스템 글꼴을 쓴다(`Page.html:8-10`). 소개 화면을 넣을 때 **`Page.html` 전체 강조색을 학교 초록으로 바꾼다.** 소개에서 신청으로 넘어갈 때 인상이 갈리지 않게 하려는 것이다. 신청·서명·만족도 화면의 대비는 다시 잰다(4.5:1 이상).
- **글꼴**: 시스템 글꼴 스택 그대로 둔다.
  - 웹 앱판은 외부 자원을 쓸 수 없다(`stage5-design.md:425-430`).
  - 윤고딕은 웹 배포 사용권이 확인되지 않았다.
  - HTML 판도 1차는 같은 스택이다(12장 질문 7).
- **웹 앱판 첫 화면**: 초록 바탕(`#006B3C`)에 흰 글자로 꼬리표·행사명·요약·일시·장소를 쓴다(이미지 없음, E7).
- **로고**: 웹 화면 껍데기에 넣지 않는다는 기존 원칙(`stage4-design.md:153`)을 따른다. 예외로 HTML 판 배너 이미지 안에는 들어간다(포스터 규칙).

### 5-3. 화면 코드 크기

`Page.html`은 지금 35KB다. 소개 화면(구간 10개 + 상태 표)은 약 10~14KB로 추정한다. Apps Script HTML 파일 크기 제한에는 걸리지 않는다(추정).

### 5-4. 링크

- **[신청하기]**: 모집 주소로 간다(같은 웹 앱, `target=_top`). 외부 신청 주소는 새 창이다.
- **[지도 보기]·`links`**: 새 창(`target=_blank`, `rel=noopener noreferrer`)이다.
- **[캘린더에 추가]**: `.ics`를 내려받게 한다.
  - 웹 앱판은 화면 JS로 data URL을 만든다. 구글 iframe 안 다운로드가 휴대폰에서 되는지는 미확인이다(B-12). 안 되면 '구글 캘린더에 추가' 링크(`calendar.google.com/calendar/render?action=TEMPLATE…`)로 대신한다.
  - HTML 판은 같은 폴더의 `event.ics`로 건다.
  - `.ics`에는 장소와 주소, 문의처와 이 페이지 주소를 넣어 캘린더에서 다시 찾아올 수 있게 한다. 행사마다 다른 UID를 쓴다.

### 5-5. 로컬 미리보기가 실제 화면과 같아야 하는 이유

5단계 모집 [미리보기]는 React로 휴대폰 모양만 흉내 낸다(`frontend/src/pages/stage5/RecruitPage.tsx:621-641`). 소개 페이지는 사람이 보고 [공개]를 판단하는 화면이라, 실제 `Page.html`로 그린다(5-1 표). 다만 구글 띠·iframe 감쌈과 웹 앱이 실시간으로 읽는 모집 상태는 재현하지 않는다. 미리보기 위에 "실제 웹 앱 화면 위쪽에는 구글 안내 띠가 붙습니다. 모집 상태는 지금 앱이 아는 값으로 그렸습니다"를 적는다.

---

## 6. 웹 앱판

### 6-1. 바꿀 것 (`Code.gs`·`Page.html` 판 올림 + 로컬 계약)

| 곳 | 지금 | 바꿈 |
|---|---|---|
| 주소 종류 `ACCESS` | `a·s·k·v` (`Code.gs:36`) | `i: 'info'`를 더한다 |
| 페이지 종류 검사 | config·close는 `TAB[kind]`가 있어야 받는다(`Code.gs:642`·`:742-743`·`:803`) | info는 응답이 없어 시트 탭이 없다. `TAB`에 넣지 않고 `PAGE_KINDS = apply·sign·survey·info`를 따로 둔다. config·close의 kind 검사를 그것으로 바꾼다. export·purge_rids는 info를 bad_request로 거절한다 |
| 저장 모양 | `ev:<e>`(사실·pages), `q:<e>:<종류>`(문항) | info는 `ev:<e>.pages.info = {status, tokens:{i:{h,prev}}, visible_until, purge_by, test_checked_at}`에 둔다. 행사명·일시·문의처는 기존 `ev.facts`에 둔다(안내만 화면용). 화면 내용은 `i1:<e>`(첫 화면·정보·알림·찾아오는 길·모집 연결)와 `i2:<e>`(소개글·일정·발표)로 나눈다. 각 8,500바이트 이하(`Code.gs:42`, `attendee/config.py:25`) |
| 설정 올리기 `op=config` | `ev`·`q`를 쓴다 | `page='info'` 분기를 더한다. `questions` 대신 `i1`·`i2`를 받아 각각 크기 검사 후 쓴다 |
| 토큰 회전 `op=rotate` | `ev.pages[ACCESS[a]]` | `ACCESS`에 `i`만 더하면 그대로 동작한다 |
| 접근 판정 | `access_`: purge_by → draft → closed → 창(`Code.gs:221-232`) | info는 6-2 규칙으로 따로 판정한다 |
| 판 | `SCRIPT_VERSION=1`, `PAGE_VERSION=2` (`gas/__init__.py:32-35`) | `SCRIPT_VERSION=2`, `PAGE_VERSION=3` |
| 로컬 계약 `contracts.py` | `PageKind`(:1695), `AccessKind`(:1696), `ATTENDEE_PAGE_KIND`(:1699), `ACCESS_PARAM`(:1701), `ATTENDEE_PAGE_INPUTS`(:2019) | `PageKind`·`AccessKind`에 `"info"`를 더한다. 사전에는 `ACCESS_PARAM["info"]="i"`, `ATTENDEE_PAGE_KIND["event_page"]="info"`, `ATTENDEE_PAGE_INPUTS["event_page"]=EventPageInputs`를 더한다. `changes/pages.py:22` `PAGE_MODULES`는 여기서 따라온다 |
| 로컬 `MODULE_ACCESS` | recruit_page·esign·survey (`attendee/tokens.py:41-45`) | `"event_page": ("info",)` |
| 로컬 설정 짓기 | `build_page_config`(`attendee/config.py:193`)는 `ev`·`q` 크기를 잰다 | info 분기를 더한다. body에 `i1`·`i2`를 담고 `ev`·`i1`·`i2` 크기를 잰다. 명단은 여전히 읽지 않는다 |
| 응답 경로 | 응답 수·가져오기·`validate_export`가 PageKind를 받는다(`attendee/pages.py:331-359`, `attendee/validate.py:214·266`) | `event_page`는 응답이 없으므로 이 경로에서 건너뛴다 |
| 묶음 상수 | `ATTENDEE_PAGE_MODULES`(`modules/registry.py:531`), 프런트 `api.ts` 같은 이름 | 둘 다 `event_page`를 더한다 |

- **판 올림 비용**: 이미 배포한 사용자는 모두 '배포 관리 → 편집 → 새 버전'을 한 번 해야 한다. 그 전까지는 판 확인(`attendee/webapp.py:315-318`) 때문에 **모든** 페이지 올리기가 409로 막힌다. 5단계가 아직 미리 써 보기 단계라 지금 올리는 것이 가장 싸다(E9).
- **한 번에 넣기**: 판 올림 한 번에 강조색 변경(5-2)과 모집 상태 함수 빼기(6-5)도 같이 넣는다. 두 번 재배포하지 않게 하려는 것이다.
- **기간 값은 로컬에**: 기간에 관한 숫자(30일·60일)는 모두 로컬이 계산해 싣고, 웹 앱에는 상수로 두지 않는다(6-3). 그래야 기간을 바꿔도 판 올림이 필요 없다.

### 6-2. 접근 판정 (info 전용)

판정 순서는 위에서 아래다.

| 순서 | 조건 | 보이는 것 |
|---|---|---|
| 1 | 토큰 틀림 | 5단계와 같은 단일 오류 화면. 행사명을 보이지 않는다(R1·R4, `stage5-design.md:466-469`) |
| 2 | `purge_by` 지남, 또는 `i1` 없음 | 단일 오류 화면(지워진 뒤와 같음) |
| 3 | `closed`([닫기]) 또는 `visible_until` 지남 | 안내만 화면 |
| 4 | `test` | 전체 화면 + 맨 위 '시험 중 — 아직 공개 전입니다' 띠 |
| 5 | `open` | 전체 화면(배지·띠는 2-2) |
| — | `draft` | 올리기 전이라 주소가 없다 |

- **안내만 화면**: 행사명 · "이 행사 안내는 종료되었습니다"(취소 행사는 "이 행사는 취소되었습니다") · 문의처. 일시는 넣지 않는다(E3). 5단계 오류 화면(`errorPage_`, `Code.gs:1133-1146`)이 행사명·문의처를 보이는 방식을 따른다.
- **[공개] 관문**: 5단계는 시험 제출을 가져와 확인해야 `open`이 된다(`attendee/config.py:143`). 소개는 제출이 없으므로 **[휴대폰으로 열어 봤습니다]** 로 대신한다.
  - 이 단추는 `POST …/event_page/test-checked`를 부른다. 서버가 `test_checked_at=now`를 적는다.
  - `/open`은 기존 검사를 그대로 써서, 이 값이 없으면 막는다.
  - 실제로 열어 봤는지 강제할 방법은 없다. 사람의 확인이다.
- **닫은 페이지 다시 열기**(사용자 검토 반영): `closed`에서 status 없는 `/publish`([다시 올리기(시험)])는 막지 않고 `test`로 다시 올린다. 이때 `test_checked_at`을 비워 휴대폰 확인을 다시 받는다. 화면 안내는 "다시 열려면 [다시 올리기(시험)] → 휴대폰으로 확인 → [공개]"다.

### 6-3. 지우는 때와 저장 공간

- **삭제 기한은 로컬이 계산한다**: `purge_by = visible_until + 60일`이다(visible_until이 None이면 종료 + 30일 + 60일). 이 값을 `ev.pages.info.purge_by`에 싣는다. 웹 앱은 그 값만 본다(모집 `purge_by`와 같은 방식, `Code.gs:655`·`:1021`).
- **정리 작업**: 매일 도는 `purgeExpired`와 화면을 열 때 도는 `expireOne_`(`Code.gs:172-178`, `:1015-1060`)에 info 판정을 더한다. info의 `purge_by`가 지난 행사는 `i1`·`i2`와 `pages.info`를 지운다.
- **안내만이 되면 `i2`를 지운다**: [닫기]를 눌렀을 때와 `visible_until`이 지났을 때 모두다. 안내만 화면은 `ev.facts`만 쓰므로 `i2`(소개글·일정·발표, 가장 큰 몫)가 필요 없다. 그래서 저장 공간을 오래 차지하는 것은 작은 `i1`뿐이다.
- **60일**은 안내만 화면을 두는 기간이다. 포스터가 행사 뒤에도 붙어 있을 수 있어서 둔다(12장 질문 4).
- **올리기 전 공간 검사**: 기존 `ping`이 돌려주는 `prop_bytes`·`prop_quota`·`prop_full`(`Code.gs:631`, `attendee/webapp.py:116-118`)을 쓴다. `ping`은 고치지 않는다.
  - 늘어날 바이트는 (새 `i1`+`i2` − 같은 행사의 기존 `i1`+`i2`)다. 이 값이 남은 공간(`prop_quota − prop_bytes`)보다 크거나, `prop_full`이 참이면 막는다.
  - 첫 올리기는 남은 공간이 15KB 미만일 때도 막는다.
  - 막을 때는 "끝난 행사의 소개 페이지를 닫아 주세요(닫으면 큰 몫이 지워집니다)"를 안내한다.
  - 기존 80% 주의(`stage5-design.md:458`)를 올릴 때도 띄운다. 문구는 "이 페이지를 올리면 다른 행사의 신청 접수 여유가 줄어듭니다"다.
- **예산**: 살아 있는 행사 하나가 최대 약 17KB, 안내만이 된 행사는 약 1~3KB다(추정). 웹 앱 전체 500KB(`Code.gs:43`) 중 신청·서명 응답 몫을 빼면, 동시에 열린 소개 페이지는 약 10개까지로 본다(추정).

### 6-4. QR과 포스터 (E2)

- **소개 페이지 주소**: `{webapp_url}?e=<page_id>&p=i&t=<공개 토큰>`. 조립은 `attendee/tokens.py:107-120` 그대로다. `page_id`는 소개 페이지 몫으로 따로 만든다.
- **홍보물 QR 판정**(R12)
  - `promo/qr.py`는 허용 목록이 아니라 금지 목록 `TOKEN_ACCESS`(s·k, `:30`)다. `p=i`는 지금도 막히지 않는다.
  - 고칠 곳은 두 군데다. `app_webapp_access`가 `'i'`를 따로 돌려주게 한다(판별 튜플 `qr.py:62`). `url_findings`의 안내 문구(`qr.py:183`)는 '이 앱 모집 페이지 주소'와 '이 앱 소개 페이지 주소'로 나눈다.
  - `stage5-design.md:478` R12 문구의 '신청·만족도 주소만'에 '소개(`p=i`)'를 더한다.
- **포스터 QR 기본값 흐름**(`attendee/recruit.py:523` `fill_poster_qr`)
  - **소개 페이지를 처음 올릴 때**, 포스터 `qr_url`이 비었거나 **이 행사의 모집 주소**이면 소개 주소로 바꾼다.
  - **외부 주소가 있으면**(`app_webapp_access`가 None, 예: 구글폼) 덮지 않는다. 대신 "이 주소를 소개 페이지 [신청하기]로 옮기고 QR을 소개 주소로 바꿀까요?"를 제안한다. 사람이 고르면 `apply_url`에 그 주소를 적고 `fill_poster_qr(replace=True)`를 부른다.
  - **모집 페이지를 올릴 때** `qr_url`이 이 행사의 소개 주소(웹 앱판 `p=i` 또는 `export_base_url`)이면 `fill_poster_qr`가 `'event_page'`를 돌려준다. `recruit.publish`는 그때 '포스터 QR은 행사 소개 페이지를 가리킵니다'만 알리고 [모집 페이지 주소로 바꾸기]는 띄우지 않는다.
  - **이미 인쇄·발주했으면 자동으로 바꾸지 않는다.** 판정은 둘 중 하나다.
    - 포스터 meta의 `promo_exports`(`contracts.py:1525`)가 비어 있지 않다.
    - 현수막 품목 중 `show_qr`인 것의 `BannerStatus`(`contracts.py:1544`)가 '의뢰' 이후다.
    - 이때는 "이미 인쇄·발주한 포스터·현수막의 QR은 모집 페이지를 가리킵니다"를 띄운다. 인쇄물은 되돌릴 수 없기 때문이다.
  - **슬라이드**: 장 목록을 저장하기 전에만 포스터 `qr_url`을 따라온다(`SlideSpec.qr_url`이 저장 때 굳음). 저장한 덱에 QR 장이 있고 그 주소가 모집 주소이면 [소개 주소로 바꾸기]를 제안한다.
- **공개 전 인쇄 경고**: 포스터·현수막을 출력하거나 지시서를 내보낼 때, QR이 소개 주소인데 소개 페이지가 `open`이 아니면 경고한다. 문구는 "아직 공개 전 — QR로 들어오면 '시험 중' 띠가 보입니다"다.
- **HTML 판을 가리키게 하기**: `qr_target="export"`이고 `export_base_url`을 확인했으면(7-2) QR은 HTML 판 주소를 가리킨다.
- **포스터 QR 상태**(`EventPageView.poster_qr_state`, 사용자 검토 반영): `event_page`·`stale`·`recruit`·`external`·`empty`·`other`.
  - `event_page`는 포스터 QR이 지금 가리켜야 할 주소(`qr_link`: 지금 토큰, 지금 `qr_target` 판)와 **정확히 같을 때만**이다.
  - `stale`은 이 행사의 소개 주소이긴 하지만 그 주소와 다를 때다(옛 토큰, 다른 판). 화면은 "포스터 QR이 옛 소개 주소(또는 다른 판)를 가리킵니다" 경고와 [포스터 QR을 소개 주소로] 단추를 보인다.
  - 입력 저장으로 `qr_target`이 바뀌면, 인쇄 기록이 없을 때 포스터 QR도 새 판 주소로 바꾼다. 인쇄 기록이 있으면 경고만 한다.
  - 모집 페이지가 연결된 행사에서는 [신청하기]가 모집 페이지로 간다. 그래서 외부 주소를 `apply_url`로 옮기지 않는다. 확인 창도 외부 주소가 남지 않는다고 말한다.
- **일정표**: `recruit_page_setup`(D-26, `modules/registry.py:383`) 옆에 `event_page_setup`('행사 소개 페이지 만들기', D-26)을 둔다. 포스터 시안 확정(`key="promo"`, D-25, `registry.py:324-325`)의 `depends_on`에 더한다.
- **QR 밀도**: 주소 길이는 모집 주소와 같다(약 150~161자, QR 버전 8~9, `stage5-design.md:139-146`). 기존 크기 하한을 그대로 쓴다.

### 6-5. 모집 상태를 소개 페이지가 아는 법

- **웹 앱판은 실시간으로 읽는다**: 같은 웹 앱 안에서 모집 페이지 `ev:<모집 page_id>`를 읽는다.
  - **읽는 값**: 상태·창·`purge_by`·`under14`, 그리고 정원(`capacity`·`on_full`·`valid:<모집 e>:apply` 수).
  - **판정 함수 하나**: `access_`의 판정(`Code.gs:221-232`)과 `publicCtx_`의 정원 마감 계산(`Code.gs:1101`)을 `applyState_(ev, page, now)` 하나로 뺀다. `access_`·`publicCtx_`·소개 화면이 함께 쓴다. 이 함수는 `none | before | open | waitlist | full | closed`를 돌려준다.
  - **다시 올릴 필요 없음**: 사람이 모집을 닫거나 정원이 차도 소개를 다시 올리지 않아도 버튼이 바뀐다.
- **`i1`에 적는 것**: 모집 `page_id`, 모집 공개 주소 원문, 모집 창(from·to) 사본.
  - 주소 원문을 두는 이유: 웹 앱은 해시만으로 주소를 만들 수 없다. 이것은 `stage5-design.md` 2-3 '웹 앱에는 해시만'과 2-11 '나가는 값'에 대한 **예외**다. 모집 공개 토큰은 비밀이 아니고, 어차피 포스터에 인쇄되는 값이다.
  - 모집 토큰 해시는 소개 화면에서 다시 검사하지 않는다.
- **모집 설정이 지워진 뒤**: 모집은 마감 + 7일(`purge_by`)에 웹 앱이 `pages.apply`나 `ev:`를 지운다(`stage5-design.md:234`, `Code.gs:1031-1046`). 소개는 그 뒤에도 살아 있다. `i1`에 모집 page_id가 있는데 모집 설정을 읽지 못하면 `i1`의 창 사본으로 판정한다. 창이 지났거나 사본이 없으면 '접수 마감'으로 고정한다. 신청 방법 줄(`apply_text`)로 넘어가지 않는다(2-2).
- **외부 신청 주소(`apply_url`)**: 상태를 알 수 없다. 그래서 종료 전까지 버튼을 보이고 종료 뒤 숨긴다.
- **HTML 판**: 정적이라 실시간으로 모른다(7-4).

### 6-6. 토큰 회전

- **소개 토큰을 회전할 때**: 옛 주소는 24시간만 받는다(`attendee/tokens.py:36`). 소개 QR은 포스터·현수막에 오래 붙는다. 그래서 회전 화면에 "인쇄한 포스터·현수막의 QR이 24시간 뒤 열리지 않습니다. 인쇄물을 다시 내야 합니다"를 크게 띄우고, 확인을 한 번 더 받는다.
  - 회전 뒤 인쇄 기록(6-4 판정)이 없으면 포스터 QR을 새 주소로 바꾼다. 인쇄 기록이 있으면 바꾸지 않고 경고만 한다(포스터 QR 상태는 `stale`, 6-4).
- **모집 토큰을 회전할 때**: `i1`과 HTML 판에 박힌 모집 주소가 24시간 뒤 '링크가 올바르지 않습니다'로 간다.
  - 같은 흐름에서 소개 웹 앱판을 다시 올린다(`i1`의 모집 주소 갱신). 소개가 `test`·`open`일 때다.
  - HTML 판이 있으면 "HTML 판을 24시간 안에 다시 내보내 올려야 [신청하기]가 계속 열립니다"를 띄운다.
  - 9장 바뀜 대상에도 모집 주소가 들어 있다.
  - 이 알림(소개 페이지 쪽 findings, 없으면 빈 목록)은 모집 페이지 rotate 응답에 실어 모집 화면에 보인다(사용자 검토 반영).

---

## 7. HTML 내보내기판

### 7-1. 산출물

`outputs/event_page/export/` 아래에 폴더 하나를 만들고, 같은 폴더를 zip으로도 준다.

```text
행사소개_2026-12-10/
  index.html              # 소개 화면. 외부 자원 없음
  banner-<해시8>.jpg      # 웹 배너 1200×630 (7-3). og:image 겸 첫 화면
  event.ics               # 캘린더 추가용
  README.txt              # 올리는 법, 미리보기 캐시 초기화 안내
```

- **본문은 미리 그린 글로 넣는다.** `Page.html`은 `<main id="app"></main>`을 비워 두고 모든 내용을 JS로 그린다. HTML 판은 Python이 같은 구간 순서로 **미리 그린 정적 마크업**을 넣는다(행사명·일시·장소·알림·소개·일정·발표·찾아오는 길·문의·신청 링크). JS는 상태 배지·버튼·띠 고르기(2-2)와 기간 판정(7-4)에만 쓴다. JS가 꺼져 있어도 내용과 신청 링크가 보인다.
- **넣지 않는 것**: 소개 페이지의 page_id·공개 토큰, 관리 열쇠, `Code.gs` 서버 코드.
  - 예외는 둘뿐이다. 하나는 신청 버튼의 모집 공개 주소(`e=모집 page_id`·`t=모집 공개 토큰` 포함, 비밀 아님)다. 다른 하나는 행사 표식 `export_marker`다.
- **`<head>`에 넣는 것**
  - `og:title`(행사명), `og:description`(한 줄 요약 + 일시·장소), `og:type=website`
  - `<meta name="description">`, `<meta name="robots" content="noindex">`(기본, `noindex`)
  - `<meta name="ueh-event" content="<export_marker>">`
- **`og:image`**: 절대 주소여야 한다. `export_base_url`이 있으면 `{base}/banner-<해시8>.jpg`로 넣는다. 없으면 빼고 "올린 주소를 넣으면 카톡 미리보기에 배너가 뜹니다"를 안내한다.
- **배너 파일 이름**: 내용 해시를 붙인다. 다시 내보낼 때 이미지 캐시가 풀리게 하려는 것이다.

### 7-2. 올릴 곳

앱은 올리지 않는다. 사람이 **`index.html`을 파일 그대로 올려 그 주소로 열리는 곳**에 올린다. 예: 부서 서버, 정적 호스팅. 확인한 곳은 아직 없다(B-14).

- **게시판 웹 게시는 대상이 아니다.** 게시판 글은 CMS 본문 속 조각이라 `<head>`(og·robots·표식)와 `<script>`를 넣을 수 없다. 꼭 게시판에 올려야 하면 본문만 붙는다. 그러면 og 미리보기·주소 확인·상태 배지가 안 된다고 화면에 적는다. 미리 그린 본문과 신청 링크는 보인다.
- **올린 주소 등록**: 올린 뒤 그 주소를 `export_base_url`에 넣으면 앱이 다시 내보내 `og:image`를 완성한다.
- **주소 확인**: [확인]을 누르면 앱이 그 주소를 한 번 열어 `ueh-event` 표식이 `export_marker`와 같은지 본다. 이 확인만 바깥 접속이고, 사람이 누를 때만 한다. 확인이 끝나야 `qr_target="export"`로 바꿀 수 있다.

### 7-3. 웹 배너 판형 (E7)

- **판형**: `og1200`('웹 배너', 1200×630px, safe 48, min_pt 24, `qr_min` 0 — QR을 넣지 않으므로 QR 검사 대상 아님). 틀은 가로 r≈1.9라 `landscape`다(`contracts.py:1380-1391`).
  - 홍보물 판형 사전(`contracts.py:1426-1433`)에 넣지 않고 웹 배너 전용 상수로 따로 둔다. 포스터·표시판 판형 선택지(`frontend/src/api.ts` `PROMO_FORMAT_IDS`·`SIGN_FORMAT_IDS`)에 나타나지 않게 하려는 것이다.
- **내용**: 행사명, 일시(한 줄), 학교 시그니처 로고만 넣는다. QR·식순·문의처·작은 글자는 넣지 않는다. 카톡 미리보기는 가운데가 잘려 보일 수 있으므로 중요한 글자를 가운데 1:1 안쪽에 둔다(추정, B-14).
- **만드는 법**: 포스터 대표 시안이 있으면 그 테마 변수(`--t-*`)를 이어받아 AI 없이 코드 틀로 만든다(안내 표시판과 같은 방식, `promo/signage.py:1-27`). 대표 시안이 없으면 학교 기본 테마(초록 바탕)로 만든다.
- **출력**: PNG(확인용)와 JPEG(배포용, 품질 85, 300KB 이하 목표).
- **기존 결정과의 관계**: 홈페이지 배너가 4단계 범위 밖이라는 결정(`stage4-design.md:360`)은 학교 홈페이지 메인 배너(정보화개발팀 요청 업무)를 말한다. 이 판형은 소개 페이지 전용이라 그 결정과 부딪치지 않는다고 본다.

### 7-4. HTML 판의 한계

- **모집 상태**
  - 내보낼 때의 모집 창·상태와 행사 일시를 박아 둔다. 화면 JS가 방문자 기기 시각으로 배지·버튼을 고른다(2-2).
  - 사람이 모집을 일찍 닫으면 HTML 판은 '모집 중'으로 보일 수 있다. 그래도 버튼을 누르면 모집 페이지가 '접수가 마감되었습니다'를 보여 준다. 일찍 닫을 때 앱이 "HTML 판을 다시 내보내 올려 주세요"를 띄운다.
  - 정원이 있는 행사는 정원 도달을 알 수 없다. 그래서 정원 줄 옆에 '정원이 차면 일찍 마감될 수 있습니다'를 고정 문구로 넣는다.
- **열림 기간·닫기**
  - 내보낼 때 `visible_until`을 박아 둔다. 화면 JS가 그 시각이 지났으면 안내만 화면을 보인다(미리 그린 본문은 숨김).
  - HTML 판은 앱이 닫거나 지울 수 없다. [닫기]나 `visible_until` 변경 때 HTML 판 기록이 있으면, 앱이 "올린 곳에서 HTML 판을 직접 내리거나 다시 내보내 올려 주세요"를 띄운다.
- **내용 바뀜**: 다시 내보내 다시 올려야 한다. 바뀜 띠(9장)가 HTML 판 몫을 따로 표시한다.
- **미리보기 캐시**: 카카오톡 등은 미리보기를 페이지 주소 기준으로 오래 캐시한다. 일시·장소가 바뀌어 다시 내보낼 때 앱 화면과 README에 두 가지를 적는다.
  - "다시 올린 뒤 카카오 공유 디버거(developers.kakao.com 도구 > 공유 디버거)에 주소를 넣고 [캐시 초기화]를 누르세요."
  - "이미 대화방에 공유된 미리보기는 바뀌지 않을 수 있으니 알림으로 다시 알리세요."
- **사칭**: 파일을 누구나 복제할 수 있다. 확인 띠(2-1 순서 0)와 '부서 공지·공문으로 주소 확인' 원칙을 똑같이 둔다.

---

## 8. 개인정보와 공개 범위

| 값 | 웹 앱판 | HTML 판 | 근거 |
|---|---|---|---|
| 명단(참석자·연락처·차량번호) | 0건 | 0건 | `build_page_config`는 명단을 읽지 않는다(`attendee/config.py:193`). 소개 설정도 같은 원칙 |
| 발표자 이름(`program.owner`) | 이름 공개를 켜고 동의를 확인한 경우만 | 같음 | E5 |
| 내빈·사회자 | 쓰지 않음 | 쓰지 않음 | 내빈 이름은 `private/names.json`에만 있다 |
| 담당자 실명·휴대전화 | 쓰지 않음 | 쓰지 않음 | 문의는 부서 대표 전화(3장) |
| 예산·재원·`notes`·`program.note` | 쓰지 않음 | 쓰지 않음 | 내부용(`events/schema.py:45,100`) |

- **이름 공개를 켜면** 발표 행(talk_rows 판정)의 `program.owner`를 사람이 입력한 그대로 쓴다.
  - 공개 책임은 켤 때 받는 동의 확인(`speaker_consent_at`)이 진다.
  - `private/names.json`은 읽지 않으므로 개인정보 삭제 뒤에도 결과가 같다.
  - 7단계 진행표 규칙(`report/facts.py:276` `owner_split`)은 실명을 '담당'으로 바꾸는 규칙이라 여기에는 쓰지 않는다.
- **이름 공개를 끄면** 일정·발표 카드에 담당 칸을 아예 내보내지 않는다(E5 '소속·주제만').
- **켤 때 확인 창 문구**: "발표자 이름이 누구나 볼 수 있는 웹(구글 서버 포함)에 올라갑니다. 행사 뒤 개인정보 삭제로도 앱이 지울 수 없습니다. 발표자에게 공개 동의를 받았습니까?" → [받았습니다].
  - 행사 뒤 삭제(결정 37, `stage3-design.md:228`)는 로컬 행사 폴더 범위다. 공개 웹 사본을 되돌리지 못한다는 것은 이 문서의 판단이다.
- **국외 보관**: 웹 앱판 설정은 구글 서버에 있다. 이름 공개를 켜지 않으면 개인정보가 없으므로 따로 동의를 받지 않는다.

---

## 9. 바뀜과 다시 올리기 (E8)

5단계 '올린 페이지' 바뀜 판정(`changes/pages.py:5`, 처방 `republish`)에 `event_page`를 더한다. 판별로 대상을 나눈다.

| 대상 | 웹 앱판 | HTML 판 |
|---|---|---|
| 행사명·일시·장소·대상·정원·주관 | ✓ | ✓ |
| 한 줄 요약·소개글·알림·찾아오는 길·문의처·비용·행사 상태 | ✓ | ✓ |
| 식순(시각·순서명·소속·주제, 이름 공개 시 이름), 이름 공개 여부 | ✓ | ✓ |
| 연결된 모집 page_id·모집 주소(공개 토큰), 외부 신청 주소 | ✓ | ✓ |
| 모집 창·상태 | — (실시간으로 읽음, 6-5) | ✓ |
| `visible_until` | ✓ | ✓ |

- **HTML 판**은 마지막 내보내기 해시와 비교한다.
- **알림 초안**: 바뀐 항목이 일시·장소이면 알림 초안을 제안한다. 사람이 [넣기]를 눌러야 들어간다.
  - 장소: "장소가 {옛 장소}에서 {새 장소}로 바뀌었습니다."
  - 일시: "일시가 {옛 일시}에서 {새 일시}로 바뀌었습니다."
  - 옛 값은 올릴 때·내보낼 때 meta에 적어 둔 화면 문자열 사본(`published_when`·`published_where`)에서 온다. 지금 올린 페이지 meta는 해시만 적는다(`attendee/recruit.py:126` '값 없음' 원칙). 이 사본은 이미 공개된 문자열이라 개인정보가 아니지만, 그 원칙의 예외라고 meta 설명에 적는다. 사본이 없는 옛 meta이면 "일시가 {새 일시}로 바뀌었습니다"처럼 옛 값 없이 낸다.
- **소개글 다시 보기**: 소개글의 바탕 사실(`intro_source_hash`)이 바뀌면 이 표시를 띄운다. 자동으로 다시 쓰지 않는다.

---

## 10. 모듈 선언

```text
ModuleManifest(
  id="event_page", name="행사 소개 페이지", stage=5, screen="attendee",
  requires=["title", "starts_at", "venue.name"],              # event 필드 경로
  uses=["ends_at", "kind", "purpose", "summary", "venue", "audience", "program", "organizer"],
  reads_artifacts=["recruit_page", "poster", "notice", "plan"],
  handles_personal_data=False, uses_llm=True,                 # 소개글 초안만
  schedule=[_T(key="event_page_setup", title="행사 소개 페이지 만들기", offset_days=-26,
               module="event_page", related_modules=["recruit_page", "poster"])],
)
```

- `requires`·`uses`는 event 필드 경로이고, 다른 모듈 id는 `reads_artifacts`에 둔다(`modules/manifest.py:46-48`, recruit_page 예 `registry.py:377-378`).
- **공개 방식**: 5단계 공개 방식(`stage5-design.md:1029`)을 따른다. 플래그로 하나씩 열고 `IMPLEMENTED_STAGE`는 올리지 않는다. 지금은 `UOU_EVENT_HELPER_MODULES` 또는 설정의 '미리 써 보기'로만 열린다(E9).
- **일정 연결**: 포스터 시안 확정(`key="promo"`)의 `depends_on`에 `event_page_setup`을 더한다(6-4).

### 10-1. API (모두 로컬 앱, 시작 토큰 필요)

| 경로 | 하는 일 |
|---|---|
| `GET/PUT /api/events/{id}/pages/event_page/inputs` | 입력 읽기·저장(낙관적 잠금) |
| `POST …/event_page/intro/draft` | 소개글 AI 초안(작업 job, 202) |
| `POST …/event_page/intro/check` | 소개글·한 줄 요약 검사(저장 없음) |
| `POST …/event_page/intro/confirm` | 검사 통과한 `intro` 확정 |
| `POST …/event_page/directions/import` | 안내 문안에서 가져오기 |
| `GET …/event_page/preview?view=mobile\|desktop` | 실제 틀로 그린 미리보기 HTML |
| `POST …/event_page/publish` · `/test-checked` · `/open` · `/close` | 올리기(test) · 휴대폰 확인 · 공개 · 닫기. 기존 `attendee-pages` 흐름 재사용 |
| `GET …/event_page/qr/info.svg\|png` | QR |
| `POST …/event_page/export` | HTML 판 폴더·zip 만들기 |
| `POST …/event_page/export/verify` | 올린 주소의 행사 표식 확인(7-2, 바깥 접속 1회) |

---

## 11. 시험

- **pytest**
  - 입력 모델 상한·https 검사, 3장 원천 표대로 ctx가 만들어지는지
  - Python ctx와 `publicCtx_` `p=i` ctx의 키 집합이 같은지
  - 이름 공개 꺼짐이면 `owner` 0건·담당 칸 없음, 켜짐인데 동의 없으면 422
  - 이름 공개 꺼짐인데 식순 `title`에 사전 이름이 있으면 올리기 거부, `headline`에 날짜 원문이 있으면 거부
  - 명단·이름 사전 파일을 지워도 설정·내보내기 결과가 같은지
  - 소개글 검사: 행사명은 통과, 날짜·장소·금액·인원·이름·문의처는 막힘
  - `p=i` 주소가 홍보물 QR 검사를 통과하고 '소개 페이지 주소' 안내가 나오는지
  - `fill_poster_qr` 새 흐름: 빈 값, 모집 주소, 외부 주소, 소개 주소가 있을 때 모집 올리기, 포스터 출력 뒤, 현수막 발주 뒤, 저장된 슬라이드 QR
  - 공간 검사(늘어날 바이트, 다시 올리기는 덮어쓰기분만 계산)
  - 바뀜 판정 판별 대상(모집 상태는 HTML 판만), 알림 초안(사본 있음·없음)
  - 모집 토큰 회전 시 소개 웹 앱판 다시 올리기
  - 내보내기 폴더에 관리 열쇠·소개 page_id·소개 토큰이 없고, 모집 주소는 `public_link` 결과와 같은 값 하나만 있는지. `og:image` 유무, 표식 일치
- **node 하네스**(`tests/gas/run.js`)
  - `p=i` 판정 순서(토큰 틀림, purge_by 지남, closed, visible_until 지남, test 띠, open)
  - 고정 ctx(`now` 지정)로 2-2 표의 각 줄이 기대한 배지·버튼·띠를 내는지
  - `applyState_`가 모집 `access_`·`publicCtx_`와 같은 결과를 내는지(정원·대기·under14·purge_by·지워진 모집)
  - `i1`/`i2` 크기 상한, 안내만이 될 때 `i2` 삭제, 정리 작업의 info 삭제
  - 강조색 변경 뒤 신청·서명·만족도 화면 대비
- **화면**: 미리보기가 같은 함수로 그려지는지, 휴대폰 폭 360px에서 가로 넘침이 없는지, JS를 끈 HTML 판에서 본문과 신청 링크가 보이는지

### 11-1. 실기기 확인 추가 (`stage5-user-checks.md`에 더함)

5단계 B-3은 서명 페이지만 휴대폰으로 연다(`stage5-user-checks.md:128-132`). 소개 화면은 따로 확인한다.

| # | 확인 | 방법 |
|---|---|---|
| B-12 | 로그아웃한 휴대폰에서 소개 화면이 열리는지, [신청하기]로 모집 페이지까지 가는지, `.ics` 내려받기가 되는지, 화면이 축소되지 않는지 | 포스터 시안 QR을 휴대폰 카메라로 찍기 |
| B-13 | 모집을 닫은 뒤 같은 주소에서 버튼만 '접수 마감'인지, 정원이 차면 '정원 마감'인지, `visible_until`을 과거로 바꾸면 안내만 화면인지(확인 뒤 [기본값으로]로 되돌림), [닫기] 뒤 [다시 올리기(시험)] → [공개]로 다시 열리는지 | 시험 행사 |
| B-14 | HTML 판을 실제로 한 곳에 올리고, 올린 주소를 넣어 다시 내보내 덮어 올린 뒤 카톡·문자에 붙였을 때 배너·제목이 뜨는지, 웹 앱판 주소를 붙이면 무엇이 뜨는지, 일시를 바꿔 다시 올리고 캐시를 초기화한 뒤 새 일시가 뜨는지 | 카톡 나에게 보내기, 카카오 공유 디버거 |

---

## 12. 열린 질문 (문서에서 정한 기본값, 대표 확인 전)

검토 중에 결정 E1~E9를 구현하려고 더한 기본값이다. 바꾸려면 말씀만 하시면 된다.

1. **행사 취소·연기**(4-1 `event_status`): `event.json`을 바꾸지 않고 소개 페이지 몫의 상태로 둔다. 취소·연기이면 신청·캘린더를 숨기고 맨 위 띠를 띄운다.
2. **외부 신청 주소**(`apply_url`): 이 앱 모집 페이지 없이 구글폼 등으로 신청을 받는 행사도 소개 페이지를 쓸 수 있게 했다. 포스터에 외부 주소가 있으면 옮길지 묻는다.
3. **이름 공개를 켜면 입력 그대로**: 켜면 `program.owner`를 그대로 내보낸다. 행 단위로 가리기가 필요하면 `hidden_owner_rows`(가릴 식순 행)를 더한다. 동의는 행사 단위 확인 한 번이다. 발표자별 동의가 필요하면 명단 `consent`에 '공개' 목적을 더해야 한다(`contracts.py:855-896`).
4. **안내만 화면 60일**(6-3): 포스터가 오래 붙는 행사에는 짧을 수 있다. 로컬 상수라 나중에 바꾸기 쉽다.
5. **안내만 화면에 일시를 넣을지**: E3대로 행사명·문의처만 둔다. 일시를 넣고 싶으면 한 줄만 바꾸면 된다.
6. **검색엔진 노출**: 기본 `noindex`다. 홍보가 목적이면 켜도 되지만, 행사가 끝난 뒤에도 검색에 남는다. 웹 앱판은 구글이 태그를 막아 정할 수 없다(`stage5-design.md:425`).
7. **HTML 판 글꼴**: 시스템 글꼴로 둔다. 동봉 Pretendard(OFL)를 넣으면 파일이 약 1MB 커진다. 윤고딕은 웹 배포 사용권 미확인이라 쓰지 않는다.
8. **영문판·방문 수·온라인 행사 전용 처리**: 범위 밖(1-2).

---

## 13. 구현 순서

1. 로컬 계약(`contracts.py` 종류·사전, `MODULE_ACCESS`, 입력 모델)·사실 원천(ctx 만들기)·검사 + pytest
2. `Code.gs`: `ACCESS`·`PAGE_KINDS`, `op=config` info 분기, 접근 판정, `applyState_` 빼기, 정리 작업·`i2` 삭제. `Page.html`: 소개 화면·강조색 변경·2-2 판정 함수. 판 올림 + node 하네스
3. 로컬 미리보기(실제 틀), 올리기·휴대폰 확인·공개·닫기, 공간 검사, QR, `fill_poster_qr` 새 흐름, 홍보물 QR 안내 문구, 일정표 업무
4. 소개글 AI 초안·검사·확인, 한 줄 요약 제안
5. 웹 배너 판형 `og1200`, HTML 내보내기(미리 그린 본문)·주소 확인
6. 바뀜 판정·알림 초안·모집 토큰 회전 연동
7. 화면(탭) 마무리, `stage5-user-checks.md`에 B-12~B-14 추가, `decisions.md` 결정 표와 릴리스 표 갱신, `stage5-design.md` R12 문구 갱신
8. (2차) MCP `event_page.intro` 대상 추가

---

## 부록 A. 구현 계약 (2026-11-21, 구현 시작 때 정함)

여러 갈래가 동시에 구현해도 맞물리도록 정한 모양이다. 계약 모델은 `backend/app/contracts.py`의 `EventPageInputs`·`EventPageDirections`·`EventPageLink`·`EventPageNotice`·`EventPageMeta`·`EventPageView`·`ApplyState`가 원천이다. `PageKind`·`AccessKind`에 `info`, `ACCESS_PARAM["info"]="i"`, `ATTENDEE_PAGE_KIND["event_page"]="info"`, `ATTENDEE_PAGE_INPUTS["event_page"]`, 응답 있는 종류 `RESPONSE_PAGE_KINDS`를 더했다.

### A-1. 웹 앱 `op=config` (page='info')

```text
{ e, page: "info", status: "draft"|"test"|"open"|"closed",
  settings: { fmt: 1, kind: "info",
              facts: { title, when, venue, dept, contact },          # 기존 facts와 같은 칸·같은 상한
              purge_by, visible_until,                               # ISO. 로컬이 계산(6-3)
              tokens: { i: <sha256 hex> }, prev: [{p:"i", h, until}],
              rate },
  info: { i1: <I1>, i2: <I2> } }
```

- 웹 앱은 `ev:<e>.pages.info = {status, purge_by, visible_until, tokens:{i:{h,prev}}, texts:{window:""}}`, `ev:<e>.facts`, `i1:<e>`, `i2:<e>`에 나눠 쓴다. 각 속성 8,500바이트 이하.
- `op=close {e, kind:"info"}`는 status만 closed로 바꾸고 `i2:<e>`를 지운다. `op=rotate {access:"i"}`는 기존 흐름 그대로다.
- `op=export`·`op=purge`(rids)는 info를 bad_request로 거절한다. `op=count`는 info에 counts 0을 돌려준다.

**I1** (첫 화면·정보·알림·찾아오는 길·신청 연결)

```text
{ v: 1, kind_label, starts_at, ends_at,          # ends_at = 종료 시각(없으면 starts_at), 둘 다 ISO
  co_hosts: [str ≤5],
  headline, fee, audience: { text, capacity: int|null },
  notices: [{ date: "YYYY-MM-DD", text }],       # ≤5
  directions: { address, map_url, parking, transit, arrive_by, bring, links: [{name, url}], etc },
  event_status: "정상"|"취소"|"연기", status_note,
  apply: { mode: "none"|"webapp"|"external", url,  # webapp=이 앱 모집 주소(공개 토큰 포함), external=apply_url
           e,                                    # webapp일 때 모집 page_id, 아니면 ""
           window: { from, to },                 # 모집 창 사본(ISO|null)
           status,                               # 올릴 때의 모집 상태(draft|test|open|closed|"")
           capacity: int|null, on_full: "close"|"waitlist",
           text } }                              # mode=none일 때 신청 방법 한 줄(포스터 apply_text)
```

**I2** (소개·일정·발표)

```text
{ v: 1, intro: [문단 str],                       # 확인한 소개글을 빈 줄로 나눈 것
  program: [{ start, end, title, section, affiliation, topic, owner }],   # owner는 이름 공개를 켰을 때만, 아니면 ""
  talks: [{ topic, affiliation, owner }] }
```

URL 칸(`map_url`·`links[].url`·`apply.url`)은 웹 앱도 `https://`로 시작하는지 다시 본다. 아니면 bad_request다.

### A-2. 참석자 화면 맥락 (`p=i`)

`publicCtx_`가 `ctx = {kind:"info", p:"i", test, facts, label:"안내", info: I}`를 넣는다. `I`는 다음과 같다.

- 전체 화면: `I1`과 `I2`를 합친 것에 `ended:false`, `apply_state`(아래), `now`(서버 시각 ISO)를 더한다.
- 안내만 화면(closed 또는 `visible_until` 지남): `{ended:true, event_status, kind_label}`만 넣는다. 화면은 행사명·안내 문구·문의처만 그린다.

`apply_state`는 웹 앱 `applyState_(ev, page, now)`의 결과다. 값은 `none|before|open|waitlist|full|closed`이고, 모집 연결이 없으면 `null`이다.

- 판정 순서: 모집 설정 없음 → `I1.apply.window` 사본으로 판정한다(지났거나 없으면 closed). under14 → closed. purge_by 지남 → closed. draft·test → before. closed → closed. 창 전 → before. 창 뒤 → closed. 정원 참이면 on_full에 따라 waitlist 또는 full. 그 밖은 open.
- 모집 `access_`와 `publicCtx_`도 같은 함수를 쓴다.

### A-3. `Page.html` 공유 조각

HTML 판·로컬 미리보기가 웹 앱판과 같은 판정·같은 모양을 쓰도록 `Page.html` 안에 표식으로 감싼 조각을 둔다. 로컬(Python)은 이 조각을 잘라 HTML 판에 그대로 넣는다.

- `<style>` 안 `/* info-css:start */ … /* info-css:end */`: 소개 화면 CSS. 색 변수는 `:root`(이 조각 밖)의 `--acc` 등을 쓴다. HTML 판은 `:root` 줄도 함께 넣는다(조각 바로 앞 `/* root:start */ … /* root:end */`).
- `<script>` 안 `// info-js:start … // info-js:end`: 바깥 함수에 기대지 않는 순수 함수 두 개.
  - `infoState(I, nowMs)` → `{view:"full"|"ended", badge:{text,tone}|null, cta:{text, href, enabled, external}|null, banner:str|null, when_override:str|null, hide_calendar:bool, apply_line:str|null}`. 2-2 표 그대로다. `I.apply_state`가 null이면 `I.apply`(mode·window·status)와 `nowMs`로 셈한다(HTML 판).
  - `applyInfoState(doc, I, nowMs)`: 아래 id의 요소를 고친다. `info-badge`, `info-banner`, `info-when`, `info-cal`, `info-cta-hero`, `info-cta-mid`(구간째 숨김), `info-cta-bar`, `info-apply-line`, `info-full`, `info-ended`.
- 날짜·시각 글은 `Asia/Seoul` 기준이다. 웹 앱판 전체 화면은 `renderInfo()`가 같은 id·class로 DOM을 짓고 끝에 `applyInfoState(document, CTX.info, Date.parse(CTX.info.now))`를 부른다.

### A-4. 로컬 모듈 나눔

| 파일 | 맡는 일 |
|---|---|
| `attendee/event_page.py` | 입력·meta 읽기/쓰기·합치기, `build_info(event, folder, inputs, settings, *, now) -> {"facts":…, "i1":…, "i2":…}`, `build_body`, 관문 검사, publish·test_checked·open·close·rotate, 포스터 QR 연결, 알림 초안·안내 문안 어긋남, 바뀜 판정 부분, `build_view` |
| `attendee/event_page_api.py` | 라우터(10-1 표). `registry.require_enabled('event_page')` |
| `attendee/event_page_export.py` | `render_html(info_ctx, *, page_css, page_js, banner_name, base_url, marker, noindex, view) -> str`(정적 마크업 + 공유 조각), `export(event, folder, settings, *, now) -> ExportResult`, `render_preview(event, folder, settings, *, view, now) -> str`, `verify(url, marker) -> bool`, `.ics` 짓기 |
| `attendee/event_page_intro.py` | `check(event, folder, text, *, kind="intro"|"headline"|"program") -> list[Finding]`, `draft(event, folder, settings) -> str`(LLM, 작업 안에서), 한 줄 요약 제안 |
| `promo/web_banner.py` | `render(event, folder) -> (png_bytes, jpg_bytes)` 1200×630, 포스터 대표 시안 테마 또는 학교 기본 |
| `prompts/event_page/intro.md` | 소개글 지침 |
| 프런트 `pages/stage5/EventInfoPage.tsx` | 4-3 화면 |
