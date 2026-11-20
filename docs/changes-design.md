# 바뀜 판정 모듈 설계 (구조 검토 후보 01)

2026-11-19 사용자 관점 구조 검토 후보 01('바뀜 판정이 종류·문구·처방을 완성해서 내기')을 문답으로 정했다. 결정 원문은 `decisions.md` 5장 '바뀜 표시'다. 이 문서는 그 결정을 담는 인터페이스를 적는다. 설계 4안(진입점 최소·최대 유연성·흔한 호출자 우선·판정 어댑터)을 비교해 '판정 어댑터' 안을 바탕으로 나머지 안의 장점을 섞었다. **구현(2026-11-19, 커밋 전)** — 핵심·글 문서(7장), 인쇄(8장), 프런트(9장), 검토 보완(10장). 홍보물·참석자 페이지 구현(2026-11-19, 커밋 전) — 11장(구현 메모 11-8, 검토 보완 11-9).

## 1. 무엇이 문제였나

- 바뀜 판정(`docs/stale.py`)은 깊지만 심을 넘을 때 화면 문구 문자열 목록으로 납작해진다. 카드 4곳이 `기본정보 바뀜(…)`으로 다시 감싸고, 문서 화면은 문구 끝말(`EXPORT_STALE_SUFFIX`)로 처방을 고르고, 결과보고 탭은 처방을 고정 문장으로 둔다.
- 명단 바뀜은 카드(`roster/hashing`, 전원 기준)와 인쇄 화면(`printing/checks`, 대상 기준)이 따로 판정하고, 출력(`printing/service.run_print`)은 매번 전원 해시를 적는다. 안내 문자는 식이 다른 세 번째 해시를 쓴다. 명패 대조는 검사 문장을 정규식(`plateMarks`)으로 다시 읽는다.
- 어느 칸이 '코드가 끼우는 사실'이고 어느 칸이 'AI 서술 입력'인지는 코드가 이미 안다(`ds.prose_hashes`·`_INPUTS_NO_PROSE`·`_INPUTS_PROSE_ONLY`, 결과보고 `@fact:*`). 다만 그 지식은 `pipeline/refill.py`의 `resolvable_*`에만 쓰이고 판정은 모른다.

## 2. 인터페이스

의존 범주는 local-substitutable(행사 폴더 파일)이다. 시험은 임시 폴더로 하고 외부 포트는 두지 않는다.

```python
# app/contracts.py
Remedy = Literal["refill", "regenerate", "reexport", "reprint"]      # 표 다시 채우기 / 다시 만들기 / 다시 내보내기 / 다시 출력. 나중: "republish"
ChangeKind = Literal["기본정보", "문서별 입력", "앞선 산출물", "양식 묶음", "고정 블록",
                     "내보낸 파일", "명단", "받는 사람", "판정 못 함"]
PersonMark = Literal["추가", "빠짐", "바뀜"]

class ChangeItem(BaseModel):                 # 바뀜 항목
    kind: ChangeKind
    text: str                                # 완성 문구. 카드·띠가 그대로 그린다
    remedy: Remedy | None                    # 이 항목을 모두 끄는 처방(모듈이 할 수 있는 것 중). 없으면 None

class Changes(BaseModel):
    items: list[ChangeItem] = []             # 종류당 하나. 무거운 처방 순 → 종류 선언 순
    remedies: list[Remedy] = []              # 띠 단추. items[].remedy ∪ 일부만 끄는 약한 처방(모듈 능력 안), 무거운 순
    partial: dict[Remedy, str] = {}          # 약한 처방이 무엇을 푸는지 짧은 문구(예: refill → '장소만')
    note: str | None = None                  # 옛 문서 안내 한 줄 등
    people: dict[str, list[PersonMark]] = {} # 사람 id → 표시. 출력 대상(안내는 그 묶음 수신자) 기준. 이름 없음, 개수 제한 없음
```

```python
# app/changes/__init__.py
class UnknownModule(LookupError): ...

def changes(event, folder, module_id, *, part="main", batch=None) -> Changes:
    """읽기 전용(salt도 만들지 않음). 데이터 문제로 예외를 던지지 않는다. 미등록 모듈이면 UnknownModule.
    산출물이 없거나 주차 모듈이면 빈 Changes. 안내는 batch=None이면 안내 문안 판정 + 채널·대상군별 마지막
    내보내기, batch(내보낸 CSV 파일 이름)를 주면 그 묶음 수신자 판정만."""

def changes_all(event, folder, module_ids) -> dict[str, Changes]:
    """행사 화면 카드용. changes()와 같은 값을 내되 명단·salt를 한 번만 읽는다(글 문서 입력은 아직 모듈마다 — 8장)."""

def changes_batches(event, folder, batches) -> dict[str, Changes]:
    """안내 화면 내보내기 기록 줄용(10장에서 더함). 묶음마다 changes('notice', batch=…)와 같은 값.
    명단·salt·내보내기 기록을 한 번만 읽는다."""

def record_output(event, folder, module_id, printed, *, at, partial=False, batch=None) -> str:
    """방금 실제로 출력·내보낸 사람의 사람별 값을 적고 그 사람들의 명단 해시를 돌려준다(ExportRecord.from_sha256용).
    printed: attendee id 또는 Attendee(출력이 읽은 명단 사본 — 출력 도중 명단이 바뀌어도 뽑은 값이 남는다).
    파일 commit 뒤, 호출자가 쥔 artifact_lock 안에서 write_meta 앞에 부른다(스스로 잠그지 않음).
    partial=False면 기록을 교체, True(일부 다시 뽑기)면 사람별로 합친다. salt가 없으면 만든다.
    roster_fields가 없고 안내도 아닌 모듈, 명단에 없는 id → ValueError."""

# app/changes/doc.py — 처방 지식의 단일 원본
def refillable(event, folder, meta, module_id, part="main", *, inputs_data=None, facts=..., roster=...) -> dict[str, str]:
    """표 다시 채우기로 끌 수 있는 근거 키 → 지금 해시. settings 없이 계산. prose 기록이 없는 옛 meta는 빈 dict.
    키: 필드 경로, '@inputs'·'@inputs:<모듈>', '@artifact:<모듈>', '@roster'.
    pipeline/refill.py(resolvable)는 이 함수를 부른다 — '권한 처방 = 실제로 꺼지는 항목'.
    inputs_data·facts·roster는 표 다시 채우기가 이미 읽어 둔 값(그 값으로 블록을 만들었다). 없으면 디스크."""
```

```ts
// frontend/src/api.ts
export type Remedy = 'refill' | 'regenerate' | 'reexport' | 'reprint'
export interface ChangeItem { kind: string; text: string; remedy: Remedy | null }
export interface Changes { items: ChangeItem[]; remedies: Remedy[]; partial: Partial<Record<Remedy, string>>;
                           note: string | null; people: Record<string, ('추가' | '빠짐' | '바뀜')[]> }
// ArtifactView의 stale_fields·stale_labels·export_stale·stale_artifacts·bundle_changed → changes
// DocView.stale_labels → changes, PrintView.stale → changes(+ squeezed_ids), 안내 내보내기 요약 roster_changed → change
// (옛 필드는 프런트 단계에서 지웠다 — 9장)

// frontend/src/components/ChangeBand.tsx — 모듈 화면 띠 하나
export function ChangeBand(p: { changes: Changes | null | undefined; actions: Partial<Record<Remedy, () => void>>;
                                busy?: boolean; blocked?: Partial<Record<Remedy, string | null>> }): JSX.Element | null
// 카드: cardText(changes) = changes.items.map(c => c.text).join(' · ')  (처방 단추 없음, components/changeLogic.ts)
```

## 3. 구현이 숨기는 것

