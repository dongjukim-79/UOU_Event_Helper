"""2단계 남은 문제(검토 결함 후보) 회귀 시험 — 값은 모두 지어낸 것이다.

1) 다시 채우기: 기안 본문 저장이 409로 실패하면 '문서별 입력 바뀜'을 끄지 않는다. 바뀜 해소는 ctx가 읽어 둔
   입력으로 잰다(다시 채우는 도중 저장된 입력을 '해소됨'으로 적지 않는다).
2) 보도자료 금액 검사의 계획서 시상 내역 예외가 실제 경로(default_checker·생성 ctx)에서 돈다.
3) 다시 검사한 대조 결과는 메모리 캐시에 둬서 같은 원고·지문이면 되풀이하지 않는다.
4) 문장 품질 검사의 거짓 양성(간격·간담회, 팀당 발표 시간, 자매대학교, '1억 명')과 놓침('1억 5천만 규모'),
   보도자료에서 같은 구절 주의 두 번.
5) 내보내기: 공문 구획 밖에도 같은 머리말이 있는 □ 경고는 남긴다. 내용이 날짜로 시작하는 공문 번호 항목은
   번호를 지킨다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.checks import version as checks_version
from app.checks.module_check import check_module_document, effective_options
from app.contracts import Finding
from app.docs import stale as doc_stale
from app.docs import store as ds
from app.events.schema import Budget, BudgetItem, EventInput, Venue
from app.events.store import EventStore
from app.exporter import markdown as mdp
from app.modules import registry
from app.pipeline import refill as refill_mod

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING
from tests.test_checks_stage2 import make_event, s2


def change_texts(doc: dict) -> list[str]:
    """DocView(JSON)의 바뀜 항목 문구."""
    return [i["text"] for i in doc["changes"]["items"]]

KST = timezone(timedelta(hours=9))
INPUTS_LABEL = "문서별 입력 바뀜"


# ---- 1) 다시 채우기 -------------------------------------------------------------------------

async def _put_inputs(env, eid: str, mid: str, data: dict) -> None:
    r = await env.client.put(f"/api/events/{eid}/docs/{mid}/inputs", json=data)
    assert r.status_code == 200, r.text


async def _plan_with_new_period(env) -> tuple[str, dict]:
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    plan_in = (await env.doc(eid, "plan"))["inputs"]
    await _put_inputs(env, eid, "plan", {**plan_in, "operation_period": "가상기간A"})
    assert INPUTS_LABEL in change_texts((await env.doc(eid, "plan")))
    return eid, plan_in


async def test_refill_approval_conflict_keeps_inputs_stale(env, monkeypatch):
    """기안 본문 저장 직전 다른 탭이 기안 본문을 고치면 409. 새 운영기간이 어디에도 안 들어갔으니 바뀜은 남는다."""
    eid, _ = await _plan_with_new_period(env)
    real_save = ds.save_doc

    def racing_save(event, folder, mid, md, base, part=ds.MAIN, checker=None):
        if part == refill_mod.APPROVAL:
            cur = ds.read_part(folder, mid, part)
            real_save(event, folder, mid, cur.text + "\n다른 탭에서 고침\n", cur.sha256, part=part)
        return real_save(event, folder, mid, md, base, part=part, checker=checker)

    monkeypatch.setattr(ds, "save_doc", racing_save)
    d = await env.doc(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": d["sha256"]})
    assert r.status_code == 409, r.text
    monkeypatch.setattr(ds, "save_doc", real_save)
    assert INPUTS_LABEL in change_texts((await env.doc(eid, "plan")))
    ab = await env.doc(eid, "plan", "approval_body")
    assert "가상기간A" not in ab["markdown"]


async def test_refill_ignores_inputs_saved_during_refill(env, monkeypatch):
    """ctx를 읽은 뒤 운영기간이 B로 저장되면 기안 본문에는 A만 들어간다 → B의 바뀜은 남는다."""
    eid, plan_in = await _plan_with_new_period(env)
    real = refill_mod.resolvable

    def late_save(ctx, meta, part="main"):
        ds.save_inputs(ctx.event, ctx.folder, "plan", {**plan_in, "operation_period": "가상기간B"})
        return real(ctx, meta, part)

    monkeypatch.setattr(refill_mod, "resolvable", late_save)
    d = await env.doc(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/refill", json={"base_sha256": d["sha256"]})
    assert r.status_code == 200, r.text
    body = r.json()
    # 기안 본문은 A로 만들었다. '@inputs' 해시는 A 기준으로 적혀 디스크(B)와 달라 바뀜이 남는다
    assert "@inputs" in body["cleared_fields"]
    ab = await env.doc(eid, "plan", "approval_body")
    assert "가상기간A" in ab["markdown"] and "가상기간B" not in ab["markdown"]
    assert INPUTS_LABEL in change_texts((await env.doc(eid, "plan")))


# ---- 2) 보도자료 ← 계획서 시상 내역 --------------------------------------------------------------

@pytest.fixture
def ev(tmp_path):
    store = EventStore(tmp_path / "행사")
    event, name = store.create(EventInput(
        title="가상 아이디어 경진대회", kind="경진대회", purpose="가상 목적",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=KST),
        venue=Venue(name="가상관 101호", kind="강의실"),
        budget=Budget(source="가상사업비", items=[BudgetItem(name="다과비", unit_price=5000, quantity=40, unit="명")]),
    ))
    return event, store.root / name


def test_press_check_reads_plan_awards_on_real_path(ev):
    event, folder = ev
    assert registry.get("press").reads_inputs == []            # 바뀜 판정 대상은 아니다
    ds.save_inputs(event, folder, "plan", {"awards": [{"name": "대상", "teams": 1, "prize": 300000}]})
    assert ds.related_inputs(folder, "press")["plan"]["awards"][0]["prize"] == 300000
    fs = ds.default_checker(event, folder, "press", ds.MAIN,
                            "# 보도자료\n\n대상 1팀에는 상금 30만 원을 수여한다.\n")
    assert [f for f in fs if f.kind in ("보도자료 금액", "금액")] == []
    # 계획서에 없는 금액은 그대로 주의
    fs = ds.default_checker(event, folder, "press", ds.MAIN, "# 보도자료\n\n예산 280,000원이 들었다.\n")
    assert [f.kind for f in fs if f.kind == "보도자료 금액"] == ["보도자료 금액"]
    # 계획서 시상 내역이 바뀌면 보도자료 검사 지문도 바뀐다(저장된 결과를 다시 쓰지 않게)
    fp = ds.check_fingerprint(event, folder, "press")
    ds.save_inputs(event, folder, "plan", {"awards": [{"name": "대상", "teams": 1, "prize": 500000}]})
    assert ds.check_fingerprint(event, folder, "press") != fp
    # 보도자료 바뀜 판정(snapshot)에는 계획서 입력이 들어가지 않는다
    assert not any(k.startswith(ds.INPUTS_OF) for k in ds.take_snapshot(event, folder, "press").field_hashes)


def test_generation_context_passes_plan_awards_to_press_check():
    from app.pipeline import context, generate
    assert "check_related" in context.DocContext.__dataclass_fields__
    src = generate.check_copy.__code__.co_names
    assert "check_related" in src


# ---- 3) 다시 검사 캐시 -------------------------------------------------------------------

def test_recheck_after_version_bump_runs_once(ev, monkeypatch):
    event, folder = ev
    ds.save_doc(event, folder, "press", "# 보도자료\n", "", checker=lambda *a: [])
    calls: list[int] = []

    def counting(e, f, mid, part, md):
        calls.append(1)
        return [Finding(level="주의", kind="상투구", message="가짜")]

    monkeypatch.setattr(ds, "default_checker", counting)
    monkeypatch.setattr(checks_version, "CHECKS_VERSION", checks_version.CHECKS_VERSION + "-가짜판")
    for _ in range(3):
        meta = ds.read_meta(folder, "press")
        got = doc_stale.current_findings(event, folder, "press", meta, ds.read_part(folder, "press"))
        assert [f.kind for f in got] == ["상투구"]
    assert calls == [1]                                        # 판을 올린 뒤 처음 한 번만 다시 검사
    assert ds.read_meta(folder, "press").findings == []        # 읽기는 meta에 쓰지 않는다
    # 원고가 바뀌면(앱 밖에서 고침) 다시 검사한다
    ds.part_path(folder, "press").write_text("# 보도자료 고침\n", encoding="utf-8")
    doc_stale.current_findings(event, folder, "press", ds.read_meta(folder, "press"), ds.read_part(folder, "press"))
    assert calls == [1, 1]


# ---- 4) 문장 품질 검사 -------------------------------------------------------------------

SCRIPT_HEAD = "| 순서 | 멘트 | 지문(동작·음향·화면) |\n| --- | --- | --- |\n"


def _kinds(doc: str, module_id: str, kind: str) -> list[Finding]:
    return [f for f in s2(doc, opts=effective_options(module_id), module_id=module_id) if f.kind == kind]


def test_interval_and_meeting_words_are_not_durations():
    for text in ("셔틀버스는 20분 간격으로 운행합니다.", "이어서 10분 간담회가 있겠습니다.",
                 "1시간 간격으로 안내합니다."):
        assert _kinds(SCRIPT_HEAD + f"| 안내 | {text} | |", "scenario", "시간 길이") == [], text
    assert _kinds("셔틀버스는 20분 간격으로 운행한다.", "press", "시각 표기") == []
    # 진짜 길이는 그대로 잡는다
    assert len(_kinds(SCRIPT_HEAD + "| 안내 | 25분 간 쉬겠습니다. | |", "scenario", "시간 길이")) == 1


def test_per_unit_lengths_are_not_program_intervals():
    for text in ("각 팀은 7분간 발표하고 3분간 질의응답을 진행하겠습니다.", "다음은 1분간 묵념이 있겠습니다.",
                 "발표는 팀당 25분 동안 진행합니다."):
        assert _kinds(SCRIPT_HEAD + f"| 안내 | {text} | |", "scenario", "시간 길이") == [], text
    # '후·뒤'는 시각을 가리키므로 짧아도 본다
    assert len(_kinds(SCRIPT_HEAD + "| 안내 | 5분 후에 시작하겠습니다. | |", "scenario", "시간 길이")) == 1


def test_school_dup_skips_other_schools_and_institutes():
    for text in ("ㅇ 본교의 자매대학교인 예시대학교 학생 20명이 참석함", "ㅇ 본교 교류대학교 학생 참석",
                 "ㅇ 본교 대학교수학습센터 주관", "ㅇ 본교 대학교류협력처 주관"):
        assert _kinds(text, "plan", "기관명 겹침") == [], text
    assert len(_kinds("ㅇ 본교 예시대학교 학생 참석", "plan", "기관명 겹침")) == 1
    assert len(_kinds("ㅇ 본교(예시대학교) 학생 참석", "plan", "기관명 겹침")) == 1


def test_bare_eok_units():
    assert _kinds("이번 행사에는 누적 이용자 1억 명을 돌파한 앱 개발자가 참여한다.", "press", "보도자료 금액") == []
    fs = _kinds("총 1억 5천만 규모 사업이다.\n총 1억 규모 사업이다.", "press", "보도자료 금액")
    assert [f.line for f in fs] == [1, 2] and "'1억 5천만'" in fs[0].message


def test_press_same_phrase_not_warned_twice():
    fs = s2("대회 총상금은 300만 원이다.", opts=effective_options("press"), module_id="press")
    assert [f.kind for f in fs if f.kind in ("금액", "보도자료 금액")] == ["보도자료 금액"]
    fs = s2("행사는 3시간 동안 열린다.", opts=effective_options("press"), module_id="press")
    assert [f.kind for f in fs if f.kind in ("시각 표기", "시간 길이")] == ["시각 표기"]
    # 보도자료가 아닌 문서는 1단계 '금액'이 그대로 돈다
    ev = make_event()
    fs = check_module_document("plan", "# 계획\n\nㅇ 상금 3,000,000원\n", ev, {})
    assert "금액" in [f.kind for f in fs]


# ---- 5) 내보내기 ----------------------------------------------------------------------

BOX = '□ 항목이 한 줄에 담기지 않아 두 줄로 꺾입니다 — 문장을 줄이세요: "사용 목적: 2027학년도 가상 연구성과 공유회 및 협…"'


def test_box_warning_kept_when_same_head_outside_letter():
    from app.exporter.service import _drop_letter_box_warnings, _letter_section, _outside_letter
    md = ("# 장소 신청 정리\n\n□ 사용 목적: 2027학년도 가상 연구성과 공유회 및 협업 과제 발굴 워크숍 개최\n\n"
          "## 협조 공문 초안\n\n  마. 사용 목적: 2027학년도 가상 연구성과 공유회 및 협업 과제 발굴 워크숍 개최  끝.\n")
    letter = _letter_section(md)
    assert _drop_letter_box_warnings([BOX], letter, _outside_letter(md)) == [BOX]
    # 공문 구획에만 있으면 뺀다
    only_letter = md.replace("□ 사용 목적: 2027학년도 가상 연구성과 공유회 및 협업 과제 발굴 워크숍 개최", "□ 다른 항목")
    assert _drop_letter_box_warnings([BOX], _letter_section(only_letter), _outside_letter(only_letter)) == []


G = mdp.DATE_GUARD


@pytest.mark.parametrize("src,want", [
    ("1. 2027. 3. 18.(목) 가상 공유회를 개최하고자 합니다.",
     "1\\. 2027\\. 3\\." + G + " 18.(목) 가상 공유회를 개최하고자 합니다."),
    ("2. 3. 18.(목) 가상 행사", "2\\. 3\\." + G + " 18.(목) 가상 행사"),
    ("3. 10. 5.(화)까지 회신 바랍니다.", "3\\. 10\\." + G + " 5.(화)까지 회신 바랍니다."),
    ("  가. 3. 18.(목) 세부", "가. 3\\." + G + " 18.(목) 세부"),
    ("3. 18.(목) 가상 행사", "3. 18.(목) 가상 행사"),           # 번호 없는 날짜 줄은 그대로
    ("  10. 5.(화)까지", "  10. 5.(화)까지"),
    ("4. 가상 마지막 항목.", "4\\. 가상 마지막 항목."),
])
def test_letter_numbering_items_starting_with_date(src, want):
    assert mdp.letter_numbering(src) == want


VENUE_DATE_ITEMS = (
    "# 가상 장소 신청 정리\n\n□ 사용 목적: 2027학년도 가상 연구성과 공유회 및 협업 과제 발굴 워크숍 개최\n\n"
    "## 협조 공문 초안\n\n수신  가상시설팀장\n\n1. 2027. 3. 18.(목) 가상 공유회를 개최하고자 합니다.\n"
    "2. 3. 18.(목) 가상 행사\n3. 10. 5.(화)까지 회신 바랍니다.\n4. 가상 마지막 항목.\n"
    "  마. 사용 목적: 2027학년도 가상 연구성과 공유회 및 협업 과제 발굴 워크숍 개최  끝.\n"
)


@pytest.mark.exporter
def test_export_venue_letter_date_items_and_box_warning(tmp_path):
    """실제 kordoc: 날짜로 시작하는 공문 항목이 번호를 지키고, 정리 쪽 □ 줄 넘침 경고는 남는다."""
    import re
    import zipfile

    from app.exporter import kordoc as kd
    from app.exporter.service import ExportOptions, export_document
    try:
        k = kd.Kordoc.locate()
    except kd.ExporterError as e:
        pytest.skip(f"내보내기 도구 없음(Node·kordoc): {e}")
    res = export_document(VENUE_DATE_ITEMS, tmp_path, ExportOptions(module_id="venue", stem="v", formats=["hwpx"]),
                          kordoc=k)
    main = next(f for f in res.files if f.format == "hwpx" and f.role == "main")
    assert any("사용 목적: 2027학년도" in w for w in main.warnings)
    sec = zipfile.ZipFile(main.path).read("Contents/section0.xml").decode("utf-8")
    paras = []
    for p in re.findall(r"<hp:p\b.*?</hp:p>", sec, flags=re.S):
        t = re.sub(r"<hp:tab[^>]*/>", "\t", p)
        paras.append(re.sub(r"<[^>]+>", "", "".join(re.findall(r"<hp:t>(.*?)</hp:t>", t, flags=re.S))))
    for want in ("1.\t2027. 3. 18.(목) 가상 공유회", "2.\t3. 18.(목) 가상 행사", "3.\t10. 5.(화)까지",
                 "4.\t가상 마지막 항목."):
        assert any(x.startswith(want) for x in paras), want
    assert G not in sec
