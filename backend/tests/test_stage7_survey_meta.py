"""7단계 survey-meta 갈래 시험(docs/stage7-design.md 1-3·2-1·6-1·8장 '메타 요약'·'반올림', 11-4 P-1·P-2·P-5).

- P-5: 만족도 메타 요약(SurveyArtifactSummary)·해시 규칙·문항 상대 구분·경고, 디스패처 이전(app.artifacts_meta),
  사사오입(질문 22).
- P-2: 모집 동의 문구 틀의 이용 목적에 '결과 보고(학내)'.
- P-1: kordoc 4.24.80 Markdown 이미지 → HWPX(지어낸 그림, Node·kordoc이 없으면 건너뜀).

값은 모두 지어낸 것이다(가상NN). 행사 폴더는 임시 폴더다.
"""
from __future__ import annotations

import json
import struct
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import artifacts_meta as am
from app import numbers
from app.accounting import meta as acc_meta
from app.attendee import config as page_config
from app.attendee import gas
from app.attendee import survey as sv
from app.contracts import SurveyArtifactSummary, SurveyInputs, SurveyQuestion, SurveyQuestionStat
from app.docs import stale
from app.docs import store as ds
from app.modules import registry
from app.privacy import roster_path

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 12, 10, 0, tzinfo=KST)
LATER = NOW + timedelta(hours=3)


def _inputs(target: float | None = None) -> SurveyInputs:
    return SurveyInputs(target_score=target, questions=[
        SurveyQuestion(id="s1", kind="scale5", label="전반 만족"),
        SurveyQuestion(id="s2", kind="scale5", label="내용 유익"),
        SurveyQuestion(id="s3", kind="scale5", label="진행 시간"),
        SurveyQuestion(id="s4", kind="scale5", label="장소 편의"),
        SurveyQuestion(id="s5", kind="scale5", label="안내 충분"),
        SurveyQuestion(id="t1", kind="text", label="하고 싶은 말"),
    ])


def _resp(i: int, answers: dict) -> sv.SurveyResponse:
    return sv.SurveyResponse(rid=f"Rid{i:019d}", source="webapp", at=NOW, answers=answers)


def _responses(n: int = 8) -> list[sv.SurveyResponse]:
    # s1 5점, s2 4.5, s3 4, s4 3, s5 2 근처(문항 평균 서로 다름)
    return [_resp(i, {"s1": 5, "s2": 4 + (i % 2), "s3": 4, "s4": 3, "s5": 2, "t1": "가상 의견"}) for i in range(n)]


def _roster(folder: Path, checked: int, total: int | None = None) -> None:
    p = roster_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"id": f"a_{i:012d}", "name": f"가상{i:02d}", "checked_in": i < checked} for i in range(total or checked)]
    p.write_text(json.dumps({"format": 1, "revision": 1, "attendees": rows}, ensure_ascii=False), encoding="utf-8")


