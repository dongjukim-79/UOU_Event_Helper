"""화면 편집기 편집본과 바뀜 판정·카드 검사 수·개인정보 삭제가 맞물리는지 시험(docs/hwpx-edit-design.md).

- 내보낸 파일 오래됨: 본문(main)은 편집본이 있으면 편집본 해시와, 붙임(attachment)은 늘 초안 해시와 비교한다.
- 행사 화면 카드 오류·주의 수는 편집본이 있으면 편집본 글로 센다(문서 화면 build_view와 같은 판정).
- 개인정보 삭제는 edited.hwpx·edited_old/·editor_cache/의 HWPX도 이름을 찾아 지우고, 편집본을 지우면
  edited.md·edited.json도 함께 지워 문서가 이름을 바꾼 초안으로 돌아간다.

값은 모두 지어낸 것이다(이름 '가상NN'꼴).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.contracts import ExportRecord
from app.docs import hwpx_edit as he
from app.docs import stale
from app.docs import store as ds
from app.docs.api import build_view
from app.events.store import EventStore
from app.privacy import redact

from tests.test_hwpx_edit import _folder, _put, _save_md, client, eid, hwpx_bytes, mem_keyring  # noqa: F401
from tests.test_privacy_purge import P5, _hwpx, ev  # noqa: F401

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 20, 10, tzinfo=KST)


def _rec(role: str, fmt: str, sha: str) -> ExportRecord:
    return ExportRecord(format=fmt, role=role, file=f"exports/plan.{fmt}", from_sha256=sha,
                        bundle_id="example-default", at=NOW)


def _with_exports(folder, records):
    meta = ds.read_meta(folder, "plan", strict=True)
    meta = meta.model_copy(update={"exports": records})
    ds._write_meta(folder, meta)
    return ds.read_meta(folder, "plan", strict=True)


# ---- 내보낸 파일 오래됨 -------------------------------------------------------------------

def test_export_from_edited_is_not_stale_and_attachment_uses_draft(client, eid):
    doc = _save_md(client, eid)
    folder = _folder(client, eid)
    r = _put(client, eid, hwpx_bytes("# 계획\n\n편집본\n"), from_md=doc["sha256"])
    assert r.status_code == 200, r.text
    edited = he.read_state(folder, "plan").sha256
    draft = ds.current_sha(folder, "plan")
    assert stale.edited_sha(folder, "plan") == edited
    # 편집본으로 낸 본문·초안에서 낸 붙임 — 내보낸 직후에는 아무것도 오래되지 않았다
    meta = _with_exports(folder, [_rec("main", "hwpx", edited), _rec("main", "pdf", edited),
                                  _rec("attachment", "hwpx", draft)])
    assert stale._exports_stale(folder, meta) == []
    event, _ = EventStore(client.root).get(eid)
    assert stale.compute(event, folder, meta).exports == []


def test_draft_export_goes_stale_after_editing(client, eid):
    """초안으로 낸 뒤 편집기에서 고쳐 저장하면(document.md는 그대로) 본문 내보내기가 오래됨으로 잡힌다."""
    doc = _save_md(client, eid)
    folder = _folder(client, eid)
    draft = ds.current_sha(folder, "plan")
    meta = _with_exports(folder, [_rec("main", "hwpx", draft), _rec("attachment", "hwpx", draft)])
    assert stale._exports_stale(folder, meta) == []
    r = _put(client, eid, hwpx_bytes("# 계획\n\n크게 고친 편집본\n"), from_md=doc["sha256"])
    assert r.status_code == 200, r.text
    out = stale._exports_stale(folder, ds.read_meta(folder, "plan", strict=True))
    assert [e.role for e in out] == ["main"]          # 붙임은 초안에서 만들므로 그대로 최신


def test_attachment_goes_stale_when_draft_changes_under_edited(client, eid):
    """편집본이 있어도 초안 MD(붙임의 원천)를 고치면 붙임 내보내기는 오래됨, 편집본 본문은 그대로 최신."""
    doc = _save_md(client, eid)
    folder = _folder(client, eid)
    _put(client, eid, hwpx_bytes("# 계획\n\n편집본\n"), from_md=doc["sha256"])
    edited = he.read_state(folder, "plan").sha256
    _with_exports(folder, [_rec("main", "hwpx", edited), _rec("attachment", "hwpx", ds.current_sha(folder, "plan"))])
    _save_md(client, eid, "# 계획\n\n붙임 표를 고친 초안\n")
    out = stale._exports_stale(folder, ds.read_meta(folder, "plan", strict=True))
    assert [e.role for e in out] == ["attachment"]


def test_draft_plain_fallback_txt_compares_with_draft(client, eid):
    """편집본에서 전자결재 본문을 찾지 못해 초안 평문으로 대신 만든 본문 txt(경고 붙음, 초안 해시)는
    다시 내보낸 직후 오래됨이 아니다. 경고 없는 옛 초안 txt는 편집본과 견주어 오래됨."""
    from app.exporter.service import EDITED_PLAIN_FALLBACK
    doc = _save_md(client, eid)
    folder = _folder(client, eid)
    _put(client, eid, hwpx_bytes("# 계획\n\n편집본\n"), from_md=doc["sha256"])
    edited = he.read_state(folder, "plan").sha256
    draft = ds.current_sha(folder, "plan")
    fb = _rec("main", "txt", draft).model_copy(update={"warnings": [EDITED_PLAIN_FALLBACK]})
    old = _rec("main", "txt", draft)
    meta = _with_exports(folder, [_rec("main", "hwpx", edited), fb])
    assert stale._exports_stale(folder, meta) == []
    meta = _with_exports(folder, [old])
    assert [e.format for e in stale._exports_stale(folder, meta)] == ["txt"]
    # 초안을 고치면 대신 만든 평문도 오래됨
    _with_exports(folder, [fb])
    _save_md(client, eid, "# 계획\n\n고친 초안\n")
    assert len(stale._exports_stale(folder, ds.read_meta(folder, "plan", strict=True))) == 1


def test_plain_fallback_warning_matches_frontend():
    """프런트(hwpEditorLogic.ts)의 같은 경고 문구로 대신 만든 평문을 알아본다 — 두 곳 문구가 같아야 한다."""
    from pathlib import Path
    from app.exporter.service import EDITED_PLAIN_FALLBACK
    ts = (Path(__file__).resolve().parents[2] / "frontend/src/pages/doc/hwpEditorLogic.ts").read_text(encoding="utf-8")
    assert f"'{EDITED_PLAIN_FALLBACK}'" in ts


def test_discarding_edited_makes_edited_export_stale(client, eid):
    doc = _save_md(client, eid)
    folder = _folder(client, eid)
    _put(client, eid, hwpx_bytes("# 계획\n\n편집본\n"), from_md=doc["sha256"])
    edited = he.read_state(folder, "plan").sha256
    _with_exports(folder, [_rec("main", "hwpx", edited)])
    he.discard_edited(folder, "plan", edited)
    assert stale.edited_sha(folder, "plan") is None
    out = stale._exports_stale(folder, ds.read_meta(folder, "plan", strict=True))
    assert [e.role for e in out] == ["main"]


# ---- 카드 오류·주의 수 -------------------------------------------------------------------

def _counts_match_view(client, eid):
    folder = _folder(client, eid)
    event, _ = EventStore(client.root).get(eid)
    meta = ds.read_meta(folder, "plan", strict=True)
    flags = stale.doc_flags(event, folder, meta)
    view = build_view(None, event, folder, "plan")
    want = stale.finding_counts(list(view.findings))
    return flags["finding_counts"], want


def test_card_counts_follow_edited_text(client, eid):
    doc = _save_md(client, eid, "# 계획\n\n일시: 2026. 12. 4.(금) 14:00\n")
    folder = _folder(client, eid)
    before, _ = _counts_match_view(client, eid)
    # 편집본에서 행사일을 틀리게 바꾸면 카드에도 잡힌다(초안은 그대로)
    _put(client, eid, hwpx_bytes("# 계획\n\n일시: 2026. 12. 9.(수) 14:00\n"), from_md=doc["sha256"])
    got, want = _counts_match_view(client, eid)
    assert got == want
    assert sum(got.values()) > sum(before.values())
    # 사용자 수정·새 생성본 표시는 초안 기준 그대로
    flags = stale.doc_flags(*EventStore(client.root).get(eid)[:1], folder, ds.read_meta(folder, "plan", strict=True))
    assert flags["user_edited"] == ds.user_edited(ds.read_meta(folder, "plan"), ds.current_sha(folder, "plan"))


def test_card_counts_without_edited_unchanged(client, eid):
    _save_md(client, eid, "# 계획\n\n일시: 2026. 12. 9.(수) 14:00\n")
    got, want = _counts_match_view(client, eid)
    assert got == want


# ---- 개인정보 삭제 -----------------------------------------------------------------------

def _edited_with_names(folder, *, text: str, md: str | None = None):
    """plan 모듈에 편집본·보관본·편집 시작용 사본을 둔다."""
    d = folder / "outputs" / "plan"
    he.save_edited(folder, "plan", _hwpx(text), base_sha256=None,
                   from_md_sha256=ds.current_sha(folder, "plan"), markdown=md if md is not None else text)
    (d / he.EDITED_OLD_DIR).mkdir(exist_ok=True)
    (d / he.EDITED_OLD_DIR / "edited_old_1.hwpx").write_bytes(_hwpx(f"<hp:t>가상</hp:t><hp:t>오</hp:t> 담당"))
    (d / he.EDITED_OLD_DIR / "edited_old_2.hwpx").write_bytes(_hwpx("이름 없는 예전 편집본"))
    (d / he.EDITOR_CACHE_DIR).mkdir(exist_ok=True)
    (d / he.EDITOR_CACHE_DIR / "draft_x.hwpx").write_bytes(_hwpx("이름 없는 시작용 사본"))
    return d


def test_redact_deletes_named_edited_copy_and_falls_back_to_draft(ev):
    _, _, folder = ev
    d = _edited_with_names(folder, text=f"# 계획\n\n{P5} 담당(편집본)\n")
    assert he.read_edited(folder, "plan") is not None
    book = redact.load_names(folder)
    assert redact.remaining_hits(folder, book) > 0
    rp = redact.plan(folder, book)
    gone = {p.path.relative_to(d).as_posix() for p in rp.delete if p.path.is_relative_to(d)}
    assert {"edited.hwpx", "edited.md", "edited.json", "edited_old/edited_old_1.hwpx",
            "editor_cache/draft_x.hwpx"} <= gone
    assert "edited_old/edited_old_2.hwpx" not in gone           # 이름 없는 보관본은 남긴다
    assert all(fp.path.name not in ("edited.md", "edited.json") for fp in rp.rewrite)
    redact.apply(folder, book, rp)
    assert not (d / "edited.hwpx").exists()
    assert not (d / "edited.md").exists() and not (d / "edited.json").exists()
    assert not (d / "edited_old" / "edited_old_1.hwpx").exists()
    assert (d / "edited_old" / "edited_old_2.hwpx").exists()
    assert not (d / "editor_cache").exists()                     # 빈 폴더도 치운다
    # 편집본이 없어져 내보내기·검사는 이름을 바꾼 초안으로 돌아간다
    assert he.read_edited(folder, "plan") is None
    assert stale.edited_sha(folder, "plan") is None
    assert P5 not in (d / "document.md").read_text(encoding="utf-8")
    assert redact.remaining_hits(folder, book) == 0


def test_redact_deletes_edited_when_only_reread_text_has_names(ev):
    """HWPX 안에서 이름을 못 찾았어도 다시 읽은 글(edited.md)에 이름이 있으면 편집본을 지운다."""
    _, _, folder = ev
    d = _edited_with_names(folder, text="# 계획\n\n담당 미정\n", md=f"# 계획\n\n{P5} 담당\n")
    redact.apply(folder)
    assert not (d / "edited.hwpx").exists() and not (d / "edited.md").exists()
    assert he.read_state(folder, "plan") is None


def test_redact_keeps_clean_edited_copy_in_clean_module(ev):
    """이름이 없는 모듈의 편집본은 그대로 둔다(보도자료)."""
    _, _, folder = ev
    he.save_edited(folder, "press", _hwpx("# 보도자료\n\n행사를 열었다(편집본).\n"), base_sha256=None,
                   from_md_sha256=ds.current_sha(folder, "press"), markdown="# 보도자료\n\n행사를 열었다(편집본).\n")
    cache = folder / "outputs" / "press" / he.EDITOR_CACHE_DIR / "draft_y.hwpx"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(_hwpx("보도자료 사본"))
    redact.apply(folder)
    assert he.read_edited(folder, "press") is not None
    assert cache.exists()
    st = json.loads((folder / "outputs" / "press" / "edited.json").read_text(encoding="utf-8"))
    assert st["sha256"] == he.read_state(folder, "press").sha256


def test_names_in_outputs_sees_edited_hwpx(ev):
    _, _, folder = ev
    he.save_edited(folder, "press", _hwpx("가상육 참석"), base_sha256=None, from_md_sha256=None, markdown="참석")
    assert "가상육" in redact.names_in_outputs(folder, ["가상육"])
