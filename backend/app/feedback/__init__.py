"""7단계 기능추가 요청(docs/stage7-design.md 3-3, 4장 S8~S19, 질문 33~42).

두 모듈이 이 패키지를 나눠 쓴다. 둘 다 `scope="app"`(행사에 속하지 않음)이고 데이터는 행사 폴더가 아니라 설정 폴더에 둔다.

| 모듈 | 누가 | 파일 | 데이터 |
|---|---|---|---|
| `feature_request` | 모든 사용자(동료·관리자) | `precheck.py`(보내기 전 검사)·`connect.py`(요청 받는 곳 코드)·`colleague.py`·`api.py` | 설정 폴더 `feature_requests/sent.json` |
| `feature_inbox` | 관리자(요청함 관리 열쇠 `frinbox:default` 보유) | `inbox.py`(보관함·가져오기·상태 회신·동료 코드·보관함 이전)·`analyze.py`(1건당 엄격 JSON·묶기)·`report.py`(코드가 짓는 표)·`issue.py`(이슈 초안·게이트·파일)·`admin_api.py` | 설정 폴더 `feature_inbox/` |

공용 조각은 `textcheck.py`(학번꼴·회차꼴·경칭 꼴·가림 기호 꼴·URL·원문 조각 대조)와 `paths.py`(폴더·원자 쓰기·잠금).
요청함 Apps Script 원본과 판은 `gas/`(관리자 한 사람이 배포), 웹 앱 호출은 공용 층 `app/attendee/gas_client.py`.

지키는 것(요약):
- 비밀값(제출 토큰·관리 열쇠)은 OS 보안 저장소에만(`secrets.frsubmit_key()`·`secrets.frinbox_key()`), 요청함 첫 POST 본문에만.
  응답·로그·파일·작업 기록·화면 주소에 0건(S9). 관리 열쇠·동료 코드는 만들 때 한 번만 응답에 싣는다(no-store).
- 요청 원문은 구글(국외) 시트로 가기 전에 동료 PC에서 검사한다(S8). 분석은 요청함 모듈의 공급자로(2026-11-20 D3 — 학내/학외 구분 없음), 원문은 매 호출
  새 nonce 구획 안에만(S11). AI 요약은 코드가 다시 검사한다(5-3).
- 이슈는 앱이 올리지 않는다. 초안 파일과 '고정 문자열 + 파일 경로'뿐인 gh 명령만 보인다(S12, 질문 39).
- 원문은 글자로만 다룬다. 이 패키지는 HTML을 만들지 않는다(S18 — 화면도 글자로만 그린다).
"""