- 내부 심 `Judge`와 어댑터 셋: 글 문서(`changes/doc.py`, 계획서 등·결과보고·안내 문안), 인쇄 명단(`changes/printing.py`, 명패·서명부·자리배치), 안내 문자 수신자(`changes/notice_send.py`). 공통 마무리 `_finish`가 종류별 합치기·처방 올리기·정렬·문구를 맡는다. 공개 확장점(`register`)은 두지 않는다 — 어댑터 추가는 패키지 안 파일로 한다(홍보물·참석자 페이지는 다음 차례).
- 내부 심 `targets()`: 모듈별 출력 대상. 명패 targets, 서명부 rows, **자리배치는 배치도에 앉힌 사람**(자리 없는 배치 대상은 기존 '미배정' 검사가 맡는다), 안내 문자는 그 묶음 수신자.
- 사람별 기록 읽고 쓰기(`changes/_record.py`, 지금의 `rosterdata` merge·read·write를 옮김), 묶음별 안내 스냅숏.
- 문구 이름표(필드·내보낸 파일·블록·명단 필드), 모듈별 처방 능력표(안내 문안에는 refill 없음, 인쇄는 reprint만).
- 양식 묶음·고정 블록 hasher는 `changes/doc.py`의 모듈 변수로 옮긴다(지금 `pipeline/hooks.py`의 전역 대입 자리).

## 4. 규칙 (문답으로 정한 것)

- 종류당 한 줄. 한 종류 안에서 칸마다 처방이 갈리면 문구는 한 줄(`기본정보 바뀜(행사명, 장소)`), 띠에는 전부 푸는 처방을 앞에, 일부만 푸는 처방을 뒤에 두고 무엇이 풀리는지 짧게 적는다.
- prose 기록이 없는 옛 글 문서: [다시 만들기]를 앞에, [표 다시 채우기]를 함께 두고 안내 한 줄('예전에 만든 문서라 표만 채울지 알 수 없어요. 표를 채운 뒤 검사가 옛 값을 짚으면 다시 만드세요').
- 명패: '빠짐'을 보인다. 전체 출력 때 기록을 교체하고, [고른 n명 다시 뽑기]는 그 사람만 합친다.
- 사람별 기록이 없는 옛 출력 기록: 숫자 없이 `ChangeItem('판정 못 함', '명단 판정 못 함 — 한 번 다시 출력하면 사람별로 봅니다', 'reprint')`.
- 오류 방식: 깨진 명단은 `remedy=None` 항목 하나, 개인정보 삭제 뒤 결과보고는 명단 항목 없음, hasher 예외는 그 항목만 뺀다.

## 5. 지워지는 것

`EXPORT_STALE_SUFFIX`(DocPage), `plateMarks`(screenLogicB), 카드 4곳의 `기본정보 바뀜(…)` 감싸기와 ModuleCard의 `sum.stale` 덧붙이기, `roster/hashing`의 `stale_label`·`change_counts`·`describe`·`SELECTORS`, `printing/checks`의 `stale_labels`·`current_people`, `rosterdata`의 `change_summary`·`change_label`, `notice/recipients.roster_hash`, `run_print`의 `@roster` 전원 해시 기록, `StaleInfo.labels`·`view_flags`의 바뀜 조립. 홍보물 4곳은 다음 차례까지 `compute`·`labels()`를 그대로 쓴다. 글 문서 생성 때의 `take_snapshot`은 그대로 둔다.

## 6. 시험 (`backend/tests/test_changes.py`, 인터페이스만 거친다)

1. 서명부: 행사명·장소 변경 + 명단 1명 직위 변경 → 카드와 화면이 같은 `["기본정보 바뀜(행사명, 장소)", "명단 바뀜(1명 직위)"]`, 중복·이중 문구 없음(바뀐 칸은 필드 이름표로 센다 — 7장).
2. 대상이 아닌 1명만 고침 → 명단 항목 없음('40명 추가' 재현 → 해소).
3. 명패 3명 바뀜 → `partial=True`로 1명 다시 뽑기 → `people`에 2명만 남음. 대상에서 빠진 내빈은 '빠짐'.
4. 결과보고 내보낸 파일만 오래됨 → `remedies == ['reexport']`.
5. `refillable`이 끄는 키와 refill 처방 항목이 같다. 안내 문안에는 refill이 없다. 옛 스냅숏이면 '판정 못 함', 옛 문서면 두 단추 + 안내.

옛 단위 시험(`hashing.stale_label`, `checks.stale_labels`, `plateMarks` 등)은 새 인터페이스 시험이 생기면 지운다.

## 7. 구현 메모 (2026-11-19 핵심·글 문서 단계)

설계에서 정하지 않았거나 달라진 것만 적는다.

- **refillable 키·인자**: 앞선 산출물 키는 `@artifact:<모듈>`로 머리를 붙였다(모듈 id `venue`와 필드 경로 `venue`가 겹칠 수 있어서). 표 다시 채우기가 ctx로 읽어 둔 값으로 재야 해서(다시 채우는 도중 저장된 입력을 '해소됨'으로 적지 않게) 키워드 인자 `inputs_data`·`facts`·`roster`를 더했다. 읽기만 하므로 salt가 없으면 '@roster'는 끄지 않는다(옛 `module_hashes`는 salt를 만들었다).
- **코드 part**(계획서·결과보고 기안 본문)는 main의 판정 근거를 쓰므로 main으로 판정한다. 그 part 화면에서는 고정 블록뿐 아니라 **모든 종류**(기본정보·입력·앞선 산출물·명단)를 [다시 만들기]로 낸다 — 그 part의 표 다시 채우기는 코드 part만 다시 지어 main 근거를 하나도 끄지 않는다(10장). 내보낸 파일은 그대로 [다시 내보내기].
- **종류별 문구**(4장에 예가 없던 것): `문서별 입력 바뀜`(이 문서만) / `문서별 입력 바뀜(이 문서, 장소 확보)`, `앞선 산출물 바뀜(계획서(안))`, `양식 묶음 바뀜`, `고정 블록 바뀜(진행표)`, `내보낸 파일 오래됨(HWPX, PDF)`. 깨진 명단은 `명단 바뀜(명단을 읽을 수 없음)`(처방 없음).
- **partial**: 일부만 푸는 처방이 생기면 그 처방이 푸는 것 전부(다른 종류에서 전부 푸는 것 포함)를 `…만`으로 적는다. 예: 기본정보(행사명=서술, 예산=표만) + 진행표 바뀜 → `{refill: '예산, 진행표만'}`.
- **처방 올리기**: 모듈이 못 하는 refill은 regenerate로 올린다(안내 문안의 고정 블록). 올릴 곳이 없는 처방(안내 문안의 reexport 등)은 항목 처방 없음.
- **글 문서 밖 모듈**(명패·서명부·자리배치·홍보물·참석자 페이지 등)은 임시 어댑터 `changes/_interim.py`가 지금 판정(`stale.compute`)을 항목으로 옮긴다 — 인쇄 모듈은 reprint, 그 밖은 처방 없음. 인쇄 단계가 `printing.py`·`notice_send.py`로 바꾼다.
- **명단(글 문서)**: 시나리오 내빈·결과보고 출석은 이 단계에서 지금 판정(`roster/hashing.stale_label`, 전원 기준)을 어댑터 안에서 그대로 쓴다. 대상 기준으로 바꾸는 것은 인쇄 단계(8장 '글 문서 명단'에서 옮김).
- **훅**: 양식 묶음·고정 블록 hasher는 `app.changes.doc.BUNDLE_HASHER`·`BLOCK_HASHERS`다. `stale.compute`도 인자가 없으면 여기를 읽는다(홍보물 호환).
- **옛 필드**: `ArtifactView.stale_*`·`export_stale`·`bundle_changed`, `DocView.stale_labels`는 Front 단계까지 함께 낸다(`stale.legacy_card_fields`, `changes._judge_all`이 StaleInfo를 같이 돌려준다 — 둘 다 9장에서 지움). `view_flags`는 `stale.doc_flags`(사용자 수정·새 생성본·오류·주의 수)로 줄였다.
- **record_output**: 명단 모듈은 지금 `rosterdata`의 읽기·합치기·쓰기를 불러 동작한다(아직 `run_print`가 부르지 않음). 안내(notice)는 `NotImplementedError` — 안내 문자 어댑터 단계.
- **남은 것**(→ 8장에서 일부 해소): `changes_all`이 명단·salt·입력을 한 번만 읽는 공유는 아직 없다(모듈마다 `stale.compute`가 읽음) — 인쇄 단계에서 명단 읽기를 어댑터로 옮길 때 묶는다.

## 8. 구현 메모 (2026-11-19 인쇄 단계: 인쇄 명단·자리배치·안내 문자)