def _seed(folder: Path, inputs: SurveyInputs, responses, *, attendees: int | None = None, now=NOW) -> None:
    p = sv.inputs_path(folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(inputs.model_dump_json(), encoding="utf-8")
    sv.write_summary(folder, sv.compute_summary(inputs, responses, now=now, attendees=attendees))


# =============================================================================
# 반올림(질문 22)
# =============================================================================

@pytest.mark.parametrize("v,nd,want", [
    (0.8125, 3, 0.813), (2.675, 2, 2.68), (90.25, 1, 90.3), (4.445, 2, 4.45), (0.5, 0, 1.0), (1.5, 0, 2.0),
    (-0.125, 2, -0.13), (3, 1, 3.0), (None, 1, None), (float("nan"), 1, None), (float("inf"), 1, None),
])
def test_round_half_up(v, nd, want):
    assert numbers.round_half_up(v, nd) == want


def test_ratio_is_decimal_division():
    assert numbers.ratio(13, 16) == 0.813          # 0.8125 — 은행가 반올림이면 0.812
    assert numbers.ratio(1, 8, 2) == 0.13
    assert numbers.ratio(5, 0) is None and numbers.ratio(None, 3) is None and numbers.ratio(3, None) is None
    assert numbers.ratio(0, 7) == 0.0


def test_survey_rounding_is_half_up():
    assert sv._r(0.8125, 3) == 0.813 and sv._r(None, 2) is None
    # 100점: 십진 계산 — (3.01 − 1) ÷ 4 × 100 = 50.25(부동소수로는 50.2499…)
    assert sv.score100(3.01, "linear_1_5") == 50.3
    assert sv.score100(4.01, "linear_1_5") == 75.3 and sv.score100(4.05, "linear_1_5") == 76.3
    assert sv.score100(4.5, "mean_over_5") == 90.0 and sv.score100(4.5, "linear_1_5") == 87.5
    assert sv.score100(None, "linear_1_5") is None
    with pytest.raises(sv.SurveyError):
        sv.score100(4.0, "nope")
    inp = SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="전반 만족")])
    s = sv.compute_summary(inp, [_resp(i, {"s1": 4}) for i in range(13)], now=NOW, attendees=16)
    assert s.response_rate == 0.813
    # 문항 평균: 1·2·2·3·3·3·3·4 → 21/8 = 2.625 → 2.63(은행가 반올림이면 2.62)
    s2 = sv.compute_summary(inp, [_resp(i, {"s1": v}) for i, v in enumerate([1, 2, 2, 3, 3, 3, 3, 4])], now=NOW,
                            attendees=None)
    assert s2.questions[0].mean == 2.63 and s2.mean5 == 2.63


def test_saved_rate_is_recomputed_on_read_even_with_same_attendance():
    """응답률은 배포 즉시(읽을 때 다시 계산) — 옛 은행가 반올림으로 저장된 0.812도 0.813으로 읽힌다."""
    inp = SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="전반 만족")])
    saved = sv.compute_summary(inp, [_resp(i, {"s1": 4}) for i in range(13)], now=NOW, attendees=16)
    old = saved.model_copy(update={"response_rate": 0.812})
    cur = sv.with_current_attendees(old, 16)
    assert cur.response_rate == 0.813 and cur.findings == old.findings and cur.attendees == 16
    assert sv.with_current_attendees(saved, 16) is saved   # 이미 맞으면 그대로


def test_low_rate_message_uses_half_up():
    msgs = [f.message for f in sv.attendance_findings(23, 80)]     # 28.75% → 28.8%
    assert any("응답률 28.8%" in m for m in msgs)


# =============================================================================
# 메타 요약(P-5, 질문 16)
# =============================================================================

def test_artifact_summary_empty_and_broken(tmp_path):
    s = sv.artifact_summary(tmp_path)
    assert isinstance(s, SurveyArtifactSummary) and s.summary_sha256 is None and s.responses == 0
    sv.summary_path(tmp_path).parent.mkdir(parents=True)
    sv.summary_path(tmp_path).write_text("{깨짐", encoding="utf-8")
    b1 = sv.artifact_summary(tmp_path)
    assert b1.responses == 0 and b1.summary_sha256 and len(b1.summary_sha256) == 64
    sv.summary_path(tmp_path).write_text("{또 깨짐", encoding="utf-8")
    assert sv.artifact_summary(tmp_path).summary_sha256 != b1.summary_sha256   # 깨진 채 바뀌어도 바뀜


def test_artifact_summary_values_and_no_raw_text(tmp_path):
    _roster(tmp_path, checked=10, total=12)
    _seed(tmp_path, _inputs(target=4.0), _responses(8), attendees=10)
    s = sv.artifact_summary(tmp_path)
    assert s.responses == 8 and s.attendees == 10 and s.response_rate == 0.8
    assert s.mean5 == 3.7 and s.score100 == 74.0 and s.score100_formula == "mean_over_5"
    assert s.target_score == 4.0 and s.target_met is False
    assert s.warnings == []
    assert [q.id for q in s.questions] == ["s1", "s2", "s3", "s4", "s5"]   # 척도만, 문항 틀 순서
    assert {q.id: q.group for q in s.questions} == {"s1": "높음", "s2": "높음", "s3": "중간", "s4": "낮음", "s5": "낮음"}
    assert s.questions[0].label == "전반 만족" and s.questions[0].mean == 5.0
    dumped = s.model_dump_json()
    assert "가상 의견" not in dumped and "가상0" not in dumped and "by_group" not in dumped
    assert s.summary_sha256 == am.summary_digest(s)


