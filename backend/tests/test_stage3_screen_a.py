"""3단계 화면 갈래 A(명단·가져오기 마법사·당일 출석·개인정보 화면)의 시험.

프런트에는 시험 도구가 없어 두 가지로 본다.
1. 순수 도우미(frontend/src/pages/stage3/rosterUtil.ts)와 api.ts의 명단 도우미를 esbuild로 묶어 node로 돌리고,
   그 결과를 백엔드 계약(Attendee·RosterSave·CheckinRequest)과 화면 저장 규칙(apply_screen_save)에 넣어 본다.
   node·esbuild가 없으면 건너뛴다.
2. 화면 원본 글을 읽어 개인정보 규칙(주소·브라우저 저장소·console에 명단 값을 남기지 않음, 확인 문구,
   삭제 범위 이름표)이 백엔드와 맞는지 대조한다.
값은 모두 지어낸 것(가상NN, example.com)이다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.contracts import Attendee, CheckinRequest, RosterFile, RosterSave
from app.privacy import purge as pg
from app.roster import store as rs
from app.roster.api import apply_checkin

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
S3 = FRONT / "src" / "pages" / "stage3"
ESBUILD = FRONT / "node_modules" / ".bin" / "esbuild"
NODE = shutil.which("node")

A_FILES = ["RosterPage.tsx", "RosterImport.tsx", "RosterCheckin.tsx", "PrivacyPage.tsx", "rosterUtil.ts"]


def _src(name: str) -> str:
    return (S3 / name).read_text(encoding="utf-8")


# ---- node로 도우미 돌리기 -------------------------------------------------------------------

ENTRY = r"""
import * as u from '%(util)s'
import { emptyAttendee, nameplateDefault, consentFor } from '%(api)s'

const mk = (id, name, category = '참석자', precedence = null, attendance = '미정') =>
  ({ ...emptyAttendee(id, name, category), precedence, attendance })

const people = [
  mk('a_1', '가상01', '내빈', 2),
  mk('a_2', '가상02', '발표자', 1),
  mk('a_3', '가상03', '내빈'),
  mk('a_4', '가상04', '참석자'),
  mk('a_5', '가상05', '내빈', null, '불참'),
]
const ids = (l) => l.map((a) => a.id)
const prec = (l) => Object.fromEntries(l.map((a) => [a.id, a.precedence]))