- **어댑터**: `changes/printing.py`(명패·서명부·자리배치), `changes/notice_send.py`(안내 문자 수신자), 공통 조각 `changes/_roster.py`(명단·salt 한 번 읽기 `Reads`, 사람별 비교 `compare`, 문구 `describe`, 필드 이름표, 글 문서의 명단 대상 `doc_people`), 사람별 기록 `changes/_record.py`(옛 `rosterdata`의 기록 읽기·합치기·쓰기를 옮김). `_interim.py`는 홍보물·참석자 페이지만 남았다(처방 없음).
- **출력 대상 targets()**: 명패 `np_mod.targets`, 서명부 `signin.rows`, 자리배치 `seating.layouts.seated`(배치도에 앉힌 사람 — `run_print`도 같은 함수로 뽑는다).
- **비교와 문구**: 대상인데 기록 없음 '추가', 기록 있는데 대상 아님(명단에서 지움 포함) '빠짐', 기록한 필드 값이 다름 '바뀜'. 문구는 개수와 필드 이름표 — `명단 바뀜(1명 추가, 1명 빠짐, 2명 직위)`(옛 `change_label` 규칙. 6장 1의 예 `1명 바뀜`은 이름표로 바꿨다 — 무엇을 다시 확인할지 알려 주고 옛 화면 문구와 같아서). 명패도 '빠짐'을 보이고 '출력 안 됨' 대신 '추가'로 센다.
- **판정 못 함**: 인쇄 meta는 있는데 사람별 기록이 없거나 깨졌거나 salt가 없으면 `ChangeItem('판정 못 함', '명단 판정 못 함 — 한 번 다시 출력하면 사람별로 봅니다', 'reprint')`. 깨진 명단은 `명단 바뀜(명단을 읽을 수 없음)`(처방 없음).
- **자리배치 배치 고침**: 출력 뒤 배치도 revision이 바뀌면 `문서별 입력` 종류로 `자리배치 바뀜(출력 뒤 배치를 고침)`(reprint). 옛 인쇄 화면 문구를 그대로 두려고 조각에 '완성 문구' 표시(`Hit.whole`)를 더했다. 이제 카드에도 나온다.
- **record_output 호출**: `run_print`가 파일 commit 뒤·`write_meta` 앞(같은 `artifact_lock` 안)에서 부른다. 명패 전체 출력은 교체, `only_ids`는 합침(이때 `meta.field_hashes`는 옛 값을 그대로 둔다 — 10장), 서명부·자리배치는 교체. `printed`에 출력이 읽은 명단 사본(Attendee)을 넘겨 출력 도중 바뀐 값이 기록에 섞이지 않게 했다(인자 확장). 명패 대조표는 출력 전에 그려야 해서 쓰지 않고 만든 기록(`_record.preview`)으로 그린다. `meta.field_hashes['@roster']`(전원 해시)는 더 적지 않고, 옛 인쇄 meta에 남은 값은 판정이 보지 않는다(`stale._roster_stale`은 글 문서만). 내보내기 기록의 `from_sha256`은 record_output이 돌려준 '이번에 뽑은 사람' 해시.
- **안내 문자**: `export_csv`가 CSV를 옮긴 뒤 같은 잠금 안에서 `record_output(..., batch=<CSV 파일 이름>)`을 부르고, 기록 줄의 `roster_hash`에 돌려받은 해시를 적는다(`notice/recipients.roster_hash` 삭제). 기록 파일은 `private/outputs/notice/recipients/<파일 이름>.json`. 묶음 판정은 '빠짐'·'바뀜'만 본다(새로 대상군에 든 사람은 [안 보낸 사람만] 거르개 몫). 문구: batch를 주면 `받는 사람 바뀜(1명 빠짐, 1명 전화)`, batch가 없으면 갈래 이름 `받는 사람 바뀜(문자 내빈, 메일 고른 사람)`. 갈래 = 채널·대상군·골라 보냄·거르개(설계의 '채널·대상군'에 골라 보냄·거르개를 더했다 — [안 보낸 사람만] 내보내기가 앞선 전체 내보내기를 가리지 않게). 사람별 기록이 없는 옛 내보내기는 `받는 사람 판정 못 함 — 한 번 다시 내보내면 사람별로 봅니다`. 받는 사람 항목에는 처방 단추가 없다(안내 처방 능력표에 reexport가 없다 — 다시 내보내기는 그 기록 줄에서). `NoticeExportSummary.change`(그 묶음 항목)를 더했고 `roster_changed`는 9장에서 지웠다.
- **글 문서 명단**: `roster/hashing.stale_label`을 `changes.doc.roster_label`로 옮겼다(모듈 해시 비교, 시나리오 소개 순서). 글 문서에는 사람별 기록이 없어 개수를 내지 않는다. 시나리오의 대상(연결된 내빈)은 `_roster.doc_people` — 생성 때 해시(`hashing.module_hashes`)도 같은 함수를 쓴다.
- **지운 것**: `roster/hashing`의 `stale_label`·`change_counts`·`describe`·`SELECTORS`·`select`·`FIELD_LABELS`, `printing/checks`의 `stale_labels`·`current_people`·`roster_fields`, `rosterdata`의 `change_summary`·`change_label`·`read_snapshot`·`write_snapshot`·`merge_snapshot`·`FIELD_LABELS`, `notice/recipients.roster_hash`, `run_print`의 `@roster` 기록, 인쇄 화면의 '명단 바뀜' 검사 덧붙이기(띠와 같은 말이라 — 명패 대조표 줄 표시용 검사는 남김, 같은 비교 `printing.person_marks`를 쓴다).
- **화면 모델**: `PrintView.changes`·`squeezed_ids`(명패, 바뀐 사람 제외)를 더했다. `PrintView.stale`은 9장에서 지웠다.
- **changes_all 공유**: 명단·salt는 `_roster.Reads` 하나를 모든 모듈이 쓴다(인쇄·안내 문자·글 문서의 깨진 명단 확인). 글 문서 판정(`stale.compute`)의 입력·명단 읽기는 아직 모듈마다 따로다.

## 9. 구현 메모 (2026-11-19 프런트 단계)