def test_artifact_summary_uses_current_target(tmp_path):
    _seed(tmp_path, _inputs(target=None), _responses(8), attendees=None)
    assert sv.artifact_summary(tmp_path).target_met is None
    p = sv.inputs_path(tmp_path)
    p.write_text(_inputs(target=3.5).model_dump_json(), encoding="utf-8")
    s = sv.artifact_summary(tmp_path)
    assert s.target_score == 3.5 and s.target_met is True


def test_artifact_summary_broken_inputs_falls_back(tmp_path):
    _seed(tmp_path, _inputs(), _responses(8))
    sv.inputs_path(tmp_path).write_text("{깨짐", encoding="utf-8")
    s = sv.artifact_summary(tmp_path)
    assert s.responses == 8 and s.target_score is None
    assert [q.label for q in s.questions] == ["s1", "s2", "s3", "s4", "s5"]   # 이름 대신 id


def test_hash_stable_on_reaggregation_and_changes_on_new_response(tmp_path):
    _seed(tmp_path, _inputs(), _responses(8), attendees=None, now=NOW)
    h1 = sv.artifact_summary(tmp_path).summary_sha256
    # 같은 응답으로 다시 집계(집계 시각·검사만 다름) → 해시 같음
    _seed(tmp_path, _inputs(), _responses(8), attendees=None, now=LATER)
    assert sv.artifact_summary(tmp_path).summary_sha256 == h1
    # findings만 바뀐 집계 → 해시 같음
    saved = sv.read_summary(tmp_path)
    sv.write_summary(tmp_path, saved.model_copy(update={"findings": []}))
    assert sv.artifact_summary(tmp_path).summary_sha256 == h1
    # 응답 하나 추가 → 해시 바뀜
    _seed(tmp_path, _inputs(), _responses(9), attendees=None, now=LATER)
    assert sv.artifact_summary(tmp_path).summary_sha256 != h1


def test_hash_changes_when_attendance_changes_rate(tmp_path):
    _seed(tmp_path, _inputs(), _responses(8), attendees=None)
    _roster(tmp_path, checked=10)
    h10 = sv.artifact_summary(tmp_path).summary_sha256
    _roster(tmp_path, checked=16)
    s16 = sv.artifact_summary(tmp_path)
    assert s16.response_rate == 0.5 and s16.summary_sha256 != h10


def test_warnings_are_outside_hash():
    base = SurveyArtifactSummary(responses=3, attendees=2, response_rate=1.5)
    warned = base.model_copy(update={"warnings": ["부풀리기 의심", "응답 적음"]})
    assert am.summary_digest(base) == am.summary_digest(warned)
    assert am.summary_digest(base) != am.summary_digest(base.model_copy(update={"responses": 4}))


@pytest.mark.parametrize("responses,attendees,want", [
    (12, 10, ["부풀리기 의심"]),          # 응답 > 출석
    (4, None, ["응답 적음"]),              # 응답 < 5
    (8, 30, ["응답 적음"]),                # 응답률 26.7% < 30%
    (3, 2, ["부풀리기 의심", "응답 적음"]),
    (9, 30, []),                           # 30% 딱 — 적음 아님
    (8, None, []),                         # 출석 반영 전: 응답 수만 본다
])
def test_summary_warnings(responses, attendees, want, tmp_path):
    inp = SurveyInputs(questions=[SurveyQuestion(id="s1", kind="scale5", label="전반 만족")])
    s = sv.compute_summary(inp, [_resp(i, {"s1": 4}) for i in range(responses)], now=NOW, attendees=attendees)
    assert sv.summary_warnings(s) == want


def test_warning_carried_into_artifact_summary(tmp_path):
    _roster(tmp_path, checked=5)
    _seed(tmp_path, _inputs(), _responses(8), attendees=5)
    assert sv.artifact_summary(tmp_path).warnings == ["부풀리기 의심"]


# ---- 문항 상대 구분(질문 9) ------------------------------------------------------------