const out = {
  order: ids(u.orderList(people)),
  moved: prec(u.moveInOrder(people, 1, 0)),
  movedSame: u.moveInOrder(people, 0, 0) === people,
  movedOut: u.moveInOrder(people, 0, 9) === people,
  added: prec(u.addToOrder(people, 'a_4')),
  addedTwice: u.addToOrder(u.addToOrder(people, 'a_4'), 'a_4').filter((a) => a.precedence !== null).length,
  removed: prec(u.removeFromOrder(people, 'a_2')),
  guests: prec(u.addGuestsToOrder(people)),
  keepsObject: u.renumber(people, ['a_2', 'a_1'])[0] === people[0],
  tags: u.parseTags(' 오찬, 단상 ,오찬,，만찬,, '),
  blanks: u.blankNameRows([mk('a_1', '가상01'), mk('a_2', '  '), mk('a_3', '')]),
  same: u.sameAttendees(people, people.map((a) => ({ ...a }))),
  differ: u.sameAttendees(people, people.map((a, i) => (i === 0 ? { ...a, position: '팀장' } : a))),
  dups: u.duplicateMappings({ fingerprint: '', sheet: null, header_row: 1, header_rows: 1, default_category: '참석자',
    columns: { '1': 'name', '2': 'phone', '3': 'phone', '4': '버림', '5': '버림' } }),
  consentMapped: u.mapsConsent({ fingerprint: '', sheet: null, header_row: 1, header_rows: 1, default_category: '참석자',
    columns: { '1': 'name', '2': 'consent_parking' } }),
  consentNot: u.mapsConsent({ fingerprint: '', sheet: null, header_row: 1, header_rows: 1, default_category: '참석자',
    columns: { '1': 'name', '2': 'consent_collect' } }),
  sens: [
    u.isSensitiveColumn({ key: 'A', label: '주민등록번호', samples: [], forced_drop: true, value_drop: null }),
    u.isSensitiveColumn({ key: 'B', label: '식별', samples: [], forced_drop: false, value_drop: '계좌번호 형태' }),
    u.isSensitiveColumn({ key: 'C', label: '성명', samples: [], forced_drop: false, value_drop: null }),
    u.sensitiveReason({ key: 'B', label: '식별', samples: [], forced_drop: false, value_drop: '계좌번호 형태' }),
  ],
  date: [u.formatDate('2026-12-04'), u.formatDate(null), u.formatDate('2026-12-04T10:00:00')],
  bytes: [u.formatBytes(10), u.formatBytes(2048), u.formatBytes(3 * 1024 * 1024)],
  today: u.todayIso(),
  labels: u.ATTENDEE_FIELD_LABELS,
  plate: [nameplateDefault(mk('x', '가', '내빈')), nameplateDefault(mk('x', '가', '참석자')),
          nameplateDefault({ ...mk('x', '가', '참석자'), nameplate: true })],
  consent: consentFor({ consent: { 연락: '미동의' } }, '주차업체'),
  onsite: { ...emptyAttendee('a_onsite1', '가상11', '참석자'), affiliation: '가상기관', checked_in: true },
  draft: u.moveInOrder(people, 1, 0),
}
console.log(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def js(tmp_path_factory):
    if not NODE or not ESBUILD.exists():
        pytest.skip("node 또는 frontend/node_modules의 esbuild가 없습니다")
    d = tmp_path_factory.mktemp("screen_a")
    entry = d / "entry.mjs"
    entry.write_text(ENTRY % {"util": (S3 / "rosterUtil.ts").as_posix(), "api": (FRONT / "src" / "api.ts").as_posix()},
                     encoding="utf-8")
    bundle = d / "bundle.mjs"
    subprocess.run([str(ESBUILD), str(entry), "--bundle", "--format=esm", "--platform=node", "--log-level=error",
                    f"--outfile={bundle}"], check=True, cwd=FRONT, timeout=60)
    r = subprocess.run([NODE, str(bundle)], check=True, capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout)


def test_order_list_sorted_by_precedence(js):
    assert js["order"] == ["a_2", "a_1"]


def test_move_in_order_renumbers_from_one(js):
    # 순서 목록 [a_2, a_1]에서 1번 자리(a_1)를 0번으로 → a_1이 1번
    assert js["moved"] == {"a_1": 1, "a_2": 2, "a_3": None, "a_4": None, "a_5": None}
    assert js["movedSame"] is True and js["movedOut"] is True


def test_add_remove_order(js):
    assert js["added"]["a_4"] == 3 and js["added"]["a_2"] == 1
    assert js["addedTwice"] == 3
    assert js["removed"] == {"a_1": 1, "a_2": None, "a_3": None, "a_4": None, "a_5": None}


def test_add_guests_skips_absent_and_attendees(js):
    # 순서 없는 내빈·발표자만, 불참(a_5)·참석자(a_4)는 빼고 끝에 붙인다
    assert js["guests"] == {"a_1": 2, "a_2": 1, "a_3": 3, "a_4": None, "a_5": None}


def test_renumber_keeps_unchanged_objects(js):
    assert js["keepsObject"] is True


def test_parse_tags_and_blank_rows(js):
    assert js["tags"] == ["오찬", "단상", "만찬"]
    assert js["blanks"] == [2, 3]


def test_dirty_detection(js):
    assert js["same"] is True and js["differ"] is False


def test_mapping_helpers(js):
    assert js["dups"] == [["phone", ["2", "3"]]]
    assert js["consentMapped"] is True and js["consentNot"] is False
    assert js["sens"] == [True, True, False, "계좌번호 형태로 보임"]


def test_format_helpers(js):
    assert js["date"] == ["2026. 12. 4.", "", "2026. 12. 4."]
    assert js["bytes"] == ["10 B", "2.0 KB", "3.0 MB"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", js["today"])


def test_field_labels_cover_editable_fields(js):
    # 화면의 '고친 칸'·충돌 표시가 모든 편집 필드를 한국어로 보인다
    missing = [f for f in (*rs.EDITABLE_FIELDS, "guest_no") if f not in js["labels"]]
    assert not missing


def test_nameplate_and_consent_defaults(js):
    assert js["plate"] == [True, False, True]
    assert js["consent"] == "모름"


def test_onsite_payload_is_valid_checkin_request(js):
    """[출석 반영]이 보내는 현장 추가자(emptyAttendee 기반)가 백엔드 CheckinRequest로 읽히고, 새 id·출석으로 들어간다."""
    req = CheckinRequest.model_validate({"base_revision": 0, "checked_in": {"a_aaaaaaaaaaaa": False},
                                         "onsite": [js["onsite"]]})
    cur = RosterFile(attendees=[Attendee(id="a_aaaaaaaaaaaa", name="가상01")])
    out = apply_checkin(cur, req)
    assert [a.name for a in out.attendees] == ["가상01", "가상11"]
    assert out.attendees[0].checked_in is False
    added = out.attendees[1]
    assert added.checked_in is True and added.attendance == "미정" and added.id != "a_onsite1"
    assert added.affiliation == "가상기관"
    assert any(s.id in added.sources for s in out.sources)


def test_reordered_draft_saves_as_edited_precedence(js):
    """끌어 놓아 바꾼 초안을 그대로 PUT하면 순서가 저장되고 precedence가 '고친 칸'에 든다."""
    base = [Attendee.model_validate({**a, "precedence": p})
            for a, p in zip(js["draft"], [2, 1, None, None, None])]
    cur = RosterFile(attendees=base)
    body = RosterSave.model_validate({"base_revision": 0, "attendees": js["draft"]})
    out = rs.apply_screen_save(cur, body.attendees, b"x" * 32, now=datetime(2026, 11, 16, tzinfo=timezone.utc))
    got = {a.id: (a.precedence, "precedence" in a.edited) for a in out.attendees}
    assert got["a_1"] == (1, True) and got["a_2"] == (2, True)
    assert got["a_3"] == (None, False)
    assert not out.removed


def test_removed_row_becomes_tombstone_without_values(js):
    """[명단에서 지우기] 뒤 저장: 초안에서 뺀 사람은 값 없는 묘비만 남는다."""
    people = [Attendee.model_validate(a) for a in js["draft"]]
    cur = RosterFile(attendees=people)
    keep = [a for a in people if a.id != "a_3"]
    out = rs.apply_screen_save(cur, keep, b"x" * 32)
    assert [a.id for a in out.attendees] == [a.id for a in keep]
    assert len(out.removed) == 1
    assert "가상03" not in out.removed[0].model_dump_json()


# ---- 원본 대조: 개인정보 규칙 ---------------------------------------------------------------

@pytest.mark.parametrize("name", A_FILES)
def test_no_browser_storage_or_console(name):
    src = re.sub(r"^\s*//.*$", "", _src(name), flags=re.M)   # 머리 주석의 설명 글은 빼고 본다
    for bad in ("localStorage", "sessionStorage", "indexedDB", "console."):
        assert bad not in src, f"{name}에 {bad}"


def test_selected_ids_go_by_router_state_not_url():
    src = _src("RosterPage.tsx")
    assert re.search(r"navigate\(`/events/\$\{encodeURIComponent\(id\)\}/notice`, \{ state: \{ attendeeIds: selected \} \}\)",
                     src)
    assert "?ids=" not in src and "searchParams" not in src


def test_purge_needs_exact_confirm_phrase():
    src = _src("PrivacyPage.tsx")
    assert "confirm === view.confirm_phrase" in src
    assert re.search(r'className="danger" disabled=\{busy \|\| !ok\}', src)
    # 화면이 고르는 차량번호·연락처 범위가 백엔드와 같다
    m = re.search(r"const CONTACT_SCOPES = \[([^\]]*)\]", src)
    assert m and re.findall(r"'([^']+)'", m.group(1)) == pg.CONTACT_SCOPES


def test_privacy_short_labels_cover_all_scopes():
    src = _src("PrivacyPage.tsx")
    block = src[src.index("const SHORT_LABELS"):]
    block = block[: block.index("}")]
    keys = re.findall(r"'([^']+)':", block)
    # 5단계: 구글 쪽 원본(remote:webapp)은 삭제 기록에만 나온다(ALL_SCOPES 밖, docs/stage5-design.md 2-9)
    assert sorted(keys) == sorted(pg.ALL_SCOPES + pg.EXTRA_SCOPES + [pg.SCOPE_REMOTE])
    assert pg.CONFIRM_PHRASE not in src   # 확인 문구는 서버 값(confirm_phrase)을 보인다 — 화면에 박아 두지 않음


def test_import_wizard_hides_sensitive_samples_and_cleans_up():
    src = _src("RosterImport.tsx")
    assert "locked ? <span className=\"muted\">(가림)</span>" in src   # 민감 열 앞 5행 값은 보이지 않음
    assert "cancelRosterImport" in src and "pending.current" in src  # 떠나면 원본 사본 지움
    assert "'명단'" in src  # 충돌 기본은 명단 값 유지


def test_checkin_scan_is_local_only():
    src = _src("RosterCheckin.tsx")
    assert "URL.createObjectURL" in src and "revokeObjectURL" in src
    assert "postSigninEvidence" not in src and "FormData" not in src