- **띠·카드**: `components/ChangeBand.tsx`(띠 하나)와 순수 계산 `components/changeLogic.ts`(`cardText`·`bandButtons`·`hasChanges`·`REMEDY_LABELS`, node 시험 `frontend/tests/changes.test.mjs`). 띠는 항목 문구를 ` · `로 한 줄, `note` 한 줄, `remedies` 중 화면에 처리 함수가 있는 것만 받은 순서(무거운 순)로 단추를 둔다(첫 단추가 주 단추). 일부만 푸는 처방은 `표 다시 채우기 (예산만)`처럼 붙인다. 처리 함수가 없는 처방은 단추를 빼고 개발 중에만 `console.error`.
- **인자 확장**: 2장의 `ChangeBand`에 `busy`(작업 중 전부 막음)와 `blocked`(처방별 막는 이유 — 값이 있으면 막고 title로 보임, 예: '원고를 먼저 저장하세요')를 더했다. 화면마다 기존 단추가 막히던 조건을 띠 단추도 그대로 따르게 하려고.
- **화면별 처방 연결**: 문서 화면(DocPage) regenerate=다시 만들기(생성 도구의 제목·단추도 같은 이름 — 10장, 이름 확인 포함), refill=표 다시 채우기, reexport=HWPX·PDF 만들기. 결과보고(ReportDocTab) regenerate=그 부분만 다시 만들기(기안 본문 화면은 켜진 부분 모두 만들기 — 코드 part는 상세 기준이라), refill·reexport는 같은 화면 동작(사진 확인 포함). 안내 문안(NoticePage) regenerate만. 인쇄(명패·서명부)·자리배치 reprint=그 화면의 전체 출력(명패는 [고른 n명 다시 뽑기]가 따로 있다). 띠는 명패·서명부 본문 위(가운데 칸)에 둔다 — 출력 함수가 본문에 있어서.
- **명패 대조**: `plateMarks`(검사 문장 정규식)를 지우고 `screenLogicB.plateMarksById(changes.people, squeezed_ids)` — 사람 id 기준이라 저장 안 한 대상 고침(순번이 바뀜)과 섞이지 않는다. 표시는 `누락·빠짐·바뀜·압축` — 판정의 '추가'(대상인데 출력 기록 없음)를 명패 화면에서는 '누락'으로 부른다(검사 '명패 누락'·대조표 PDF '누락'과 같은 말, 10장). 띠 문구는 판정 그대로 `명단 바뀜(1명 추가 …)`. '빠짐'은 대상이 아닌 줄(대상 아닌 사람도 보기)에도 보인다. 단추는 [누락·바뀜 고르기](`reprintPicks`). '대조' 열은 성명 바로 뒤(10장).
- **카드**: 행사 화면 카드 4곳이 `cardText(ArtifactView.changes)`를 그대로 그린다. 문서 카드의 `기본정보 바뀜(…)`·`<모듈> 바뀜`·`양식 묶음 바뀜` 조립과 '내보낸 파일이 지금 원고보다 오래됐습니다' 줄, 3단계 카드의 인쇄 화면 `stale` 덧붙이기를 지웠다. 주차 카드의 '명단 바뀜(대상 확정 뒤 차량번호가 바뀜)'은 주차 자체 판정이라 따로 둔다(주차는 바뀜 항목 밖). 홍보물·참석자 페이지 카드는 화면 응답의 자체 판정(`PromoStale.labels`·`AttendeePageView.stale`)을 먼저 쓰고, 못 읽었을 때만 `cardText`(백엔드 `_interim` 항목 — 그 모듈도 `changes`가 나온다). → 11-8에서 `cardText`만 쓰게 바꿨다.
- **문서 화면 머리 배지**: 따로 계산하던 '내보낸 파일이 옛 판' 배지를 지웠다('바뀜' 배지 + 띠의 `내보낸 파일 오래됨(…)`이 같은 판정).
- **안내 내보낸 기록 줄**: `roster_changed` 배지 대신 `change.text`(예: `받는 사람 바뀜(1명 빠짐, 1명 전화)`, 옛 기록은 '받는 사람 판정 못 함 — …')를 그대로 보인다.
- **지운 옛 필드**: `ArtifactView.stale_fields·stale_labels·export_stale·stale_artifacts·bundle_changed`, `DocView.stale_labels`, `PrintView.stale`, `NoticeExportSummary.roster_changed`, `stale.legacy_card_fields`, `changes._judge_all`·`_Judged`(판정은 `changes()`·`changes_all()`만). api.ts의 `changes`·`squeezed_ids`·`change`는 필수 필드가 됐다. `StaleInfo.labels()`·`stale.compute`는 홍보물·참석자 페이지가 쓰므로 남긴다(→ 11-8에서 `labels()`는 지웠다. `compute`는 글 문서·인쇄 기본정보용으로 남음).

## 10. 구현 메모 (2026-11-19 검토 보완)

검토 지적 6건을 확인해 모두 고쳤다(시험 먼저).

- **코드 part 처방**: 결과보고 기안 본문 탭에서 띠가 [표 다시 채우기]를 냈지만 그 탭의 표 다시 채우기(`_refill_code_part`)는 아무 바뀜도 끄지 않았다. `doc.judge`가 코드 part면 `refillable`을 부르지 않아(빈 dict) 모든 종류가 regenerate가 된다(7장 '코드 part' 고침). 시험 `test_code_part_band_offers_only_what_its_screen_clears`.
- **안내 화면 읽기**: `notice_view`가 내보내기 기록 줄마다 `changes(batch=…)`를 불러 명단·salt·기록 파일을 줄 수만큼 다시 읽었다. 공개 함수 `changes_batches`를 더하고(2장), `_roster.Reads`가 안내 내보내기 기록도 한 번만 읽는다(`notice_log()`). 시험 `test_notice_view_reads_roster_and_log_once_for_all_batches`.
- **명패 일부 다시 뽑기와 기본정보**: `[고른 n명 다시 뽑기]`가 `meta.field_hashes`를 지금 기본정보로 새로 써서, 다시 뽑지 않은 명패에 옛 행사명이 남아도 '기본정보 바뀜'이 꺼졌다. 일부 다시 뽑기는 옛 값을 그대로 두고 전체 출력만 새로 쓴다. 시험 `test_nameplate_partial_reprint_keeps_field_change`.
- **명패 화면 낱말**: 대조 칸 '추가'·검사 '명패 누락'·대조표 PDF '누락'이 같은 사람을 다른 말로 불렀다. 명패 화면 표시·단추를 '누락'·[누락·바뀜 고르기]로 맞췄다(9장). 띠 문구('명단 바뀜(1명 추가 …)')는 명단 쪽 말이라 그대로.
- **같은 동작 두 이름**: 문서 화면 생성 도구의 '다시 생성'을 띠와 같은 '다시 만들기'로(입력 저장 안내 '다시 만들거나'도).
- **명패 대조표 열**: '대조' 열을 성명 바로 뒤로 옮겨 보통 노트북 폭에서 가로 스크롤 없이 보이게 했다.
- **남은 것**: `changes_all`에서 글 문서 판정(`stale.compute`·`roster_label`·`_roster_hash_now`)의 입력·명단 읽기 공유(8장 끝). 글 문서 띠(DocPage·결과보고)는 AI 생성이 필요해 실제 화면으로는 확인하지 못했다.

## 11. 홍보물·참석자 페이지 (2026-11-19 설계 보강 → 홍보물·참석자 페이지 구현(2026-11-19, 커밋 전), 메모 11-8·11-9)

바뀜 판정의 마지막 범위. (설계 당시) 임시 어댑터 `changes/_interim.py`(처방 없음)와 화면별 자체 판정
(`PromoStale.labels` = `StaleInfo.labels`, `banner.stale_items`, `recruit.stale_labels`·`pages.stale_labels`)이 따로 논다.
글 문서·인쇄와 같은 항목 모양(`ChangeItem`·`Changes`)으로 바꾼다. 코드와 대조해 정한 것 가운데 사용자에게 물을 만한 것은
**(권장안으로 정함)** 표시를 붙였다.

### 11-1. 지금 판정 지도 (코드 대조)

| 모듈 | 화면 바뀜 표시 | 검사 판(Finding) | 바뀜 근거를 새로 찍는 동작 | meta |
|---|---|---|---|---|
| poster | `poster_api.build_view` → `PromoStale(labels=StaleInfo.labels)`, `PosterPage`의 `PromoStaleBox` + [판형 탭에서 다시 출력](탭 이동만) | 판형 카드 '이전 출력 — 다시 출력하세요'(프런트 `PosterFormats` `fresh` = `png.from_sha256 === current_sha256`) | `store.choose`(대표로 고르기, `POST /promo/poster/choose/{vid}`)·`store.record_render`(출력 작업, `POST /promo/poster/render`). 시안 만들기(`POST …/variants`)는 시안 옆 파일(`VariantSide`)에만 적고 meta 근거는 그대로 | `PromoMeta.field_hashes`(requires·uses, 식순 끔이면 program 뺌 + `@inputs`)·`artifact_hashes`(plan)·`promo_exports`(from_sha256 = 그 판형 원고) |
| banner | `banner_api.build_view` → `PromoStale`, `BannerPage` `PromoStaleBox`(단추 없음) | `banner.stale_render_findings`(품목별 'source' 원고 바뀜·'text' 지금 사실로 다시 지은 원고 txt와 다름, `stale_items`), 지시서 `order.py` `ob.stale`(같은 함수, 붙임에서 뺌) | 품목 시안 출력(`POST /promo/banner/items/render`, 고른 품목 또는 전체) → `banner.commit_renders`가 **모듈 전체** 근거를 새로 찍음 | `field_hashes`(+ `@inputs:poster`)·`artifact_hashes`(poster)·`promo_exports`(품목 판형 pdf·png·txt) |
| signage | `signage_api.build_view` → `PromoStale` | — | 출력(`POST /promo/signage/render`) → `signage.py`가 meta를 새로 씀 | `field_hashes`(시간 줄 없으면 program 뺌)·`artifact_hashes`(poster) |
| slides | `slides.build_view` → `PromoStale` | 시나리오 대조('정보') | 출력(`POST /promo/slides/deck/render`) → `slides.py`가 근거 새로 씀 | `field_hashes`·`artifact_hashes`(poster·scenario) |
| recruit_page | `recruit.build_view` → `AttendeePageView.stale`(문자열), `PageFrame`의 `PageStaleBox` + [다시 올리기](`state.publish`) | — | `recruit.publish`(`POST /pages/recruit_page/publish`, 상태 그대로 다시 보냄. 닫은 페이지는 409) | `RecruitMeta.config_sha256`(올린 본문 status 뺀 전체 해시) |
| esign·survey | `pages.build_view` → `stale`(문자열, 건수 상한 2/3 규칙) | — | `pages.publish`(`POST /pages/{module}/publish`) | `config_sha256`·`published_max` |