def _rank(means: list[float | None]) -> dict[str, str]:
    inp = SurveyInputs(questions=[SurveyQuestion(id=f"s{i + 1}", kind="scale5", label=f"문항{i + 1}")
                                  for i in range(len(means))])
    summ = sv.compute_summary(inp, [], now=NOW, attendees=None).model_copy(update={"questions": [
        SurveyQuestionStat(id=f"s{i + 1}", n=0 if m is None else 5, mean=m) for i, m in enumerate(means)]})
    return {r.id: r.group for r in sv.question_ranks(summ, inp)}


def test_rank_top2_bottom2():
    assert _rank([4.1, 4.8, 3.9, 4.5, 3.2, 4.0]) == {"s1": "중간", "s2": "높음", "s3": "낮음", "s4": "높음",
                                                      "s5": "낮음", "s6": "중간"}


def test_rank_small_counts():
    assert _rank([4.0]) == {"s1": "중간"}
    assert _rank([4.0, 3.0]) == {"s1": "높음", "s2": "낮음"}
    assert _rank([4.0, 3.5, 3.0]) == {"s1": "높음", "s2": "중간", "s3": "낮음"}


def test_rank_ties_at_boundary_are_middle():
    assert _rank([4.0, 4.0, 4.0, 4.0]) == {f"s{i}": "중간" for i in range(1, 5)}
    # 높음 둘째(4.5)와 중간 첫째(4.5)가 같으면 4.5는 모두 중간
    assert _rank([4.8, 4.5, 4.5, 3.0, 2.0]) == {"s1": "높음", "s2": "중간", "s3": "중간", "s4": "낮음", "s5": "낮음"}


def test_rank_none_mean_is_middle_and_excluded():
    assert _rank([None, 4.5, 3.0, None]) == {"s1": "중간", "s2": "높음", "s3": "낮음", "s4": "중간"}


def test_rank_skips_non_scale_questions(tmp_path):
    _seed(tmp_path, _inputs(), _responses(8))
    assert "t1" not in {q.id for q in sv.artifact_summary(tmp_path).questions}


# =============================================================================
# 디스패처 이전(질문 16)
# =============================================================================

def test_dispatcher_moved_and_old_path_reexports():
    assert acc_meta.read_artifact_meta is am.read_artifact_meta
    assert acc_meta.summary_sha is am.summary_sha and acc_meta.summary_digest is am.summary_digest
    assert {"survey", "retro"} <= registry.META_ONLY_ARTIFACTS
    assert set(am.readers()) == set(registry.META_ONLY_ARTIFACTS)


def test_dispatch_survey_and_retro(tmp_path):
    s = am.read_artifact_meta(tmp_path, "survey")
    assert isinstance(s, SurveyArtifactSummary) and s.summary_sha256 is None
    r = am.read_artifact_meta(tmp_path, "retro")
    assert r.summary_sha256 is None
    with pytest.raises(ValueError):
        am.read_artifact_meta(tmp_path, "plan")
    _seed(tmp_path, _inputs(), _responses(8))
    assert am.summary_sha(tmp_path, "survey") == sv.artifact_summary(tmp_path).summary_sha256


def test_survey_change_marks_reader_stale(tmp_path):
    """has_current('survey')가 참이 되어 artifact_hashes(바뀜 판정)에 만족도 메타 해시가 들어간다."""
    assert ds.has_current("survey") and ds.has_current("retro")
    assert ds.artifact_sha(tmp_path, "survey") is None
    _seed(tmp_path, _inputs(), _responses(8))
    h = ds.artifact_sha(tmp_path, "survey")
    assert h and h == sv.artifact_summary(tmp_path).summary_sha256

    class M:   # docs/stale._artifacts_stale가 보는 칸만
        artifact_hashes = {"survey": h}
    assert stale._artifacts_stale(tmp_path, M) == []
    _seed(tmp_path, _inputs(), _responses(9), now=LATER)
    assert stale._artifacts_stale(tmp_path, M) == ["survey"]


