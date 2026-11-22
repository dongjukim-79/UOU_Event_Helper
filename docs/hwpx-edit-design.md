# 화면 편집기(rhwp) 설계 — 1차

결정 42(문서는 rhwp로 화면에서 바로 편집)와 결정 49(1차 구현)의 설계 문서다. 2026-11-22.

## 1. 흐름

1. AI가 초안을 MD로 쓴다(`outputs/<모듈>/document.md`). 지금까지와 같다.
2. 문서 화면을 열면 위쪽 [문서 고치기] 칸에 한글 편집기가 뜬다.
   - 편집본이 없으면 서버가 초안 MD를 kordoc으로 HWPX로 만들어 띄운다(`editor_cache/draft_<열쇠>.hwpx`, 열쇠 = 초안 해시 + 묶음·두문·글꼴·견본·사진 지문).
   - 편집본이 있으면 편집본(`edited.hwpx`)을 띄운다.
3. 사람이 편집기에서 고치고 [저장](⌘S)을 누른다.
   - 화면이 편집기에서 HWPX 바이트를 받아 `PUT …/editor/file`로 올린다.
   - 서버는 HWPX인지 확인하고 kordoc으로 MD로 다시 읽는다(`edited.md`). 검사는 이 글로 돌린다.
4. [HWPX·PDF 만들기]는 편집본이 있으면 본문 HWPX를 편집본 그대로 복사하고, PDF도 편집본으로 그린다.
   - 공문(협조 공문·장소 확보)의 전자결재 본문 평문도 편집본 글에서 만든다(초안 평문과 같은 모양으로 맞춤).
   - 협조 공문 붙임 1(별도 HWPX)은 아직 초안 MD에서 만든다.

## 2. 파일

`outputs/<모듈>/` 아래:

| 파일 | 뜻 |
|---|---|
| `document.md` | AI 초안(고급에서 MD로 고칠 수 있다) |
| `edited.hwpx` | 편집본 — 내려받기의 정본 |
| `edited.md` | 편집본을 다시 읽은 글(검사·평문용, 사람이 고치지 않음) |
| `edited.json` | 해시·편집을 시작한 초안 해시(`from_md_sha256`)·저장 시각 |
| `edited_old/` | [새 초안으로 다시 시작]으로 치운 예전 편집본(지우지 않음) |
| `editor_cache/` | 초안에서 만든 편집 시작용 HWPX(최근 4개). 묶음·두문·글꼴이 바뀌면 새로 만든다 |

## 3. 경로

| 메서드 | 경로 | 하는 일 |
|---|---|---|
| GET | `/api/events/{id}/docs/{module}/editor/file?source=auto\|draft` | 편집기에 띄울 HWPX. 머리 `X-Doc-Source`·`X-Doc-Sha`·`X-From-Md-Sha` |
| PUT | `/api/events/{id}/docs/{module}/editor/file?base=&from_md=` | 편집본 저장. base가 지금 편집본 해시와 다르면 409 `doc_conflict` |
| POST | `…/editor/keep` | 초안이 바뀌었다는 알림 끄기 |
| POST | `…/editor/discard` | 편집본을 `edited_old/`로 치우고 초안으로 다시 시작 |
| GET | `/api/fonts/{name}/file` | 설정 > 글꼴에서 넣은 글꼴 파일(편집기 글꼴 공급용) |
| GET | `/rhwp/…` | 편집기(`vendor/rhwp-studio/`) |

`DocView.edited`에 편집본 상태가 실린다. 편집본이 있으면 `DocView.findings`는 편집본 글을 검사한 결과다.

## 4. 편집기 넣는 법

- 판은 rhwp 0.9.1 하나로 고정한다. studio는 소스(v0.9.1)에서 vite로 빌드하고, WASM은 같은 판으로 npm에 공개된
  `@rhwp/core@0.9.1`을 쓴다. Rust로 다시 컴파일하지 않는다. 다시 만들 때는 `bash scripts/build_rhwp_studio.sh`.
- 빌드할 때 뺀 것: AI 도우미(`RHWP_WITHOUT_AI`), 외부 웹 글꼴(`RHWP_DISABLE_EXTERNAL_WEBFONTS`),
  HwpCtrl(`RHWP_WITHOUT_HWPCTRL`), 서비스 워커·견본 문서. 앱 화면 시험에서 바깥 주소로 나가는 요청이 없음을 확인했다.
- 화면은 `@rhwp/editor`의 `createEditor`로 `/rhwp/?chrome=embed` iframe을 붙인다.
  - embed 모드라 편집기 안 파일 열기·저장·복구 창이 없다.
  - 위 차림표는 숨기고 도구 막대(글자 모양·문단·표)만 보인다. 같은 출처 iframe에 작은 스타일을 넣는다.
- 편집기의 브라우저 자동 보관(복구 초안)은 끈다(`rhwp-settings.autosave`). 저장은 앱 서버만 한다.
- 사람이 친 글자는 `onDocumentChanged`로 오지 않는다(바깥 명령만). 그래서 1초마다 `getDocumentState().dirty`를 묻는다.
- 설정 > 글꼴의 글꼴은 `window.rhwpStudio.fonts.setProvider`로 넘긴다(같은 출처라 직접 부른다). 바이트는 앱 서버에서만 읽는다.

## 5. 다른 기능과 맞물리는 규칙

- **바뀜 판정:** 내보낸 본문(HWPX·PDF·편집본에서 뽑은 평문)은 편집본 해시, 붙임 1과 초안으로 대신 만든 평문은 초안 해시와 견준다(서버 `stale.export_source_sha`, 화면 `isExportStale` 같은 규칙).
- **행사 카드 오류·주의 수:** 편집본이 있으면 편집본 글로 센다.
- **개인정보 삭제:** 편집본·보관본·편집 시작 사본(HWPX) 안의 이름도 찾는다. 이름이 있으면 편집본은 지우고(`edited.md`·`edited.json`도), 문서는 이름을 바꾼 초안으로 돌아간다.
- **내보내기 도중 저장:** 내보내기는 시작할 때 편집본을 잠금 안에서 한 벌 떠서 쓴다. 그사이 편집본이 치워지면 다시 누르라는 오류를 낸다.
- **저장 중 입력:** 저장 단추를 누른 뒤 더 친 글자는 '저장됨'으로 치지 않는다. 새 초안이 와도 고치던 내용이 있으면 덮지 않고 알림만 띄운다.

## 6. 알려진 한계(1차)

- **떠 있는 표:** rhwp 0.9.1은 떠 있는 표 뒤 문단을 표 위에 겹쳐 그린다. 편집 시작용 HWPX에서는 문단에 붙은 떠 있는 표를
  '글자처럼 취급'으로 바꿔 피한다. kordoc 그림·쪽 수·다시 읽은 글은 바꾸기 전과 같았다(예시 4종).
- **다른 문서가 읽는 글:** 다른 문서(협조 공문이 읽는 계획서 등)와 바깥 연결(MCP)은 아직 초안 MD를 읽는다.
- **검사 위치:** 검사 결과의 [줄로 가기]는 편집본에서 쓰지 않는다. 결과 문구와 원문 일부로 찾는다.
- **붙임 1:** 협조 공문 붙임 1은 초안 MD에서 만든다. 화면 편집기로는 고치지 않는다.
- **PDF:** PDF는 kordoc이 편집본을 그린 것이다. 편집기 화면과 줄바꿈이 조금 다를 수 있다. 정본 확인은 한글에서 한다.
- **편집기 대신 MD:** `vendor/rhwp-studio/`가 없으면(빌드 전) 화면은 예전 MD 편집으로 돌아간다.