- 카드: `PromoModuleCard`·`AttendeeModuleCard`는 화면 응답의 자체 판정(`sum.stale`·`view.stale`)을 먼저 쓰고, 못 읽었을 때만
  `cardText(artifacts.changes)`(→ `_interim`)를 쓴다.
- 참석자 페이지 meta.json은 `RecruitMeta`(module_id·created_at 없음)라 `list_artifacts`가 `DocMeta`로 읽지 못해 **산출물
  목록에 아예 없다** — 지금 카드의 `_interim` 경로는 참석자 페이지에서 늘 빈 값이다. 홍보물 meta는 `PromoMeta`(ArtifactMeta를
  넓힘)라 목록에 있다.
- 판정에 설정이 든다: 참석자 페이지 본문(`build_page_config`)은 `AttendeePageSettings.google_contact`·`rate_per_min`을,
  현수막 'text' 판정(`build_item`)은 `Settings`(글꼴 등)를 읽는다. `changes()`에는 settings 인자가 없다(11-4).

### 11-2. 처방과 그 화면 처리 함수

| 모듈 | 처방 능력 | 처방 | 프런트 처리 함수 | 백엔드 엔드포인트 | 막는 조건(`blocked`) |
|---|---|---|---|---|---|
| poster | `{reprint}` | 다시 출력 | `PosterPage`의 `render(draft.formats, ['png','pdf'])` | `POST /api/events/{id}/promo/poster/render`(`record_render`가 근거를 새로 찍음) | 입력 저장 안 함 '입력을 먼저 저장하세요', 대표 시안 없음 '대표 시안을 먼저 고르세요', 작업 중(`busy`) |
| banner | `{reprint}` | 다시 출력 | 품목표의 `render()`(전체 시안 품목, 띠가 쓰도록 `BannerPage`로 올림) | `POST /api/events/{id}/promo/banner/items/render`(본문 없음 = 전체) | 품목표 저장 안 함 '품목표를 먼저 저장하세요', 시안 품목 0개 |
| signage | `{reprint}` | 다시 출력 | `SignagePage`의 `render()` | `POST /api/events/{id}/promo/signage/render` | 저장 안 함(지금 단추처럼 '저장하고 출력'이 아니라 막음), 장 0개·쪽수 초과 |
| slides | `{reprint}` | 다시 출력 | `SlidesPage`의 `render()` | `POST /api/events/{id}/promo/slides/deck/render` | 저장 안 함 |
| recruit_page·esign·survey | `{republish}` | 다시 올리기 | `PageFrame`의 `state.publish()` | `POST /api/events/{id}/pages/recruit_page/publish`, `POST /api/events/{id}/pages/{module}/publish` | `state.busy !== null`(busy), 입력 저장 안 함 '입력을 먼저 저장하세요', 공개 관문 오류(화면 응답 `publish_gate` — 409 page_gate 문구)(11-9). draft·closed는 항목이 없어 띠가 없다 |

- **홍보물 처방은 `reexport`가 아니라 `reprint`('다시 출력')** (권장안으로 정함). 기본값은 '판형·파일만 다시 만들면 되는 것 =
  reexport'였지만 홍보물 네 화면의 단추·안내가 모두 '출력'(‘출력(PDF·PNG)’, ‘시안 출력(전체 n개)’, ‘이전 출력 — 다시
  출력하세요’)이다. 10장 '같은 동작 두 이름' 교훈대로 띠 단추도 같은 말을 쓴다. 동작도 인쇄 모듈과 같다(지금 값으로 파일을
  새로 뽑고 근거를 새로 찍음).
- **포스터에 regenerate 없음** (권장안으로 정함). 시안 만들기(`POST …/variants`)는 새 시안을 쌓을 뿐 대표를 바꾸지 않아
  눌러도 항목이 꺼지지 않는다('누르면 그 항목이 꺼지는 것만' 원칙). 포스터의 사실(행사명·일시·장소·주최·대상·신청·문의·식순)은
  AI로 가지 않고 출력 때 표식에 지금 값을 끼우므로(`values.fact_values`·`refill_spans`) 다시 출력이 실제로 푼다. 대신 AI로만
  가는 입력(11-3 ②)은 판정 근거에서 뺀다.
- 현수막 띠의 [다시 출력]은 전체 시안 품목을 다시 낸다(띠는 항목 id를 받지 않는다). 품목 행의 [이 품목 출력]은 그대로 둔다
  (권장안으로 정함 — 바뀐 품목만 고르는 처방은 `Changes`에 품목 id가 없어 따로 길을 내야 한다. 전체 출력이 모든 항목을 끈다).
- 처리 함수가 없는 처방은 내지 않는다: 홍보물 능력표에 refill·regenerate·reexport·republish가 없으므로 `_core.finish`가
  올릴 곳 없이 처방 없음이 된다(실제로는 모든 조각이 reprint라 생기지 않는다).

### 11-3. 모듈별 항목·문구

공통: 판정은 `stale.compute`를 거치지 않고 새 어댑터 `changes/promo.py`가 같은 근거(`field_hashes`·`@inputs`·`artifact_hashes`)를
직접 비교한다(`stale.compute`는 글 문서·인쇄 기본정보용으로 남는다). 문구는 `_core._kind_text` 그대로.

**① 포스터** — meta가 없거나 대표 시안이 없으면(`chosen_variant is None`) 빈 Changes.

| 종류 | 조각 | 문구 예 | 처방 |
|---|---|---|---|
| 기본정보 | `field_hashes`의 바뀐 필드(이름표 `FIELD_LABELS`) | `기본정보 바뀜(행사명, 장소)` | reprint |
| 문서별 입력 | `@inputs` — **출력에 찍히는 칸만**(②) | `문서별 입력 바뀜` | reprint |
| 내보낸 파일 | 입력의 출력 판형마다 마지막 PNG·PDF 출력의 `from_sha256` ≠ 그 판형 지금 원고 해시(판형 고정 `format_variants`가 있으면 그 시안 해시, 없으면 `current_sha`) | `내보낸 파일 오래됨(A4 세로, A3 세로)` | reprint |

- 출력하지 않은 판형은 항목이 아니다(파일이 없음 — 출력 탭이 보인다). 판형 이름표는 `PROMO_FORMAT_LABELS`와 같은 백엔드 이름
  (`contracts.PROMO_FORMATS`의 이름)을 쓴다. 대표를 새로 고르거나 HTML·문구 표를 고치면 기본정보는 꺼지고(고르기가 근거를 찍음)
  내보낸 파일만 남는다.
- ② **포스터 `@inputs` 해시 보기**(권장안으로 정함): `store.inputs_hash`가 poster일 때 출력 때 끼우는 칸
  (`apply_text`·`contact`·`qr_url`·`signature`·`show_program`·`show_program_owner`·`formats`)만 해시한다(현수막의 `hash_view`와
  같은 자리). `brief`·`brief_confirmed`·`headline`·`subtitle`·`concept`·`variants`는 다음 시안의 AI 입력이라 지금 출력물을
  바꾸지 않는다 — 넣으면 [다시 출력]이 아무것도 고치지 않고 항목만 끈다. 현수막의 `@inputs:poster`도 같은 보기를 쓴다(포스터
  머리 문구를 고쳐도 현수막이 바뀜으로 뜨지 않는다 — 품목 원고는 문의처·신청·QR·식순 켬만 빌린다).
  **옛 meta**: 저장된 `@inputs`가 지금 입력의 옛 방식 해시(전체)와 같으면 바뀜 아님으로 본다(둘 중 하나와 같으면 그대로) —
  해시 방식을 바꿨다고 모든 포스터가 한 번씩 '입력 바뀜'이 뜨지 않게.
