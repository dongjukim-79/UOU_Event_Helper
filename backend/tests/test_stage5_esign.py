"""5단계 전자서명부(esign) 시험 — docs/stage5-design.md 3-2·6-3·2-9, 질문 7·12·14·15·16·17·18, R16·R18·R19.

값은 모두 지어낸 것이다(이름 '가상NN', 소속 '가상기관N', 주소 example.com). 서명 이미지는 코드로 만든 합성 PNG다.
웹 앱은 가짜 클라이언트(쪽 단위 export·purge)로 대신하고, 관리 열쇠는 가짜 keyring에만 둔다.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import struct
import subprocess
import zipfile
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import keyring
import pytest
from keyring.backend import KeyringBackend

from app import privacy
from app import settings as settings_mod
from app.attendee import config as page_config
from app.attendee import esign, validate
from app.attendee.webapp import ExportPage, PurgeResult
from app.contracts import (
    AckRecord, AttendeePageSettings, Attendee, CheckinRequest, EsignEvidence, EsignInputs, EsignPrint, EvidenceAck,
    RecruitPageInputs, RosterFile, Settings, SigninInputs,
)
from app.events.schema import Event
from app.jobs.api import manager_for
from app.main import HEADER, create_app
from app.printing import rosterdata, signin
from app.printing.fonts import FontChoice
from app.privacy import purge as pg
from app.privacy import retention
from print_support import EVENT, sample_people

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 16, tzinfo=timezone.utc)
TOKEN = "test-token-0123456789"
BASE = "http://127.0.0.1:8765"
PAGE_ID = "pabc123def"
WEBAPP = "https://script.google.com/macros/s/AKfycbExample0123456789abcdef/exec"


def ev() -> Event:
    return Event.model_validate({**EVENT, "id": "e_test0001", "created_at": NOW, "updated_at": NOW})


def aid(i: int) -> str:
    return f"a_{i:012x}"          # REF_RE(a_ + 16진 12자) — 개인 링크 r에 쓸 수 있는 명단 id


def person(i: int, **kw) -> Attendee:
    base = dict(id=aid(i), name=f"가상{i:02d}", affiliation=f"가상기관{i}", position="교수", attendance="참석")
    base.update(kw)
    return Attendee(**base)


def roster(people: list[Attendee], revision: int = 1) -> RosterFile:
    return RosterFile(revision=revision, attendees=people, updated_at=NOW)


def png(w: int = 120, h: int = 60, seed: int = 0, extra: bytes = b"") -> bytes:
    """합성 서명 PNG(RGBA, 필터 0). seed로 픽셀을 바꿔 해시를 다르게 한다. extra는 IEND 앞에 끼울 청크."""
    def chunk(t: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(((x + y + seed) % 7 == 0) * 255 for x in range(w * 4)) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + extra + chunk(b"IEND", b""))


def data_url(b: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(b).decode()


def rid(i: int) -> str:
    return f"R{i:021d}"


def at(h: int, m: int, s: int = 0) -> str:
    return datetime(2026, 12, 4, h, m, s, tzinfo=KST).isoformat()


def row(i: int, name: str, *, aff: str = "", access: str = "shared", ref: str = "", root: int | None = None,
        sup: int | None = None, when: str | None = None, test: bool = False, sig: bytes | None = None,
        position: str = "") -> list:
    values = {
        "rid": rid(i), "seq": str(i), "root": rid(root if root is not None else i), "sid": f"sid{i}",
        "at": when or at(14, i % 60), "test": "1" if test else "0", "supersedes": rid(sup) if sup else "",
        "access": access, "ref": ref, "link_v": "1" if ref else "", "dedupe": "d" * 16, "name": name,
        "affiliation": aff, "position": position, "sig_png": data_url(sig if sig is not None else png(seed=i)),
        "sig_len": "1", "consent_abroad": "1", "age14": "1", "consent_version": "abcd1234",
    }
    return [values[c] for c in validate.SIGN_V1]


def page(rows: list[list], next_seq: int | None = None) -> ExportPage:
    return ExportPage(ok=True, schema_version=1, columns=list(validate.SIGN_V1), rows=rows,
                      next_seq=next_seq if next_seq is not None else max([int(r[1]) for r in rows] or [0]))


def window(e: Event | None = None):
    return page_config.window("esign", e or ev(), EsignInputs())


def vpage(rows: list[list], **kw):
    return validate.validate_export(page(rows, **kw), "sign", window=window())


def base_people() -> list[Attendee]:
    return [
        person(1, affiliation="가상대학교 가상학과"),
        person(2),
        person(3, name="가상03", affiliation="가상기관C"),
        person(4, name="가상03", affiliation="가상기관D"),     # 동명이인
        person(5, attendance="불참"),
        person(6),
    ]


def recs_by_rid(folder: Path) -> dict:
    return {r.rid: r for r in esign.load_records(folder).records}


# =============================================================================
# 대조(3-2 '명단 대조', 질문 15)
# =============================================================================


def test_norm_name_drops_spaces_and_middle_dots():
    assert esign.norm_name(" 가 상·01 ") == esign.norm_name("가상01") == esign.norm_name("가상ㆍ01")
    assert esign.norm_name("Alex  Example") == esign.norm_name("alexexample")
    assert esign.affiliation_differs("가상학과", "가상대학교 가상학과")
    assert not esign.affiliation_differs("", "가상대학교")           # 입력이 비면 '다름' 아님


def test_import_matches_stores_png_and_skips_test_rows(tmp_path):
    folder = tmp_path
    r = roster(base_people())
    sig1 = png(seed=101)
    pages = [vpage([
        row(1, "가 상01", aff="가상학과", sig=sig1),                      # 이름 유일 → 일치(소속 다름 표시만)
        row(2, "아무이름", access="personal", ref=aid(2)),                 # 개인 링크 → r로 일치
        row(3, "가상03", aff="가상기관C"),                                  # 동명이인 → 소속으로 가름
        row(4, "가상03", aff="모르는곳"),                                   # 못 가름 → 확인 필요
        row(5, "외부99", aff="가상외부"),                                   # 명단 외
        row(6, "가상06", test=True),                                        # 시험 행 → 기록하지 않음
        row(7, "가상06", when=at(18, 10)),                                  # 시간 창(17:30까지) 밖 → 확인 필요
    ])]
    out = esign.import_pages(folder, pages, r, page_id=PAGE_ID, window=window())
    assert (out.added, out.test_rows) == (6, 1)
    assert sorted(out.done_rids) == sorted(rid(i) for i in range(1, 8))
    got = recs_by_rid(folder)
    assert rid(6) not in got
    assert (got[rid(1)].match, got[rid(1)].attendee_id, got[rid(1)].affiliation_differs) == ("matched", aid(1), True)
    assert (got[rid(2)].match, got[rid(2)].attendee_id) == ("matched", aid(2))
    assert (got[rid(3)].match, got[rid(3)].attendee_id) == ("matched", aid(3))
    assert (got[rid(4)].match, got[rid(4)].attendee_id) == ("check", None)
    assert (got[rid(5)].match, got[rid(5)].attendee_id) == ("offlist", None)
    assert (got[rid(7)].match, got[rid(7)].attendee_id) == ("check", aid(6))   # 후보는 남김
    # 입력 원문을 그대로 남긴다(명단 값 아님)
    assert got[rid(1)].name == "가 상01" and got[rid(1)].affiliation == "가상학과"
    # 서명 PNG: private/esign/sig_<rid>.png, 허용 청크뿐이면 바이트 그대로(재인코딩 없음, 질문 14)
    p = privacy.esign_sig_path(folder, rid(1))
    assert p.read_bytes() == sig1 and got[rid(1)].png_sha256 == hashlib.sha256(sig1).hexdigest()
    assert p.parent == folder / "private" / "esign"
    assert esign.load_records(folder).last_seq == 7 and esign.load_records(folder).page_id == PAGE_ID


def test_aux_chunks_are_dropped_not_reencoded(tmp_path):
    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)
    with_gama = png(seed=3, extra=chunk(b"gAMA", struct.pack(">I", 45455)))
    esign.import_pages(tmp_path, [vpage([row(1, "가상01", sig=with_gama)])], roster(base_people()), page_id=PAGE_ID)
    saved = privacy.esign_sig_path(tmp_path, rid(1)).read_bytes()
    assert b"gAMA" not in saved and saved == png(seed=3)          # 보조 청크만 떼고 IDAT는 그대로


def test_same_person_resign_keeps_last_and_limits_to_three(tmp_path):
    r = roster(base_people())
    rows = [row(1, "가상02", root=1), row(2, "가상02", root=1, sup=1), row(3, "가상02", root=1, sup=2),
            row(4, "가상02", root=1, sup=3)]                         # 4번째는 웹 앱 상한 밖 → 버림
    out = esign.import_pages(tmp_path, [vpage(rows)], r, page_id=PAGE_ID)
    got = recs_by_rid(tmp_path)
    assert out.over_limit == 1 and rid(4) not in got and rid(4) in out.done_rids
    assert [got[rid(i)].match for i in (1, 2, 3)] == ["dup", "dup", "matched"]
    assert got[rid(3)].supersedes == rid(2)
    assert not privacy.esign_sig_path(tmp_path, rid(4)).exists()
    # 다른 root라도 같은 명단 사람이면 앞 건은 중복(이력), 마지막이 대표
    esign.import_pages(tmp_path, [vpage([row(9, "가상06", when=at(15, 0)), row(10, "가상 06", when=at(15, 5))])],
                       r, page_id=PAGE_ID)
    got = recs_by_rid(tmp_path)
    assert (got[rid(9)].match, got[rid(10)].match) == ("dup", "matched")
    reps = esign.representatives(esign.load_records(tmp_path))
    assert {x.rid for x in reps} == {rid(3), rid(10)}


def test_reimport_is_idempotent_and_keeps_staff_edits(tmp_path):
    r = roster(base_people())
    esign.import_pages(tmp_path, [vpage([row(1, "외부99")])], r, page_id=PAGE_ID)
    rec = esign.update_match(tmp_path, rid(1), aid(6), "matched", r, now=NOW)
    assert rec.match_method == "staff" and rec.history[-1].from_id is None and rec.history[-1].to_id == aid(6)
    out = esign.import_pages(tmp_path, [vpage([row(1, "외부99")])], r, page_id=PAGE_ID)
    assert out.added == 0 and out.already == 1
    got = recs_by_rid(tmp_path)[rid(1)]
    assert (got.match, got.attendee_id, got.match_method, len(got.history)) == ("matched", aid(6), "staff", 1)
    # 다시 고치면 이력이 쌓인다(값은 id뿐)
    esign.update_match(tmp_path, rid(1), None, "offlist", r, now=NOW)
    got = recs_by_rid(tmp_path)[rid(1)]
    assert [(h.from_id, h.to_id, h.match) for h in got.history] == [(None, aid(6), "matched"), (aid(6), None, "offlist")]
    with pytest.raises(esign.EsignError):
        esign.update_match(tmp_path, rid(1), "a_ffffffffffff", "matched", r)      # 명단에 없는 사람
    with pytest.raises(esign.EsignError):
        esign.update_match(tmp_path, rid(1), None, "matched", r)                 # 일치에는 사람이 필요
    with pytest.raises(esign.EsignError):
        esign.update_match(tmp_path, rid(1), aid(1), "offlist", r)
    with pytest.raises(esign.EsignNotFound):
        esign.update_match(tmp_path, "../" + "a" * 19, None, "offlist", r)      # R19


# =============================================================================
# R19 — 웹 앱이 돌려준 접수 번호는 형식 검사를 지난 것만 경로·파일 이름에
# =============================================================================


@pytest.mark.parametrize("bad", ["../../../../etc/passwdxx", "a/bcdefghijklmnopqrstu", "a\\bcdefghijklmnopqrstu",
                                 "abc:defghijklmnopqrstu", "short"])
def test_r19_bad_rid_never_touches_disk(tmp_path, bad):
    good = row(1, "가상01")
    evil = list(row(2, "가상02"))
    evil[validate.SIGN_V1.index("rid")] = bad
    v = vpage([good, evil])
    assert [q.field for q in v.quarantined] == ["rid"]
    esign.import_pages(tmp_path, [v], roster(base_people()), page_id=PAGE_ID)
    files = sorted(p.name for p in (tmp_path / "private" / "esign").iterdir())
    assert files == ["records.json", f"sig_{rid(1)}.png"]
    with pytest.raises(ValueError):
        privacy.esign_sig_path(tmp_path, bad)
    with pytest.raises(esign.EsignNotFound):
        esign.signature_path(tmp_path, bad)
    with pytest.raises(esign.EsignNotFound):
        esign.signature_path(tmp_path, rid(99))                    # 형식은 맞아도 기록에 없음


def test_r19_root_and_ref_are_checked_too(tmp_path):
    bad_root = list(row(1, "가상01"))
    bad_root[validate.SIGN_V1.index("root")] = "../x"
    bad_ref = row(2, "가상02", access="personal", ref="../../a")
    v = vpage([bad_root, bad_ref])
    assert sorted(q.field for q in v.quarantined) == ["ref", "root"]
    out = esign.import_pages(tmp_path, [v], roster(base_people()), page_id=PAGE_ID)
    assert out.added == 0 and out.quarantined == 2


# =============================================================================
# 출석 반영(질문 15) — 후보 미리 체크·현장 추가 onsite_source='esign'
# =============================================================================


def test_checkin_view_candidates_offlist_and_both(tmp_path):
    people = base_people()
    people[1] = people[1].model_copy(update={"checked_in": True})   # 종이 쪽에서 이미 출석 반영
    r = roster(people)
    esign.import_pages(tmp_path, [vpage([row(1, "가상01"), row(2, "가상02"), row(3, "외부99", aff="가상외부")])],
                       r, page_id=PAGE_ID)
    view = esign.checkin_view(tmp_path, r)
    assert [c.attendee_id for c in view.candidates] == [aid(1), aid(2)]
    assert [c.already_checked_in for c in view.candidates] == [False, True]
    assert view.both == 1 and view.findings and view.findings[0].kind == "서명 대조"
    assert [(o.rid, o.name, o.match) for o in view.offlist] == [(rid(3), "외부99", "offlist")]


def test_check_onsite_rids_rules(tmp_path):
    r = roster(base_people())
    esign.import_pages(tmp_path, [vpage([row(1, "가상01"), row(2, "외부99")])], r, page_id=PAGE_ID)
    walk = Attendee(id="x", name="외부99")
    ok = CheckinRequest(base_revision=1, onsite=[walk], onsite_source="esign", onsite_rids=[rid(2)])
    esign.check_onsite_rids(tmp_path, ok, r)
    for rids, msg in (([rid(1)], "이미 명단"), ([rid(50)], "찾을 수 없")):
        with pytest.raises(esign.EsignError, match=msg):
            esign.check_onsite_rids(tmp_path, CheckinRequest(base_revision=1, onsite=[walk], onsite_source="esign",
                                                             onsite_rids=rids), r)
    with pytest.raises(esign.EsignError, match="두 번"):
        esign.check_onsite_rids(tmp_path, CheckinRequest(base_revision=1, onsite=[walk, walk], onsite_source="esign",
                                                         onsite_rids=[rid(2), rid(2)]), r)


# =============================================================================
# 서명부 PDF(질문 16) — build_html esign 인자
# =============================================================================

FONT = FontChoice(label="시험", faces=[])
# 3단계 build_html(esign=None) 출력의 SHA-256(5단계 수정 전 코드로 잰 값, FontChoice 글꼴 없음 — 기계와 무관)
GOLDEN = {"default": "2fa0960be1c04028353d054bea23035b253f6a9f70ba2622612d8dbc2e5a3b5c",
          "extra": "325e758226d7af6200ae704f4893d2ed9bdf43bd48a634cb336774b0f5a5440f"}


def test_build_html_without_esign_is_byte_identical_to_stage3():
    cases = {"default": SigninInputs(),
             "extra": SigninInputs(extra_columns=["영문", "비고"], order="소속별", include_absent=True, blank_rows=2,
                                   notice_line=False, content_line="가상 내용")}
    for name, inp in cases.items():
        rows = signin.rows(sample_people(), inp)
        doc = signin.build_html(ev(), rows, inp, FONT)
        assert hashlib.sha256(doc.encode()).hexdigest() == GOLDEN[name], name
        assert signin.build_html(ev(), rows, inp, FONT, None) == doc
        assert signin.rows(sample_people(), inp, None) == rows


def _ep(edition="work", **kw) -> EsignPrint:
    base = dict(edition=edition, signatures={aid(1): png(seed=1), aid(5): png(seed=5)},
                signed_at={aid(1): datetime(2026, 12, 4, 5, 2, tzinfo=timezone.utc),
                           aid(5): datetime(2026, 12, 4, 5, 9, tzinfo=timezone.utc)},
                window_text="접수 13:30~17:30")
    base.update(kw)
    return EsignPrint(**base)


def test_esign_columns_rows_and_cells():
    inp = SigninInputs(row_height_mm=11)
    cols = signin.columns(inp, _ep())
    assert [(c.key, round(c.weight)) for c in cols] == [("no", 8), ("affiliation", 26), ("position", 13), ("name", 18),
                                                         ("sign", 23), ("signed_at", 12)]
    assert [c.key for c in signin.columns(SigninInputs(extra_columns=["비고"]), _ep())][-1] == "note"
    assert len(signin.columns(SigninInputs(extra_columns=["비고"]), _ep())) == 7
    assert [c.key for c in signin.columns(inp, _ep(time_column=False))] == ["no", "affiliation", "position", "name",
                                                                            "sign"]
    people = base_people()
    # 사전 '불참'(가상05)인데 서명함 → 업무용에도 들어간다. 서명 안 한 불참은 빠진다
    work = signin.rows(people, inp, _ep())
    assert aid(5) in [a.id for a in work] and len(work) == 6
    # 증빙용: 서명한 행만(2-9)
    assert [a.id for a in signin.rows(people, inp, _ep("evidence"))] == [aid(1), aid(5)]
    doc = signin.build_html(ev(), work, inp, FONT, _ep(entered_differs={aid(1)}))
    assert doc.count("data:image/png;base64,") == 2 and "src='http" not in doc
    assert "<td class='c-signed_at'><span class='fit' data-min='0.7'>14:02</span></td>" in doc   # KST, note 아님
    assert "※1" in doc and signin.DIFFERS_NOTE in doc
    assert "전자서명: 참석자 휴대전화 화면 서명, 접수 13:30~17:30" in doc
    assert "max-height:9.0mm" in doc                                     # 행 높이 11 − 2mm
    assert "<th>서명 시각</th>" in doc and "<th>비고</th>" not in doc


def test_esign_cell_embeds_only_png_bytes():
    ep = _ep(signatures={aid(1): b"GIF89a....", aid(2): png(seed=2)})
    doc = signin.build_html(ev(), base_people()[:2], SigninInputs(), FONT, ep)
    assert doc.count("<img") == 1                                        # PNG가 아닌 바이트는 넣지 않는다(R16)
    assert signin.png_data_uri(b"http://example.com/x.png") is None


def _imported(tmp_path, people=None):
    r = roster(people or base_people())
    esign.import_pages(tmp_path, [vpage([
        row(1, "가상01", aff="가상학과"), row(2, "가상 02"), row(5, "가상05"),
        row(8, "=HYPERLINK(\"http://example.com\")", aff="+가상"),      # 명단 외, 수식처럼 보이는 입력
    ])], r, page_id=PAGE_ID)
    return r


def test_print_data_work_and_evidence_editions(tmp_path):
    r = _imported(tmp_path)
    inputs = EsignInputs(order="명단 순")
    work = esign.print_data(ev(), tmp_path, r, inputs, "work")
    ids = [p.id for p in work.people]
    assert ids[:6] == [aid(1), aid(2), aid(3), aid(4), aid(5), aid(6)] and ids[6] == f"offlist:{rid(8)}"
    assert aid(1) in work.esign.entered_differs and aid(2) not in work.esign.entered_differs   # 소속 다름만 ※
    ev_data = esign.print_data(ev(), tmp_path, r, inputs, "evidence")
    names = [p.name for p in ev_data.people]
    assert names == ["가상01", "가상02", "가상05", "=HYPERLINK(\"http://example.com\")"]
    assert "가상03" not in names and "가상06" not in names                 # 서명 없는 사람 이름 0건
    esign.evidence_check(ev_data)
    from app.printing.html_pdf import PrintError
    bad = esign.PrintData(people=ev_data.people + [base_people()[5]], esign=ev_data.esign, ledger=[], signatures={})
    with pytest.raises(PrintError, match="서명 없는 행"):
        esign.evidence_check(bad)
    # 서명 파일이 바뀌면 넣지 않는다(해시 대조)
    privacy.esign_sig_path(tmp_path, rid(2)).write_bytes(png(seed=77))
    again = esign.print_data(ev(), tmp_path, r, inputs, "evidence")
    assert aid(2) not in again.esign.signatures and again.warnings


def test_ledger_html_csv_and_zip(tmp_path):
    r = _imported(tmp_path)
    inputs = EsignInputs(evidence=EsignEvidence(funding="가상 사업", funding_kind="교비", purpose="evidence",
                                                mixed_with_paper=True))
    data = esign.print_data(ev(), tmp_path, r, inputs, "evidence")
    z = esign.signature_zip(data.signatures)
    assert z == esign.signature_zip(dict(reversed(list(data.signatures.items()))))     # 같은 서명 → 같은 바이트
    with zipfile.ZipFile(io.BytesIO(z)) as zf:
        assert sorted(zf.namelist()) == sorted(f"sig_{rid(i)}.png" for i in (1, 2, 5, 8))
        assert zf.read(f"sig_{rid(1)}.png") == privacy.esign_sig_path(tmp_path, rid(1)).read_bytes()
    bundle = hashlib.sha256(z).hexdigest()
    doc = esign.build_html(ev(), data, inputs, FONT, bundle_sha256=bundle, created_at=NOW)
    sheet = doc[doc.index("<section class=ledger>"):]
    for text in ("전자서명 기록표(증빙용)", "입력 성명", "대조 방식", "서명 해시(앞 12자)", "접근 방식", rid(1),
                 data.ledger[0].sha256[:12], bundle, "공용 QR", "자동", "소속 다름", "종이 서명부에 서명한 분은 별도 붙임",
                 "현장에서 전자로 받은 것임을 확인합니다", "담당"):
        assert text in sheet, text
    assert data.ledger[0].sha256 not in sheet                          # 해시는 앞 12자만
    assert "=HYPERLINK(&quot;http://example.com&quot;)" in doc       # HTML은 이스케이프
    csv_text = esign.ledger_csv(data).decode("utf-8-sig")
    assert "'=HYPERLINK" in csv_text and "'+가상" in csv_text           # R18 — 학외 입력 수식 무력화
    assert csv_text.splitlines()[0].startswith("연번,접수 번호,서명 시각,입력 성명")


# =============================================================================
# 용도·증빙(질문 17·18)
# =============================================================================


def _settings(acks=()) -> Settings:
    return Settings(attendee_pages=AttendeePageSettings(
        webapp_url=WEBAPP, google_contact="가상 문의처",
        esign_evidence_acks=[EvidenceAck(funding_kind=k, ack=AckRecord(dept="가상재무팀", on=date(2026, 11, 1)))
                             for k in acks]))


def test_purpose_requires_ack_per_funding_kind():
    ev_rd = EsignEvidence(funding="가상 과제", funding_kind="국가R&D", purpose="evidence")
    s = _settings(["교비"]).attendee_pages
    assert esign.purpose(EsignInputs(evidence=ev_rd), s) == "attendance_only"     # 교비 확인으로 R&D는 안 열림
    with pytest.raises(page_config.PageGate) as e:
        esign.ensure_evidence_allowed(ev_rd, s)
    assert e.value.findings[0].level == "오류" and e.value.findings[0].kind == "증빙"
    assert esign.purpose(EsignInputs(evidence=ev_rd), _settings(["국가R&D"]).attendee_pages) == "evidence"
    esign.ensure_evidence_allowed(ev_rd.model_copy(update={"purpose": "attendance_only"}), s)   # 출석 확인용은 됨
    assert esign.DESK_TEXT["attendance_only"] == "QR 서명 뒤 종이 서명부에도 서명해 주세요."
    info = esign.evidence_findings(EsignInputs(evidence=ev_rd.model_copy(update={"purpose": "attendance_only"})), s)
    assert info[0].level == "정보" and "종이 서명부" in info[0].message
    font = FontChoice(label="시험", faces=[])
    assert esign.DESK_TEXT["attendance_only"] in esign.desk_html(ev(), EsignInputs(), s, WEBAPP + "?e=x", font)
    yes = EsignInputs(evidence=ev_rd)
    assert esign.DESK_TEXT["evidence"] in esign.desk_html(ev(), yes, _settings(["국가R&D"]).attendee_pages,
                                                          WEBAPP + "?e=x", font)


def test_run_print_evidence_blocked_without_ack(tmp_path):
    _imported(tmp_path)
    esign.write_inputs(tmp_path, EsignInputs(evidence=EsignEvidence(funding="가상", funding_kind="교비",
                                                                    purpose="evidence")))
    with pytest.raises(page_config.PageGate):
        esign.run_print(ev(), tmp_path, "evidence", _settings())


def test_mark_evidence_retains_three_files(tmp_path, monkeypatch):
    rosterdata.write_roster(tmp_path, roster(base_people()))
    _imported(tmp_path)
    esign.write_inputs(tmp_path, EsignInputs(page_id=PAGE_ID))
    rendered = []

    def fake_render(event, data, inputs, font, out_pdf, browser, bundle, at_):
        rendered.append((data.esign.edition, [p.id for p in data.people], bundle))
        out_pdf.write_bytes(b"%PDF-1.4 fake")
        return 0
    monkeypatch.setattr(esign, "_render", fake_render)
    monkeypatch.setattr("app.printing.fonts.resolve", lambda s: FONT)
    ev_ = EsignEvidence(funding="가상 사업", funding_kind="교비", purpose="evidence", completed_on=date(2026, 12, 20))
    with pytest.raises(page_config.PageGate):
        esign.mark_evidence(ev(), tmp_path, ev_, _settings())
    out = esign.mark_evidence(ev(), tmp_path, ev_, _settings(["교비"]), at=NOW)
    base = tmp_path / "private" / "retained" / "esign" / PAGE_ID
    assert sorted(p.name for p in base.iterdir()) == sorted([esign.EVIDENCE_PDF, esign.LEDGER_CSV, esign.SIG_ZIP])
    assert rendered[0][0] == "evidence" and aid(3) not in rendered[0][1]
    assert rendered[0][2] == hashlib.sha256((base / esign.SIG_ZIP).read_bytes()).hexdigest()
    assert out.files == [f"esign/{PAGE_ID}/{n}" for n in (esign.EVIDENCE_PDF, esign.LEDGER_CSV, esign.SIG_ZIP)]
    assert esign.read_inputs(tmp_path).evidence.marked_at == NOW
    items = [i for i in retention.list_retained(tmp_path) if i.path.startswith("esign/")]
    assert len(items) == 3 and {i.kind for i in items} == {"전자서명부"}
    assert {i.completed_on for i in items} == {date(2026, 12, 20)} and items[0].retain_until == date(2032, 3, 1)
    summary = esign.artifact_summary(tmp_path)
    assert summary.evidence and summary.funding_kind == "교비" and len(summary.files) == 3
    dumped = summary.model_dump_json()
    assert "가상01" not in dumped and aid(1) not in dumped                   # 메타만(2-11)


def test_esign_findings_reuse_burst_under14_and_paper(tmp_path):
    same = png(seed=9)
    rows_ = [row(i, f"외부{i:02d}", sig=same if i < 3 else None, when=at(14, 0, i)) for i in range(1, 12)]
    r = roster(base_people())
    esign.import_pages(tmp_path, [vpage(rows_)], r, page_id=PAGE_ID)
    (tmp_path / "outputs" / "recruit_page").mkdir(parents=True)
    (tmp_path / "outputs" / "recruit_page" / "inputs.json").write_text(RecruitPageInputs(under14=True).model_dump_json())
    got = esign.esign_findings(ev(), tmp_path, EsignInputs(), r, _settings().attendee_pages)
    kinds = {(f.kind, f.level) for f in got}
    assert ("서명 재사용", "주의") in kinds and ("서명 대조", "정보") in kinds and ("서명 대조", "주의") in kinds
    assert ("동의", "주의") in kinds and ("증빙", "정보") in kinds
    assert all("외부" not in f.message for f in got)                           # 값은 문구에 넣지 않는다


# =============================================================================
# 링크(질문 7·12)
# =============================================================================


def test_links_shared_kiosk_and_personal():
    s = _settings().attendee_pages
    inp = EsignInputs(page_id=PAGE_ID, tokens={"sign": "A" * 22, "kiosk": "B" * 22})
    got = esign.links(s, inp)
    assert set(got) == {"sign"} and "p=s" in got["sign"] and "key" not in got["sign"]   # 현장 모드는 켜야 나온다
    assert set(esign.links(s, inp.model_copy(update={"kiosk": True}))) == {"sign", "kiosk"}
    people = base_people()
    assert esign.personal_links(ev(), inp, roster(people), WEBAPP, "k" * 43) == {}        # 개인 링크를 켜지 않음
    pl = esign.personal_links(ev(), inp.model_copy(update={"personal_links": True}), roster(people), WEBAPP, "k" * 43)
    assert set(pl) == {aid(i) for i in (1, 2, 3, 4, 6)}                                   # 불참 제외
    for a in people:
        for url in pl.values():
            assert a.name not in url and "가상" not in url and "k" * 43 not in url
    assert "&r=" + aid(1) in pl[aid(1)] and "&p=s&" in pl[aid(1)]


# =============================================================================
# 가져오기(가짜 웹 앱) — 쪽 나누기·구글 쪽 삭제·삭제 기록
# =============================================================================


class FakeClient:
    def __init__(self, rows: list[list], *, purge_fails: bool = False):
        self.rows = rows
        self.purged: list[list[str]] = []
        self.calls: list[tuple[int, int]] = []
        self.purge_fails = purge_fails

    def export(self, page_id, kind, *, after_seq, limit, with_sig):
        assert kind == "sign" and with_sig
        self.calls.append((after_seq, limit))
        got = [r for r in self.rows if int(r[1]) > after_seq][:limit]
        nxt = int(got[-1][1]) if got else after_seq
        return page(got, next_seq=nxt)

    def purge_rids(self, page_id, kind, rids):
        if self.purge_fails:
            from app.attendee.webapp import WebappError
            raise WebappError("webapp", "웹 앱에 닿지 못했습니다.")
        self.purged.append(list(rids))
        return PurgeResult(deleted=len(rids), remaining=0)


def test_pull_pages_purge_and_record(tmp_path):
    rows_ = [row(i, f"가상{(i % 6) + 1:02d}", when=at(14, i % 60)) for i in range(1, 6)] + [row(6, "가상01", test=True)]
    c = FakeClient(rows_)
    out = esign.pull(tmp_path, c, roster(base_people()), page_id=PAGE_ID, after_seq=0, window=window(), limit=2)
    assert c.calls == [(0, 2), (2, 2), (4, 2), (6, 2)] and out.pages == 4
    assert out.imported.test_rows == 1 and out.purged == 6 and out.remaining == 0
    assert sorted(x for b in c.purged for x in b) == sorted(rid(i) for i in range(1, 7))
    lines = [json.loads(x) for x in privacy.deletions_path(tmp_path).read_text().splitlines()]
    assert lines[-1]["scopes"] == [pg.SCOPE_REMOTE] and lines[-1]["counts"] == {"sign": 6}
    assert lines[-1]["remote_trigger"] == "confirm"
    assert "가상" not in privacy.deletions_path(tmp_path).read_text() and rid(1) not in privacy.deletions_path(tmp_path).read_text()
    # 다음 가져오기는 커서 뒤만
    c2 = FakeClient(rows_ + [row(7, "가상02")])
    esign.pull(tmp_path, c2, roster(base_people()), page_id=PAGE_ID, after_seq=esign.load_records(tmp_path).last_seq)
    assert c2.calls[0][0] == 6 and c2.purged == [[rid(7)]]


def test_pull_purge_failure_keeps_import(tmp_path):
    c = FakeClient([row(1, "가상01")], purge_fails=True)
    out = esign.pull(tmp_path, c, roster(base_people()), page_id=PAGE_ID, after_seq=0)
    assert out.imported.added == 1 and out.purge_error and out.purged is None
    assert not privacy.deletions_path(tmp_path).exists()


# =============================================================================
# html_pdf 네트워크 차단(R16) — 브라우저가 있을 때만
# =============================================================================


def _browser():
    from app.exporter.pdf import find_browser
    b = find_browser()
    if not b.ok:
        pytest.skip("PDF 브라우저 없음")
    return b


def _real_font():
    from app.printing.fonts import FontNotFound, resolve
    try:
        return resolve(Settings())
    except FontNotFound:
        pytest.skip("인쇄 글꼴 없음")


def test_html_pdf_blocks_outside_requests(tmp_path):
    from app.printing.html_pdf import PrintJob, render_many
    b = _browser()
    f = _real_font()
    doc = (f"<!doctype html><html><head><meta charset='utf-8'><style>{f.css()}@page{{size:210mm 297mm;margin:10mm}}"
           f"body{{font-family:{f.stack}}}</style><link rel=stylesheet href='https://example.com/x.css'></head><body>"
           "<img src='http://example.com/track.png'><img src='https://example.com/a.png'>가상"
           f"<img src='{data_url(png())}'></body></html>")
    job = PrintJob(html=doc, out_pdf=tmp_path / "a.pdf", title="시험")
    render_many([job], browser=b)
    assert (tmp_path / "a.pdf").stat().st_size > 0 and job.blocked == 3


def _pdftext(pdf: Path) -> list[str]:
    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext 없음")
    return subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout.split("\f")


def test_real_esign_pdf_layout_and_evidence_edition(tmp_path):
    b = _browser()
    _real_font()
    people = [person(i, affiliation=f"가상기관{i % 7}") for i in range(1, 61)]
    people.append(person(61, attendance="불참"))
    rosterdata.write_roster(tmp_path, roster(people))
    rows_ = [row(i, f"가상{i:02d}", when=at(13, 40 + i % 20)) for i in range(1, 58) if i not in (5, 17, 42)]
    rows_.append(row(61, "가상61", when=at(14, 1)))                      # 사전 불참인데 서명
    rows_.append(row(70, "외부70", aff="가상외부", when=at(14, 2)))      # 명단 외
    esign.import_pages(tmp_path, [vpage(rows_)], rosterdata.load_roster(tmp_path), page_id=PAGE_ID)
    out = esign.run_print(ev(), tmp_path, "work", Settings(), browser=b, at=NOW)
    assert out.blocked == 0 and out.signed == len(rows_)
    pages = [p for p in _pdftext(esign.files_dir(tmp_path) / out.file) if p.strip()]
    main = [p for p in pages if "참석자 서명부" in p]
    sheet = [p for p in pages if "참석자 서명부" not in p]
    assert main and sheet and "전자서명 기록표" in sheet[0]
    for p in sheet:
        assert "접수 번호" in p                                          # 기록표 머리는 쪽마다
    for p in main:
        assert p.count("서명 시각") == 1 and "전자서명: 참석자 휴대전화 화면 서명" in p
    text = "\n".join(pages)
    assert "가상61" in text and "외부70" in text and "가상58" in text                 # 불참 서명자·명단 외·미서명 명단
    assert "현장에서 전자로 받은 것임을 확인합니다" in text and "원본 묶음" in text
    # 쪽당 행 수: 서명 시각 열·이미지가 들어가도 빈 서명부와 같은 20행(설계 3-2 실측 기준)
    first = main[0]
    nums = [int(m) for m in re.findall(r"^\s*※?(\d{1,2})\s", first, flags=re.M) if 1 <= int(m) <= 70]
    assert max(nums) == 20
    # 증빙용: 재원 구분 확인 기록이 있으면 열리고, 서명한 사람만 담는다
    s = _settings(["교비"])
    esign.write_inputs(tmp_path, EsignInputs(page_id=PAGE_ID, evidence=EsignEvidence(
        funding="가상", funding_kind="교비", purpose="evidence")))
    out2 = esign.run_print(ev(), tmp_path, "evidence", s, browser=b, at=NOW)
    text2 = "\n".join(_pdftext(esign.files_dir(tmp_path) / out2.file))
    for missing in (5, 17, 42, 58, 59, 60):
        assert f"가상{missing:02d}" not in text2                          # 서명 없는 사람 이름 0건
    assert "가상61" in text2 and "외부70" in text2 and "증빙용" in text2


# =============================================================================
# API
# =============================================================================


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        super().__init__()
        self.store: dict = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@pytest.fixture
def mem_keyring():
    prev = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield
    keyring.set_keyring(prev)


@pytest.fixture
def app(tmp_path, monkeypatch, mem_keyring):
    from app.attendee import esign_api
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "roster,signin_paper,esign")
    cfg = tmp_path / "config"
    cfg.mkdir()
    root = tmp_path / "events"
    root.mkdir()
    s = _settings()
    s.events_root = str(root)
    settings_mod.save(s, cfg)
    a = create_app(config_dir=cfg, token=TOKEN, port=8765, frontend_dist=cfg / "no-dist")
    before = list(a.router.routes)
    a.include_router(esign_api.router)
    added = a.router.routes[len(before):]
    a.router.routes[:] = added + before
    a.state.events_root = root
    a.state.cfg = cfg
    return a


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={HEADER: TOKEN}) as c:
        yield c


async def _event(client, app, people=None) -> tuple[str, Path]:
    r = await client.post("/api/events", json=EVENT)
    assert r.status_code == 201, r.text
    eid = r.json()["event"]["id"]
    folder = next(p for p in app.state.events_root.iterdir() if p.is_dir())
    rosterdata.write_roster(folder, roster(people or base_people(), revision=1))
    return eid, folder


async def test_api_records_edit_sig_and_flag(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    esign.import_pages(folder, [vpage([row(1, "가상01"), row(2, "외부99")])], rosterdata.load_roster(folder),
                       page_id=PAGE_ID)
    r = await client.get(f"/api/events/{eid}/pages/esign/records")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counts"]["matched"] == 1 and body["counts"]["offlist"] == 1
    assert "sig_png" not in r.text and "base64" not in r.text                     # 서명 이미지 없음
    r = await client.put(f"/api/events/{eid}/pages/esign/records/{rid(2)}", json={"attendee_id": aid(6), "match": "matched"})
    assert r.status_code == 200 and r.json()["match_method"] == "staff" and r.json()["history"][0]["to_id"] == aid(6)
    r = await client.put(f"/api/events/{eid}/pages/esign/records/{rid(2)}", json={"attendee_id": None, "match": "matched"})
    assert r.status_code == 422
    r = await client.put(f"/api/events/{eid}/pages/esign/records/..%2F..%2Fx", json={"attendee_id": None, "match": "offlist"})
    assert r.status_code in (404, 405)                                            # 경로로 풀리면 경로 자체가 안 맞음
    r = await client.put(f"/api/events/{eid}/pages/esign/records/abc:defghijklmnopqrstu",
                         json={"attendee_id": None, "match": "offlist"})
    assert r.status_code == 404                                                   # R19 형식 밖
    r = await client.get(f"/api/events/{eid}/pages/esign/sig/{rid(1)}.png")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content.startswith(b"\x89PNG")
    assert r.headers["cache-control"] == "no-store"
    assert (await client.get(f"/api/events/{eid}/pages/esign/sig/..%2Froster.png")).status_code == 404
    assert (await client.get(f"/api/events/{eid}/pages/esign/sig/{rid(55)}.png")).status_code == 404
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "roster")
    assert (await client.get(f"/api/events/{eid}/pages/esign/records")).status_code == 404


async def test_api_checkin_onsite_esign_links_record_and_pdf_once(client, app):
    eid, folder = await _event(client, app)
    esign.import_pages(folder, [vpage([row(1, "가상01"), row(2, "외부99", aff="가상외부", position="연구원")])],
                       rosterdata.load_roster(folder), page_id=PAGE_ID)
    esign.write_inputs(folder, EsignInputs(page_id=PAGE_ID))
    view = (await client.get(f"/api/events/{eid}/pages/esign/checkin")).json()
    assert [c["attendee_id"] for c in view["candidates"]] == [aid(1)]
    off = view["offlist"][0]
    body = {"base_revision": 1, "checked_in": {aid(1): True},
            "onsite": [{"id": "new", "name": off["name"], "affiliation": off["affiliation"], "position": off["position"]}],
            "onsite_source": "esign", "onsite_rids": [off["rid"]]}
    r = await client.post(f"/api/events/{eid}/roster/checkin", json=body)
    assert r.status_code == 200, r.text
    ros = rosterdata.load_roster(folder)
    added = [a for a in ros.attendees if a.name == "외부99"]
    assert len(added) == 1 and added[0].checked_in is True
    src = next(s for s in ros.sources if s.id in added[0].sources)
    assert (src.file_kind, src.label, src.page_id) == ("webapp", "전자서명", PAGE_ID)
    got = recs_by_rid(folder)
    assert (got[rid(2)].attendee_id, got[rid(2)].match, got[rid(2)].match_method) == (added[0].id, "matched", "staff")
    assert got[rid(2)].history[-1].to_id == added[0].id and got[rid(2)].reflected
    assert got[rid(1)].reflected                                                   # 체크한 일치 건은 반영 표시
    # 서명부에서 그 사람은 명단 행 하나에만 나온다(질문 15)
    data = esign.print_data(ev(), folder, ros, EsignInputs(), "work")
    assert [p.id for p in data.people].count(added[0].id) == 1
    assert not any(p.id.startswith("offlist:") for p in data.people)
    # 같은 서명을 다시 현장 추가하면 422(일치로 바뀜), 종이 기본 호출은 그대로
    body["base_revision"] = ros.revision
    r = await client.post(f"/api/events/{eid}/roster/checkin", json=body)
    assert r.status_code == 422
    r = await client.post(f"/api/events/{eid}/roster/checkin",
                          json={"base_revision": ros.revision, "onsite": [{"id": "x", "name": "가상현장"}]})
    assert r.status_code == 200
    ros2 = rosterdata.load_roster(folder)
    walk = next(a for a in ros2.attendees if a.name == "가상현장")
    assert next(s for s in ros2.sources if s.id in walk.sources).label == "현장 서명부"


async def test_api_checkin_esign_rejected_when_module_closed(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    monkeypatch.setenv("UOU_EVENT_HELPER_MODULES", "roster")
    r = await client.post(f"/api/events/{eid}/roster/checkin",
                          json={"base_revision": 1, "onsite": [{"id": "x", "name": "외부"}], "onsite_source": "esign",
                                "onsite_rids": [rid(1)]})
    assert r.status_code == 404


async def test_api_pull_job_sets_test_checked(client, app, monkeypatch):
    from app.attendee import esign_api, webapp
    eid, folder = await _event(client, app)
    esign.write_inputs(folder, EsignInputs(page_id=PAGE_ID, status="test"))
    fake = FakeClient([row(1, "가상01", test=True), row(2, "가상02")])
    monkeypatch.setattr(webapp, "WebappClient", lambda url, key, transport=None: fake)
    monkeypatch.setattr(esign_api, "_admin_key", lambda: "k" * 43)
    r = await client.post(f"/api/events/{eid}/pages/esign/pull", json={})
    assert r.status_code == 202 and r.json()["kind"] == "attendee_page"
    await manager_for(app).drain(timeout=10)
    done = (await client.get(f"/api/jobs/{r.json()['id']}")).json()
    assert done["state"] == "done", done
    assert esign.read_inputs(folder).test_checked_at is not None
    assert list(recs_by_rid(folder)) == [rid(2)] and fake.purged == [[rid(1), rid(2)]]
    # 웹 앱 주소가 없으면 409
    s = settings_mod.load(app.state.cfg)
    s.attendee_pages.webapp_url = None
    settings_mod.save(s, app.state.cfg)
    assert (await client.post(f"/api/events/{eid}/pages/esign/pull", json={})).status_code == 409


async def test_api_export_evidence_gate_and_personal_links(client, app, monkeypatch):
    from app.attendee import esign_api
    eid, folder = await _event(client, app)
    esign.write_inputs(folder, EsignInputs(page_id=PAGE_ID, evidence=EsignEvidence(
        funding="가상", funding_kind="교비", purpose="evidence")))
    r = await client.post(f"/api/events/{eid}/pages/esign/export", json={"edition": "evidence"})
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    r = await client.post(f"/api/events/{eid}/pages/esign/evidence",
                          json={"funding": "가상", "funding_kind": "교비", "purpose": "evidence"})
    assert r.status_code == 409 and r.json()["code"] == "page_gate"
    r = await client.post(f"/api/events/{eid}/pages/esign/evidence",
                          json={"funding": "가상", "funding_kind": "교비", "purpose": "attendance_only"})
    assert r.status_code == 200 and r.json()["files"] == [] and r.json()["inputs"]["evidence"]["marked_at"]
    # 개인 링크: 켜지 않았으면 409, 열쇠 없으면 409 webapp_key, 있으면 링크(열쇠 원문 없음)
    assert (await client.get(f"/api/events/{eid}/pages/esign/personal-links")).status_code == 409
    esign.write_inputs(folder, EsignInputs(page_id=PAGE_ID, personal_links=True))
    monkeypatch.setattr(esign_api, "_admin_key", lambda: None)
    r = await client.get(f"/api/events/{eid}/pages/esign/personal-links")
    assert r.status_code == 409 and r.json()["code"] == "webapp_key"
    monkeypatch.setattr(esign_api, "_admin_key", lambda: "k" * 43)
    r = await client.get(f"/api/events/{eid}/pages/esign/personal-links")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.json()["field"] == "〔서명 링크〕" and len(r.json()["links"]) == 5 and "k" * 43 not in r.text
    links = (await client.get(f"/api/events/{eid}/pages/esign/links")).json()
    assert links["personal"] and links["personal_count"] == 5 and links["window_text"] == "접수 13:30~17:30"
    assert links["desk_text"] == esign.DESK_TEXT["attendance_only"]


async def test_api_export_job_files_and_desk(client, app, monkeypatch):
    eid, folder = await _event(client, app)
    calls = []

    def fake_print(event, folder_, edition, settings, **kw):
        calls.append(edition)
        d = esign.files_dir(folder_)
        d.mkdir(parents=True, exist_ok=True)
        (d / "전자서명부_업무용_2026-12-04_01.pdf").write_bytes(b"%PDF-1.4 fake")
        return esign.EsignPrintOutcome(file="전자서명부_업무용_2026-12-04_01.pdf", signed=1)
    monkeypatch.setattr(esign, "run_print", fake_print)
    r = await client.post(f"/api/events/{eid}/pages/esign/export", json={"edition": "work"})
    assert r.status_code == 202 and r.json()["kind"] == "print"
    await manager_for(app).drain(timeout=10)
    assert (await client.get(f"/api/jobs/{r.json()['id']}")).json()["state"] == "done" and calls == ["work"]
    r = await client.get(f"/api/events/{eid}/pages/esign/files/전자서명부_업무용_2026-12-04_01.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert (await client.get(f"/api/events/{eid}/pages/esign/files/..%2F..%2Froster%2Froster.json")).status_code == 404
    assert (await client.get(f"/api/events/{eid}/pages/esign/records")).json()["files"] == [
        "전자서명부_업무용_2026-12-04_01.pdf"]
    # 접수대 A4: 공용 QR 주소가 없으면 409, 있으면 PDF(용도별 문구)
    assert (await client.get(f"/api/events/{eid}/pages/esign/desk.pdf")).status_code == 409
    esign.write_inputs(folder, EsignInputs(page_id=PAGE_ID, tokens={"sign": "A" * 22}))
    seen = {}

    def fake_pdf(doc, out, **kw):
        seen["doc"] = doc
        Path(out).write_bytes(b"%PDF-1.4 desk")
    monkeypatch.setattr("app.printing.html_pdf.html_to_pdf", fake_pdf)
    monkeypatch.setattr("app.printing.fonts.resolve", lambda s: FONT)
    r = await client.get(f"/api/events/{eid}/pages/esign/desk.pdf")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 desk"
    assert esign.DESK_TEXT["attendance_only"] in seen["doc"] and "<svg" in seen["doc"] and "p=k" not in seen["doc"]
