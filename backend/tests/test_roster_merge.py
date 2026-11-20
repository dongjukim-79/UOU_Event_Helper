"""명단 병합·화면 저장·묘비·동의·검사·바뀜·시나리오 연결(docs/stage3-design.md 2-3~2-8, 6-1, 9장).

값은 모두 지어낸 것이다(가상NN, 010-0000-xxxx, example.com).
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.contracts import (Attendee, ColumnMapping, PrivateNames, RosterFile,
                           RosterImportCommit, ScenarioInputs)
from app.events.schema import Event
from app.roster import checks as rchecks
from app.roster import hashing
from app.roster import importer
from app.roster import store as rs
from app.roster.scenario import link

FIX = Path(__file__).parent / "fixtures" / "roster"
SALT = b"s" * 32
NOW = datetime(2026, 11, 16, 9, 0, tzinfo=timezone.utc)


def _parsed(name="googleform.xlsx", mapping=None) -> importer.Parsed:
    f = FIX / name
    return importer.parse(f.read_bytes(), f.suffix, mapping, None)


def _commit(roster: RosterFile, parsed: importer.Parsed, **kw) -> RosterFile:
    req = RosterImportCommit(mapping=parsed.mapping, base_revision=roster.revision, **kw)
    return importer.commit(roster, parsed, SALT, req, now=NOW)


def _rows(**people) -> importer.Parsed:
    """간단한 Parsed(행 직접) — 키 순서 시험용."""
    rows = []
    for i, (name, vals) in enumerate(people.items(), start=2):
        rows.append(importer.Row(row=i, values={"name": name, **vals}, rows=[i]))
    fake_wb = importer.reader.Workbook(kind="csv", sheets=["표"], grids={"표": []})
    m = ColumnMapping(fingerprint="x", columns={"1": "name", "2": "phone", "3": "email", "4": "affiliation",
                                                "5": "position", "6": "category"})
    return importer.Parsed(workbook=fake_wb, sheet="표", columns=[], mapping=m, rows=rows, skipped=[],
                           duplicate_groups=0, same_name_rows=[], dropped_labels=[])


def by_name(r: RosterFile, name: str) -> Attendee:
    return next(a for a in r.attendees if a.name == name)


# ---- 첫 가져오기 ---------------------------------------------------------------------

def test_first_import_unconsented_values_not_stored():
    r = _commit(RosterFile(), _parsed())
    assert len(r.attendees) == 8 and len(r.sources) == 1
    a5 = by_name(r, "가상05")                       # 연락 미동의 → 전화·이메일 저장 안 함
    assert a5.phone == "" and a5.email == "" and a5.consent_for("연락") == "미동의"
    assert a5.car_plate == "1가1111"
    a2 = by_name(r, "가상02")                       # 주차업체 미동의 → 차량번호 저장 안 함
    assert a2.car_plate == "" and a2.phone == "010-0000-0002"
    src = r.sources[0]
    assert src.file_kind == "xlsx" and src.added == 8 and src.retain_basis == ""
    assert "googleform" not in src.model_dump_json()                  # 파일 이름 없음
    assert "phone" in src.fields_used and "timestamp" in src.fields_used
    # 다른 근거를 적으면 남기고 근거를 기록
    with pytest.raises(ValueError, match="근거"):
        _commit(RosterFile(), _parsed(), keep_unconsented=True)
    kept = _commit(RosterFile(), _parsed(), keep_unconsented=True, retain_basis="소관 업무(가상 근거)")
    assert by_name(kept, "가상05").phone == "010-0000-0005"
    assert kept.sources[0].retain_basis == "소관 업무(가상 근거)"


def test_dropped_columns_never_saved():
    p = _parsed("sensitive.xlsx")
    r = _commit(RosterFile(), p)
    dump = r.model_dump_json()
    for bad in ("900101-1234567", "123-456-789012", "12345708"):
        assert bad not in dump
    assert set(r.sources[0].columns_dropped) >= {"식별번호", "ID"}


def test_default_category_new_rows_only_and_intro_group_prefill():
    p = _parsed()
    p.mapping = p.mapping.model_copy(update={"default_category": "내빈"})
    r = _commit(RosterFile(), p)
    assert {a.category for a in r.attendees} == {"내빈"}
    assert by_name(r, "가상02").intro_group == "본교"                 # 소속 '울산대학교 …'
    assert by_name(r, "가상01").intro_group == "외부"
    # 같은 파일을 기본 '참석자'로 다시 가져와도 기존 구분을 덮지 않는다
    p2 = _parsed()
    r2 = _commit(r, p2)
    assert {a.category for a in r2.attendees} == {"내빈"} and len(r2.attendees) == 8


# ---- 다시 가져오기 -------------------------------------------------------------------

def test_reimport_matches_by_source_key_and_keeps_ids():
    r = _commit(RosterFile(), _parsed())
    ids = {a.name: a.id for a in r.attendees}
    merged, plan = importer.merge(r, _parsed(), SALT, importer.MergeOptions(), source_id="s_2")
    assert plan.added == 0 and plan.unchanged == 8 and plan.conflicts == []
    assert {a.name: a.id for a in merged.attendees} == ids
    assert all(len(a.source_keys) == 2 for a in merged.attendees)


def test_key_order_phone_email_affiliation():
    base = RosterFile(attendees=[
        Attendee(id="a_p", name="가상01", phone="010-0000-0001"),
        Attendee(id="a_e", name="가상02", email="user02@example.com"),
        Attendee(id="a_o", name="가상03", affiliation="가상기관"),
        Attendee(id="a_n", name="가상04", affiliation="다른기관"),
    ])
    p = _rows(가상01={"phone": "01000000001", "position": "교수"},
              가상02={"email": "user02@example.com", "position": "팀장"},
              가상03={"affiliation": "가상기관", "position": "연구원"},
              가상04={"affiliation": "또다른기관"})
    merged, plan = importer.merge(base, p, SALT, importer.MergeOptions(), source_id="s_1")
    assert plan.updated == 3 and plan.added == 1 and plan.missing_in_file == 1
    got = {a.id: a.position for a in merged.attendees}
    assert got["a_p"] == "교수" and got["a_e"] == "팀장" and got["a_o"] == "연구원"
    assert len(merged.attendees) == 5                 # 가상04는 소속이 달라 새 사람(동명이인)
    assert "a_n" in got                               # 파일에 없는 행은 지우지 않는다


def test_edited_field_kept_when_file_unchanged_conflict_when_file_changed():
    r = _commit(RosterFile(), _parsed())
    a1 = by_name(r, "가상01")
    # 화면에서 직위를 고침
    screen = [a.model_copy(update={"position": "가상 직위"}) if a.id == a1.id else a for a in r.attendees]
    r = rs.apply_screen_save(r, screen, SALT, NOW)
    assert "position" in by_name(r, "가상01").edited
    # 같은 파일 다시: 파일 값은 그대로 → 충돌 없이 화면 값 유지
    merged, plan = importer.merge(r, _parsed(), SALT, importer.MergeOptions(), source_id="s_2")
    assert plan.conflicts == [] and by_name(merged, "가상01").position == "가상 직위"
    # 파일 값이 새로 바뀜 → 충돌
    p = _parsed()
    next(x for x in p.rows if x.values["name"] == "가상01").values["position"] = "센터장"
    merged, plan = importer.merge(r, p, SALT, importer.MergeOptions(), source_id="s_3")
    assert plan.conflicts == [(a1.id, "position")]
    assert by_name(merged, "가상01").position == "가상 직위"            # 고르기 전에는 명단 값
    # 사용자가 '파일'을 고름
    p = _parsed()
    next(x for x in p.rows if x.values["name"] == "가상01").values["position"] = "센터장"
    merged, plan = importer.merge(r, p, SALT, importer.MergeOptions(conflict_choice={f"{a1.id}:position": "파일"}),
                                  source_id="s_4")
    a = by_name(merged, "가상01")
    assert a.position == "센터장" and "position" not in a.edited and plan.conflicts == []


def test_column_category_change_counted():
    base = RosterFile(attendees=[Attendee(id="a_1", name="가상01", phone="010-0000-0001", category="참석자")])
    p = _rows(가상01={"phone": "010-0000-0001", "category": "내빈"})
    merged, plan = importer.merge(base, p, SALT, importer.MergeOptions(), source_id="s_1")
    assert plan.category_changed == 1 and merged.attendees[0].category == "내빈"


def test_withdrawn_consent_clears_existing_values():
    r = _commit(RosterFile(), _parsed())
    assert by_name(r, "가상04").car_plate == "12가3456"
    p = _parsed()
    next(x for x in p.rows if x.values["name"] == "가상04").consent["주차업체"] = "미동의"
    merged, _ = importer.merge(r, p, SALT, importer.MergeOptions(), source_id="s_2")
    assert by_name(merged, "가상04").car_plate == ""


# ---- 화면 저장·묘비 ------------------------------------------------------------------

def test_screen_save_new_manual_row_and_tombstone():
    r = _commit(RosterFile(), _parsed())
    gone = by_name(r, "가상07")
    screen = [a for a in r.attendees if a.id != gone.id]
    screen.append(Attendee(id="", name="가 상 99", phone="01000000099", car_plate="서울 1가 1111"))
    r2 = rs.apply_screen_save(r, screen, SALT, NOW)
    new = by_name(r2, "가상99")
    assert new.id.startswith("a_") and new.phone == "010-0000-0099" and new.car_plate == "1가1111"
    assert next(s for s in r2.sources if s.id == new.sources[0]).file_kind == "manual"
    assert len(r2.removed) == 1
    stone = r2.removed[0]
    dump = stone.model_dump_json()
    assert "가상07" not in dump and "0007" not in dump                 # 값 없는 묘비
    # 다시 가져오면 기본 제외(행 번호만), 되살리기 고르면 들어온다
    merged, plan = importer.merge(r2, _parsed(), SALT, importer.MergeOptions(), source_id="s_2")
    assert plan.removed_again == [8] and "가상07" not in {a.name for a in merged.attendees}
    restored = _commit(r2, _parsed(), restore_rows=[8])
    assert "가상07" in {a.name for a in restored.attendees} and restored.removed == []


def test_screen_save_server_fields_kept_and_guest_no_only_unlink():
    r = _commit(RosterFile(), _parsed())
    a = r.attendees[0].model_copy(update={"guest_no": 3})
    r = r.model_copy(update={"attendees": [a, *r.attendees[1:]]})
    forged = a.model_copy(update={"source_values": {}, "edited": [], "guest_no": 9, "affiliation": "고친 기관"})
    r2 = rs.apply_screen_save(r, [forged, *r.attendees[1:]], SALT, NOW)
    got = r2.attendees[0]
    assert got.source_values == a.source_values and got.guest_no == 3 and got.edited == ["affiliation"]
    r3 = rs.apply_screen_save(r2, [got.model_copy(update={"guest_no": None}), *r2.attendees[1:]], SALT, NOW)
    assert r3.attendees[0].guest_no is None


def test_screen_save_rejects_blank_name_and_duplicate_ids():
    r = _commit(RosterFile(), _parsed())
    with pytest.raises(rs.RosterInvalid):
        rs.apply_screen_save(r, [r.attendees[0].model_copy(update={"name": " "})], SALT, NOW)
    with pytest.raises(rs.RosterInvalid):
        rs.apply_screen_save(r, [r.attendees[0], r.attendees[0]], SALT, NOW)


def test_revision_cas(tmp_path):
    folder = tmp_path / "ev"
    r = rs.write("e_1", folder, RosterFile(attendees=[Attendee(id="a_1", name="가상01")]), 0)
    assert r.revision == 1 and rs.read(folder).revision == 1
    with pytest.raises(rs.RosterConflict):
        rs.write("e_1", folder, r, 0)
    with pytest.raises(rs.RosterConflict):
        rs.save_screen("e_1", folder, 0, r.attendees)
    assert rs.read_salt(folder) is not None and len(rs.read_salt(folder)) == 32


def test_corrupt_roster_raises(tmp_path):
    from app import privacy
    p = privacy.roster_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text("{깨짐", encoding="utf-8")
    with pytest.raises(rs.RosterInvalid):
        rs.read_optional(tmp_path)


def test_shared_folder_hint():
    assert rs.looks_shared(Path("/Users/x/Library/CloudStorage/OneDrive-가상/행사"))
    assert rs.looks_shared(Path("/Volumes/nas/행사"))
    assert not rs.looks_shared(Path("/Users/x/Documents/행사"))


# ---- 검사(6-1) -------------------------------------------------------------------------

def _event(capacity=None) -> Event:
    return Event.model_validate({"id": "e_1", "title": "가상 행사", "kind": "공유회",
                                 "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T17:00:00+09:00",
                                 "venue": {"name": "가상관", "kind": "강의실"},
                                 "audience": {"capacity": capacity},
                                 "created_at": "2026-11-01T09:00:00+09:00", "updated_at": "2026-11-01T09:00:00+09:00"})


def test_checks_roster_rules():
    people = [
        Attendee(id="a1", name="가상01", phone="010-0000-0001", email="bad-mail", car_plate="12-3456"),
        Attendee(id="a2", name="가상01", phone="010-0000-0001"),                                   # 중복 후보
        Attendee(id="a3", name="가상03", affiliation="가", phone="010-0000-0003"),
        Attendee(id="a4", name="가상03", affiliation="나", phone="010-0000-0004"),                 # 동명이인
        Attendee(id="a5", name="가상05", category="내빈", affiliation="가상기관"),                  # 직위 빔
        Attendee(id="a6", name="가상06", phone="010-0000-0006", consent={"연락": "미동의"}),        # 동의
        Attendee(id="a7", name="가상07", note="900101-1234567"),                                   # 민감 형태(오류)
        Attendee(id="a8", name="가상08", car_plate="12가3456", position="가상직"),
        Attendee(id="a9", name="가상09", car_plate="12가3456", position="교수"),                   # 차량 중복
    ]
    found = rchecks.check_roster(RosterFile(attendees=people), _event(capacity=5), {"교수"})
    kinds = [(f.level, f.kind, f.line) for f in found]
    assert ("주의", "명단 형식", 1) in kinds
    assert ("주의", "중복 후보", 1) in kinds and ("주의", "중복 후보", 8) in kinds
    assert ("주의", "동명이인", 3) in kinds
    assert not any(k == "동명이인" and line == 1 for _, k, line in kinds)   # 중복 후보로 이미 알림
    assert ("주의", "명단 빈칸", 5) in kinds
    assert ("주의", "동의", 6) in kinds
    assert ("오류", "명단 형식", 7) in kinds
    assert ("주의", "정원", None) in kinds
    assert ("주의", "비정형 직위", 8) in kinds and not any(line == 9 and k == "비정형 직위" for _, k, line in kinds)
    for f in found:                                                      # 문구에 값이 없다
        for v in ("가상0", "010-0000", "12가3456", "900101", "bad-mail"):
            assert v not in f.message, f.message


def test_checks_positions_empty_disables_and_retain_basis_silences_consent(tmp_path):
    people = [Attendee(id="a1", name="가상01", position="아무 직위", phone="010-0000-0001",
                       consent={"연락": "미동의"}, sources=["s_k"])]
    from app.contracts import RosterSource
    src = RosterSource(id="s_k", file_kind="csv", imported_at=NOW, retain_basis="소관 업무")
    found = rchecks.check_roster(RosterFile(attendees=people, sources=[src]), None, rchecks.load_positions(tmp_path))
    assert found == []
    (tmp_path / "positions.json").write_text('[{"label": "총장", "aliases": ["대학 총장"], "rank": 1}]', encoding="utf-8")
    assert rchecks.load_positions(tmp_path) == {"총장", "대학총장"}


# ---- @roster 해시(2-6) — 판정 문구는 test_changes.py -----------------------------------------

def test_roster_hash_uses_salt(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    roster = RosterFile(attendees=[Attendee(id="a_1", name="가상01", position="교수")])
    rs.write("e_a", a, roster, 0)
    rs.write("e_b", b, roster, 0)
    assert hashing.module_hashes(a, "nameplate") != hashing.module_hashes(b, "nameplate")


def test_roster_hash_matches_printing_formula(tmp_path):
    """인쇄 갈래가 meta에 적는 값과 같은 식이어야 바뀜 판정이 맞는다."""
    from app.printing import rosterdata as rd
    r = rs.write("e_1", tmp_path, _commit(RosterFile(), _parsed()), 0)
    salt = rd.salt(tmp_path)
    assert salt == rs.read_salt(tmp_path)
    want = rd.roster_hash(salt, r.attendees, hashing.fields_for("nameplate"))
    assert hashing.module_hashes(tmp_path, "nameplate")["@roster"] == want


# ---- 시나리오 내빈 연결(2-7) ----------------------------------------------------------

def test_link_scenario_groups_ranks_and_keeps_numbers_and_roles():
    people = [
        Attendee(id="a_1", name="가상01", category="내빈", affiliation="울산대학교", position="총장", precedence=1),
        Attendee(id="a_2", name="가상02", category="내빈", affiliation="가상시청", position="시장", precedence=2),
        Attendee(id="a_3", name="가상03", category="내빈", affiliation="가상도청", position="국장", precedence=3),
        Attendee(id="a_4", name="가상04", category="발표자", affiliation="가상연구소", position="박사"),
        Attendee(id="a_5", name="가상05", category="내빈", attendance="불참"),
        Attendee(id="a_6", name="가상06", category="참석자"),
    ]
    res = link(RosterFile(attendees=people), ScenarioInputs(), PrivateNames(mc="가상사회"))
    guests = {g.no: g for g in res.inputs.guests}
    nos = {a.id: a.guest_no for a in res.roster.attendees}
    assert nos["a_5"] is None and nos["a_6"] is None
    assert sorted(guests) == [1, 2, 3, 4]
    assert guests[nos["a_1"]].group == "본교" and guests[nos["a_2"]].group == "외부"
    assert guests[nos["a_2"]].rank > guests[nos["a_3"]].rank           # 높을수록 먼저
    assert guests[nos["a_4"]].group == "발표자"
    assert res.names.guests[nos["a_2"]] == "가상02" and res.names.mc == "가상사회"
    assert "가상02" not in res.inputs.model_dump_json()                 # 시나리오 입력에는 이름이 없다
    # role을 정한 뒤 명단을 바꿔 다시 보냄 → 번호 유지·role 보존, 새 사람만 새 번호
    inputs = res.inputs.model_copy(deep=True)
    for g in inputs.guests:
        if g.no == nos["a_2"]:
            g.role = "축사"
    roster = res.roster.model_copy(deep=True)
    roster.attendees = [a for a in roster.attendees if a.id != "a_3"]
    roster.attendees.append(Attendee(id="a_7", name="가상07", category="내빈", affiliation="가상구청", position="구청장",
                                     precedence=1))
    res2 = link(roster, inputs, res.names)
    g2 = {g.no: g for g in res2.inputs.guests}
    nos2 = {a.id: a.guest_no for a in res2.roster.attendees}
    assert nos2["a_2"] == nos["a_2"] and g2[nos["a_2"]].role == "축사"
    assert nos2["a_7"] == 5 and res2.new_numbers == [5]
    assert nos["a_3"] in g2 and res2.not_in_roster == [nos["a_3"]]      # 빠진 내빈의 번호는 지우지 않는다


def test_thousand_rows_import_and_reimport_fast():
    """명단 가져오기는 작업이 아니라 요청 안에서 끝난다(7-4) — 1,000행 읽기·병합·다시 병합이 2초 안."""
    import time as _t
    lines = ["성명,소속,휴대전화,이메일"]
    for i in range(1000):
        lines.append(f"가상{i:04d},가상기관{i % 7},010-0000-{i:04d},user{i:04d}@example.com")
    raw = ("\n".join(lines)).encode("utf-8")
    t0 = _t.perf_counter()
    p = importer.parse(raw, ".csv", None, None)
    r = _commit(RosterFile(), p)
    merged, plan = importer.merge(r, importer.parse(raw, ".csv", None, None), SALT, importer.MergeOptions(),
                                  source_id="s_2")
    assert len(r.attendees) == 1000 and plan.unchanged == 1000
    assert _t.perf_counter() - t0 < 2.0