- ③ **포스터 근거에서 빼는 것**(권장안으로 정함): `summary`(포스터에 찍히지 않음 — 행사 성격 한 줄 제안에만 씀)는
  `store._optional_paths`에서 늘 뺀다(`tracked_paths`에서 빠지므로 옛 meta의 키도 보지 않는다). 앞선 산출물 `plan`은 포스터
  출력이 읽지 않는다(선언은 작업 대기용, `generate.py`에 쓰임 없음) — 어댑터의 '출력이 읽는 앞선 산출물' 표(`READS`)에서 뺀다.
  registry 선언은 바꾸지 않는다.

**② 현수막·배너**

| 종류 | 조각 | 문구 예 | 처방 |
|---|---|---|---|
| 기본정보 | `field_hashes` | `기본정보 바뀜(장소)` | reprint |
| 문서별 입력 | `@inputs`(품목표, `hash_view`로 상태·업체 확인 뺌), `@inputs:poster`(포스터 출력 칸 보기) | `문서별 입력 바뀜` / `문서별 입력 바뀜(이 문서, 포스터)` | reprint |
| 앞선 산출물 | `artifact_hashes['poster']` | `앞선 산출물 바뀜(포스터)` | reprint |
| 내보낸 파일 | `banner.stale_items`의 품목(이유 source·text 구분 없이) | `내보낸 파일 오래됨(3번 품목)` / `내보낸 파일 오래됨(1번 품목, 3번 품목)` | reprint |

- 품목 번호는 품목표 순번(`stale_render_findings`와 같은 `enumerate(…, 1)`). 시안 파일이 아직 없는 품목은 항목이 아니다(검사 판
  '정보'가 맡는다).
- 품목 하나만 출력하면 모듈 근거(기본정보 등)는 새로 찍히지만 다른 품목의 옛 파일은 'text'·'source'로 계속 잡힌다 — 품목 줄이
  실제 진실이다. 'text' 판정은 `Settings`가 필요하다(11-4 훅). 훅이 없으면 'source'만 본다(지금 `stale_items(settings=None)`과 같음).
- **검사 판 낱말 맞추기**: `stale_render_findings`의 두 문장 끝 '다시 만드세요' → '다시 출력하세요'(화면 단추 '시안 출력'·띠
  '다시 출력'과 같게). 앞부분은 `3번 품목 시안 파일이 …`로 둔다(검사는 까닭(원고·사실)을 더 자세히 알린다). 지시서
  `ob.stale`·붙임 빼기는 그대로(검사 기능).

**③ 안내 표시판·④ 진행 슬라이드** — 기본정보·문서별 입력·앞선 산출물(표시판 poster, 슬라이드 poster·scenario), 모두 reprint.
문구 예 `앞선 산출물 바뀜(포스터, 행사 시나리오)`. 슬라이드의 시나리오는 출력 내용이 아니라 대조('정보' 검사)에 쓰이지만 출력이
대조를 다시 하고 근거를 새로 찍으므로 [다시 출력]으로 둔다.

**⑤ 참석자 페이지**(recruit_page·esign·survey) — 새 어댑터 `changes/pages.py`.

| 조건 | 항목 |
|---|---|
| `config_sha256` 없음(올린 적 없음), 상태 draft·closed, 본문을 지을 수 없음(ValueError·TypeError·KeyError·PageTooLarge) | 없음(지금 규칙 그대로 — 닫은 페이지는 [다시 올리기]로 되살리지 않는다) |
| 지금 본문 해시(status 뺌, esign·survey는 2/3 규칙 적용) ≠ `config_sha256`, 부분 해시 있음 | `ChangeItem('올린 페이지', '올린 페이지 바뀜(행사 사실, 문항)', 'republish')` — 괄호 = 바뀐 부분 이름 |
| 같은 조건, 부분 해시 없는 옛 meta(또는 전체만 다르고 부분은 같음) | `올린 페이지 바뀜`(괄호 없음, republish) |

- 본문 짓기는 지금 함수 그대로: recruit `recruit.build_body(event, folder, inputs, settings, status)`, esign·survey
  `pages.build_body(module, …, count=roster_count(folder))`. 건수 상한 여유 규칙(직접 정하지 않았고 recruit가 아니며
  `count*3 <= published_max*2`면 `settings.max`를 `published_max`로 놓고 잼)을 한 함수 `pages.judged_body`로 모아 판정과 올리기
  기록이 같이 쓴다. recruit에는 지금처럼 적용하지 않는다.
- **부분**(권장안으로 정함 — 본문 `settings_obj`의 칸을 사람이 아는 이름으로 묶음):

  | 이름 | 본문 칸 |
  |---|---|
  | 행사 사실 | `settings.facts`(행사명·일시·장소·부서·문의처) |
  | 문항 | `questions` |
  | 접수 설정 | `settings.window`·`max`·`under14`·`apply`(모집)·`sign`(전자서명)·`survey`(만족도 묶음)·`rate` |
  | 개인정보 고지 | `settings.consent`·`purge_by` |
  | 공개 주소 | `settings.tokens`·`prev` |
  | 페이지 형식 | `e`·`page`·`settings.fmt`·`kind` |

  문의처는 사실과 고지 양쪽에 있어 문의처만 바꾸면 `올린 페이지 바뀜(행사 사실, 개인정보 고지)` — 둘 다 참석자가 보는 내용이라
  그대로 둔다. 장소만 바꾸면 `올린 페이지 바뀜(행사 사실)`.
- 다시 올리기 뒤 `publish`가 새 `config_sha256`·`config_parts`를 적어 항목이 꺼진다.

### 11-4. 새 Remedy·ChangeKind·meta 필드·훅

```python
# app/contracts.py
Remedy = Literal["refill", "regenerate", "reexport", "reprint", "republish"]
ChangeKind = Literal[..., "명단", "받는 사람", "올린 페이지", "판정 못 함"]   # '판정 못 함' 앞에 '올린 페이지'
# RecruitMeta(= PageMeta)에 추가(기본값 — 옛 meta도 읽힌다)
config_parts: dict[str, str] = {}    # 부분 이름(11-3 ⑤) → 그 부분 해시. 올릴 때 config_sha256과 함께 적는다
```

```ts
// frontend/src/api.ts
export type Remedy = 'refill' | 'regenerate' | 'reexport' | 'reprint' | 'republish'
// changeLogic.REMEDY_LABELS.republish = '다시 올리기'
```

- `_core.REMEDY_ORDER` = `("regenerate", "reprint", "republish", "refill", "reexport")`. `_kind_text`에 `'올린 페이지'` →
  `올린 페이지 바뀜(…)`(이름 없으면 괄호 없음 — 옛 meta는 `Hit(whole=True)`로 완성 문구).
- 처방 능력표: `changes/promo.py` `CAN = {reprint}`, `changes/pages.py` `CAN = {republish}`.
- **설정 훅**(권장안으로 정함): `changes()`·`changes_all()` 인자는 늘리지 않고, 글 문서의 `BLOCK_HASHERS`처럼 모듈 변수를 둔다.
  `app.changes.pages.PAGE_SETTINGS: Callable[[], AttendeePageSettings] | None`, `app.changes.promo.SETTINGS: Callable[[], Settings] | None`.
  `pipeline.hooks.install`이 `lambda: _settings(cfg).attendee_pages` / `lambda: _settings(cfg)`를 넣는다(시험 conftest는 비우고, 필요한
  시험이 넣는다). 없으면 참석자 페이지는 `AttendeePageSettings()` 기본값으로 짓고, 현수막 'text'는 보지 않는다. 카드와 띠가 같은
  훅을 읽으므로 (d)가 성립한다. 이유: 처방 판정이 settings 없이 계산된다는 2장 약속을 공개 인터페이스에서는 지키고, 설정 폴더를
  아는 곳(통합)만 훅으로 잇는다.
- **산출물 목록**: `list_artifacts`가 참석자 페이지 모듈(`ATTENDEE_PAGE_INPUTS`)의 meta를 `RecruitMeta`로 읽어 `config_sha256`이
  있으면 `ArtifactView(module_id, module_name, created_at=published_at, files=[])`를 넣는다(바뀜 밖 필드는 기본값). 그래야
  `changes_all`이 참석자 페이지 카드에도 같은 항목을 낸다. `changes._adapters`는 참석자 페이지를 `_read_meta`(DocMeta) 전에
  가른다.