def test_existing_accounting_hashes_unchanged(tmp_path):
    """이전 뒤에도 회계 요약 해시는 옛 규칙(summary_sha256만 뺀 JSON) 그대로 — 6단계 meta의 바뀜이 새로 뜨지 않는다."""
    import hashlib
    from app.contracts import ReceiptsArtifactSummary
    s = ReceiptsArtifactSummary(count=1, confirmed=1, confirmed_total=1000)
    raw = json.dumps(s.model_dump(mode="json", exclude={"summary_sha256"}), ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"))
    assert am.summary_digest(s) == hashlib.sha256(raw.encode("utf-8")).hexdigest()


# =============================================================================
# P-2 — 모집 동의 문구 틀
# =============================================================================

def test_recruit_consent_purpose_includes_internal_report():
    page = (gas.GAS_DIR / "Page.html").read_text(encoding="utf-8")
    i = page.index("consentBox('c_collect'")
    block = page[i:page.index("]]));", i)]
    assert "'목적', '행사 참가 신청 접수·참석 확인·행사 운영·결과 보고(학내)'" in block
    # 재정지원기관 제출(제3자 제공)은 문구에 넣지 않았다 — Q-R3(담당 부서 확인) 전에는 명단 붙임을 '켬 제안'까지만
    assert "재정지원" not in page
    # 문구를 바꿨으니 판을 올렸다(웹 앱 갱신 필요, 동의 기록의 consent_version도 달라짐)
    assert page_config.CONSENT_TEMPLATE == "consent-2"
    assert gas.PAGE_VERSION >= 2 and gas.file_version("Page.html") == gas.PAGE_VERSION   # 판 3: 행사 소개 화면


def test_consent_version_changes_with_template(monkeypatch):
    c = {"dept": "가상연구지원팀", "contact": "052-000-0000", "google_contact": "", "purge_by_text": "2026. 12. 10.(목)"}
    v2 = page_config.consent_version("recruit", c)
    monkeypatch.setattr(page_config, "CONSENT_TEMPLATE", "consent-1")
    assert page_config.consent_version("recruit", c) != v2


# =============================================================================
# P-1 — kordoc Markdown 이미지 → HWPX(지어낸 그림)
# =============================================================================

def _png(path: Path, w: int, h: int, rgb=(200, 80, 60)) -> None:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


@pytest.mark.exporter
def test_kordoc_embeds_markdown_images_with_image_dir(tmp_path):
    from app.exporter import kordoc as kd
    try:
        k = kd.Kordoc.locate()
    except kd.ExporterError as e:
        pytest.skip(f"내보내기 도구 없음(Node·kordoc): {e}")
    img = tmp_path / "img"
    img.mkdir()
    _png(img / "ph_aaaaaa.png", 640, 480)
    _png(img / "ph_bbbbbb.png", 4000, 3000)
    outside = tmp_path / "outside"
    outside.mkdir()
    _png(outside / "secret.png", 10, 10)
    md = ("# 가상 행사 결과 보고\n\n## 붙임\n\n![개회(가상)](ph_aaaaaa.png)\n\n![큰 사진](ph_bbbbbb.png)\n\n"
          "![밖](../outside/secret.png)\n\n![없음](ph_missing.png)\n")
    out = tmp_path / "r.hwpx"
    k.run(["generate", "-", "-o", str(out), "--json", "--silent", "--preset", "보고서", "--image-dir", str(img)],
          input_text=md)
    assert k.validate(out) == []
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        sec = z.read("Contents/section0.xml").decode("utf-8")
        assert z.read("BinData/ph_aaaaaa.png") == (img / "ph_aaaaaa.png").read_bytes()   # 바이트 그대로(메타 안 걷음)
    assert sec.count("<hp:pic ") == 3                       # 밖 경로(../)는 그림이 아니라 글로 남는다
    assert not any("secret" in n for n in names)
    assert "BinData/ph_missing.png" in names                # 없는 파일은 경고 없이 자리표시 그림(67바이트)
    assert '<hp:curSz width="48000" height="36000"/>' in sec   # 1px = 75 HWPUNIT
    assert '<hp:curSz width="48189" height="36142"/>' in sec   # 본문 폭을 넘으면 본문 폭으로 줄임
    assert "개회(가상)" not in sec                          # 대체 글은 캡션으로 찍히지 않는다