- **화면 응답**: `PromoView.changes: Changes`(포스터·현수막·표시판), `SlidesView.changes`, `AttendeePageView.changes: Changes`.
  각 `build_view`가 `changes.changes(event, folder, module)`을 부른다(api 층에서 — 화면 판정과 카드가 한 함수).

### 11-5. 지울 것

- 백엔드: `changes/_interim.py`(남은 사용처가 없으므로 — `changes/__init__` 가지 정리), `PromoStale` 모델과 `PromoView.stale`·
  `SlidesView.stale`, `recruit.stale_labels`·`pages.stale_labels`·`AttendeePageView.stale`, `StaleInfo.labels()`(홍보물만 썼다 —
  `test_e2e_regressions.py:200`의 글 문서 단언은 `changes()` 단언으로 옮김), `docs/stale.py` 머리말의 '홍보물이 쓴다' 문장과
  `labels` 재수출 주석. `stale.compute`·`StaleInfo`(필드)는 인쇄 기본정보·글 문서 어댑터가 쓰므로 남긴다.
- 프런트: `PromoStaleBox`(stage4/common)·`PageStaleBox`(stage5/common)와 `.s5-stale` 스타일, `api.PromoStale`·`PromoView.stale`·
  `AttendeePageView.stale`, 카드의 `Summary.stale`·`loadSummary`의 `stale`, `view.stale.join` 우선 경로. 포스터 띠 옆의
  [판형 탭에서 다시 출력](띠 [다시 출력]이 대신함). 판형 카드의 '이전 출력' 배지는 남긴다(판형별 표시 — 띠의 `내보낸 파일
  오래됨(…)`과 같은 판정이 되게 같은 규칙: 판형 고정 시안이면 그 해시).
- 남기는 검사: `banner.stale_items`·`stale_render_findings`(낱말만 맞춤), `order.py` `ob.stale`.
- 옛 시험(새 인터페이스 시험이 덮으면 지움): `test_stage5_recruit.py`의 `recruit.stale_labels` 단언(704·706·745행 부근),
  `test_stage5_pages.py::test_stale_after_event_change`, `test_stage5_review_fixes.py::test_auto_max_change_from_one_more_person_is_not_stale`
  의 `["stale"]` 단언(→ `changes`), `test_stage4_stale.py`의 `.labels(...)` 단언(82·93행), `test_stage4_slides.py`의 `view.stale.*`,
  `test_stage4_signage.py`의 `v["stale"]…`, `test_stage4_contracts.py:232`의 `v.stale.labels`, `test_stage4_review_fixes.py::
  test_banner_stale_tracks_program_audience_and_poster_inputs`의 `stale_mod.compute(...).inputs`(→ `changes`). `test_changes_frontend.py`
  `OLD_NAMES`에 `PromoStale`·`PromoStaleBox`·`PageStaleBox`를 더한다. 근거 해시 자체(스냅숏·`stale_items`)를 보는 단위 시험은 남긴다.

### 11-6. 완료 기준 장면 (시험으로 재현 → 해소)

- (a) 포스터: 대표 시안 고르고 A4 출력 → 행사명 바꿈 → `changes(poster)` 항목 `기본정보 바뀜(행사명)`, remedies `['reprint']`.
  `GET /promo/poster`의 `changes`와 `changes_all`의 poster가 같다. 가짜 렌더로 `POST …/render` 뒤 항목 없음. 머리 문구(`headline`)만
  고치면 항목 없음. 대표 HTML을 고치면 `내보낸 파일 오래됨(A4 세로)`만.
- (b) 참석자 페이지: 모집 페이지 open으로 올림(가짜 웹 앱 transport) → 장소 바꿈 → 카드·`GET /pages/recruit_page`의 `changes`
  모두 `올린 페이지 바뀜(행사 사실)` + `['republish']` → `POST …/publish` 뒤 항목 없음. 상태 closed면 항목 없음. `config_parts` 없는
  옛 meta면 `올린 페이지 바뀜`. esign 명단 1명 늘림(상한 여유 안)은 항목 없음, 2/3를 넘으면 `올린 페이지 바뀜(접수 설정)`.
- (c) 현수막: 품목 3개 출력 → 3번 품목만 시안 고정을 바꿈 → `내보낸 파일 오래됨(3번 품목)`만(기본정보 항목 없음) → 전체 시안
  출력(가짜 렌더) 뒤 항목 없음. 검사 판 문장 끝이 '다시 출력하세요'.
- (d) `changes_all(event, folder, [모든 홍보물·참석자 페이지 모듈])`이 각 화면 응답의 `changes`와 같다(`list_artifacts`에 참석자
  페이지가 들어감 포함).

### 11-7. 시험 목록

백엔드 `backend/tests/test_changes_promo_pages.py`(인터페이스 `changes`·`changes_all`·화면 응답·API만 거침):
1. 포스터 (a) 셋(행사명→다시 출력, 머리 문구만→없음, HTML 고침→내보낸 파일). 판형 고정 시안이면 그 시안 해시로 잼.
2. 포스터 옛 meta(`@inputs`가 전체 해시)는 입력을 안 바꾸면 항목 없음. `summary`만 바꾸면 항목 없음. 계획서가 바뀌어도 없음.
3. 현수막 (c), 기본정보 바뀜이면 `기본정보 바뀜(장소)`와 품목 줄이 함께(종류당 한 줄), `@inputs:poster`는 포스터 출력 칸만.
4. 표시판·슬라이드: 포스터 대표가 바뀌면 `앞선 산출물 바뀜(포스터)`·reprint, 출력 뒤 꺼짐. 슬라이드 시나리오 바뀜.
5. 참석자 페이지 (b) 전부 + esign·survey 같은 규칙 + 본문을 못 지으면(입력 깨짐) 빈 Changes(예외 없음).
6. (d) changes_all == 화면 응답, `list_artifacts`에 참석자 페이지 카드 항목.
7. 설정 훅: `google_contact`를 바꾸면 `올린 페이지 바뀜(개인정보 고지)`(훅 넣음), 훅 없으면 기본값으로 짓고 예외 없음.

프런트 `frontend/tests/changes.test.mjs`: `REMEDY_LABELS.republish === '다시 올리기'`, `bandButtons`가 republish·reprint를 처리
함수 있을 때만 낸다. `npx tsc -b`로 `PromoStale`·`stale` 필드 제거 확인, 카드가 `cardText`만 쓰는지는
`test_changes_frontend.py`(소스 문자열 시험)에 `PromoModuleCard`·`AttendeeModuleCard`의 `sum.stale`·`view.stale` 부재를 더한다.

### 11-8. 구현 메모 (2026-11-19 백엔드·프런트 단계)

**백엔드** — 새 어댑터 `changes/promo.py`(처방 모두 `reprint`, 설정 훅 `SETTINGS`)·`changes/pages.py`(종류 '올린 페이지',
처방 `republish`, 설정 훅 `PAGE_SETTINGS`). `contracts`에 `Remedy.republish`·`ChangeKind '올린 페이지'`·`RecruitMeta.config_parts`,
`PromoView.changes`(SlidesView는 상속)·`AttendeePageView.changes`. `list_artifacts`가 올린 참석자 페이지를 넣는다(created_at =
published_at, files 없음). 2/3 여유 규칙은 `pages.judged_body`. 설계와 다른 점:
- 시험 파일을 `test_changes_promo.py`·`test_changes_pages.py` 둘로 나눔(빌려 오는 픽스처 이름이 겹침).
- 현수막 `@inputs` 해시(`hash_view`)에서 품목 시안 고정 칸(`variant_source`·`variant_id`)도 뺌 — 빼지 않으면 장면 (c)에
  '문서별 입력 바뀜'이 같이 뜬다. 고정 바꿈은 품목 줄(`내보낸 파일 오래됨(N번 품목)`)이 맡는다. 옛 meta는 옛 해시도 받아 준다.
- 옛 meta 받아 주기의 한계: 옛 meta에서 AI 입력(brief 등)만 바꾸면 '문서별 입력 바뀜'이 한 번 뜬다(다시 출력하면 사라짐).

**프런트** — 띠는 모두 `ChangeBand` 하나, 처방은 그 화면의 실제 처리 함수:

| 화면 | 처방 → 처리 함수 | 막는 조건(`blocked`/`busy`) |
|---|---|---|
| `PosterPage` | reprint → `render(v.inputs.formats, ['png','pdf'])`(저장된 출력 판형) | 입력 저장 안 함·대표 시안 없음·출력 판형 0개 / 작업·저장 중 |
| `BannerPage` | reprint → `renderBannerItems(eventId, {})`(시안 품목 전체, 품목표 탭의 [시안 출력(전체)]와 같은 호출) | 품목표 저장 안 함(품목표 탭이 `onDirtyChange`로 알림)·시안 품목 0개 / 작업 중 |
| `SignagePage` | reprint → `render()` | 저장 안 함(띠는 '저장하고 출력'을 하지 않고 막음)·장 0개·쪽수 초과 / 작업·저장 중 |
| `SlidesPage` | reprint → `render()` | 저장 안 함 / 작업·저장 중 |
| `PageFrame`(모집·전자서명·만족도) | republish → `state.publish()` | 다른 동기 호출 중(`state.busy !== null`) — 접수 상태 단추와 같은 조건 |

- `changeLogic.REMEDY_LABELS.republish = '다시 올리기'`, TS `Remedy`에 `'republish'`.
- 카드: `PromoModuleCard`·`AttendeeModuleCard`는 `cardText(artifacts.map((a) => a.changes))`만 쓴다(화면 응답 우선 경로·`Summary.stale` 삭제).
  참석자 카드의 '화면 응답을 못 읽음' 줄은 `산출물 0개` 대신 `페이지 올림 · 날짜`.
- 포스터 판형 카드 '이전 출력 — 다시 출력하세요' 배지: 고정 시안이 있는 판형도 그 시안 해시(`variants[].sha256`)와 비교한다
  (전에는 고정 판형이면 늘 '지금 판'으로 봤다). 띠의 `내보낸 파일 오래됨(판형)`과 같은 규칙(`format_source_sha`). 띠는 PNG·PDF를
  보고 배지는 PNG만 본다(배지가 PNG 미리보기 위에 붙음).
- 포스터 띠 옆 [판형 탭에서 다시 출력](탭 이동만)은 띠 [다시 출력]이 대신해 지웠다. 참석자 띠의 '참석자는 아직 옛 내용을 봅니다'
  덧붙임 문장도 없어졌다(띠는 항목 문구만 — 9장).
- **지운 것**: 백엔드 `PromoStale`·`PromoView.stale`·`AttendeePageView.stale`(화면 응답에 `stale` 칸 없음), 프런트 `api.PromoStale`·
  `PromoStaleBox`(stage4/common)·`PageStaleBox`(stage5/common)·`.s5-stale` 스타일. `changes/doc.py` 머리말의 '홍보물이 같은 판정을 쓴다'.
- **시험**: `frontend/tests/changes.test.mjs` 처방 다섯 이름표·republish 단추·홍보물 한 단추(+2건). `test_changes_frontend.py`
  `OLD_NAMES`에 `PromoStale`·`PromoStaleBox`·`PageStaleBox`·`s5-stale`, `BANDS`에 홍보물 넷·`PageFrame`, 두 카드가 `cardText(artifacts…)`만
  쓰고 `.stale`이 없음, api.ts `PromoView`·`AttendeePageView`의 `changes` 필수·`stale` 없음·`Remedy`에 republish, 백엔드 모델에
  `stale` 없음·`PromoStale`·`_interim.py`·`StaleInfo.labels` 없음. `test_stage4_frontend_contract`의 `PromoStale` 짝 대조 줄을 지웠다.
- **남은 것**: 실제 화면(앱 띄움)으로는 확인하지 못했다 — 포스터·현수막 띠는 시안(AI)이, 참석자 띠는 웹 앱 올리기가 있어야 뜬다.
  현수막 띠는 바뀐 품목만 고르지 않고 시안 품목 전체를 다시 낸다(11-2, `Changes`에 품목 id 없음).

### 11-9. 검토 보완 (2026-11-19, 반박 검토 3건 · 지적 10개)

- **포스터 일부 출력이 항목을 끄던 구멍**: `store.record_render`는 이번 출력이 입력의 출력 판형(`inputs.formats`)을 PNG·PDF로
  모두 냈을 때만(`store.covers_formats`) 근거를 새로 찍는다. [미리보기 다시 렌더](A4 PNG만)·판형 하나만 출력은 다른 파일이
  옛 사실을 담고 있어 근거를 그대로 둔다 — 항목이 남고, 띠 [다시 출력](저장된 출력 판형 전부 PNG·PDF)이 끈다.
- **판형 문구 덮어쓰기**: 판형의 지금 원고 해시 = 원고 해시 + 그 판형 덮어쓰기(`store.format_sha`, 덮어쓰기가 없으면 원고 해시
  그대로라 옛 출력 기록과 같다). `convert.plan_formats`의 `source_sha256`(→ 출력 기록 `from_sha256`)·`changes.promo.format_source_sha`·
  판형 카드 배지가 같은 값을 쓴다. 배지는 화면 응답 `PromoView.format_sources`(판형 id → 그 해시)를 PNG `from_sha256`과 견준다
  (프런트가 해시를 따로 짓지 않는다). 그래서 덮어쓰기를 바꾸면 `내보낸 파일 오래됨(A4 세로)`·'이전 출력' 배지가 함께 뜬다.
- **현수막 시안 품목 0개**: 시안 품목(`is_draft_kind`)이 하나도 없으면 현수막 판정은 빈 Changes(다시 낼 시안 파일이 없고 처리
  함수도 422로 거절). 시안 품목을 다시 넣으면 그동안의 바뀜이 다시 보인다.
- **참석자 [다시 올리기] 막음**: 화면 응답 `AttendeePageView.publish_gate` = 상태 test·open일 때 공개 관문 목록(publish가 보는
  `module_findings`·`recruit_findings`)의 첫 오류 문구. `PageFrame` 띠가 `blocked.republish`로 막고 title로 보인다. 저장 안 한 고침이
  있으면 '입력을 먼저 저장하세요'로 막는다(각 화면이 `dirty`를 넘김 — 홍보물 띠와 같은 규칙). 항목은 그대로(올린 페이지가 옛 내용).
- **행사 화면 카드**: 고르지 않은 모듈이라도 출력한 홍보물·올린 참석자 페이지가 있으면 '쓰는 모듈' 카드로 보인다
  (`changeLogic.shownOnEvent` — 글 문서의 '산출물 있으면 보임'과 같게). 접힘 안에서는 바뀜이 카드에 나오지 않아 '카드 = 띠'가 깨졌다.
- **낱말**: 모집 [설정] 탭 안내 문장을 띠 문구(`올린 페이지 바뀜(…)`·[다시 올리기])에 맞췄다. `stage4-design.md`·`stage5-design.md`의
  옛 `stale` 칸·'바뀜 — 페이지 다시 올리기' 문구에 이 장을 가리키는 표시를 달았다(설계 기록은 지우지 않음).
- **남긴 한계**(고치지 않음):
  - 옛 meta 받아 주기는 '지금 입력이 옛 방식으로도 그대로일 때'만 통한다. 이번 변경 전에 출력한 포스터에서 AI 입력(headline·brief 등)만
    고치면, 또는 옛 현수막 meta에서 품목 시안 고정만 바꾸면 '문서별 입력 바뀜'이 한 번 뜬다(현수막은 품목 줄과 겹침). 다시 출력하면
    사라지는 한 번짜리 오탐이라 이주(옛 meta에 좁힌 해시 함께 적기)는 하지 않았다.
  - 계산 중복: 현수막 화면 응답은 검사 판(`stale_render_findings`)과 띠(`changes`)가 `stale_items`(품목마다 `build_item`)를 따로 부르고,
    행사 화면 카드 목록도 한 번 더 부른다. 참석자 페이지는 `list_artifacts`·`judge`가 meta를 두 번 읽는다. 기능 오류가 아니라 성능이며
    판정 인터페이스에 미리 계산한 값을 넘기는 길을 내야 해 다음으로 미룬다.

