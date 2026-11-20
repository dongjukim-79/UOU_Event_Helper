"""5단계 화면 갈래 B(만족도·전자서명 화면)가 API 층·백엔드 규칙과 맞는지 본다.

프런트에는 시험 도구가 없어(빌드만) 3·4단계 화면 시험처럼 두 갈래로 본다.
1. 순수 도우미(frontend/src/pages/stage5/logicB.ts)를 esbuild로 묶어 node로 돌리고 백엔드 함수 결과와 맞춘다:
   척도 라벨(survey.LABEL_SETS), 문항 번호 매기기(assign_ids)·번호 규칙(input_findings), 100점 환산(score100),
   수식 무력화(textsafe.neutralize_formula, R18), 대조 고치기 규칙(esign._check_staff_target), KST 일시 변환.
   node·esbuild가 없으면 건너뛴다.
2. 원본 글 대조: 화면이 부르는 api.<함수>가 api.ts에 있고 맡은 흐름을 부르는가, '준비 중' 자리가 남지 않았는가,
   HTML 주입·브라우저 저장·console·자동 주기 확인이 없는가, 서명 그림은 서버 PNG <img>로만 보는가,
   개인 링크·주관식 원문을 화면 상태 밖에 두지 않는가, 구글 쪽 전부 지우기는 확인 문구를 쳐야 하는가,
   증빙 표시는 재원 확인 기록이 있을 때만 고를 수 있는가, B 전용 CSS가 정의된 토큰만 쓰는가.
"""
from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.attendee import esign as es
from app.attendee import survey as sv
from app.contracts import EsignInputs, SurveyInputs, SurveyQuestion
from app.events.schema import Event
from app.textsafe import neutralize_formula

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
SRC = FRONT / "src"
S5 = SRC / "pages" / "stage5"
API_TS = (SRC / "api.ts").read_text(encoding="utf-8")
ESBUILD = FRONT / "node_modules" / ".bin" / "esbuild"
NODE = shutil.which("node") or (str(Path.home() / ".local/bin/node") if (Path.home() / ".local/bin/node").exists() else None)

B_FILES = ["EsignPage.tsx", "EsignRecords.tsx", "SurveyPage.tsx", "SurveyQuestions.tsx", "SurveyResults.tsx",
           "SurveyImport.tsx", "commonB.tsx", "logicB.ts"]
PAGES = {
    "EsignPage.tsx": ["getEsignRecords", "getEsignLinks", "getEsignPersonalLinks", "getRoster", "startEsignExport",
                      "postEsignEvidence"],
    "EsignRecords.tsx": ["startEsignPull", "updateEsignRecord", "esignCheckin", "rosterCheckin", "getRoster",
                         "purgeAttendeeRemote"],
    "SurveyPage.tsx": ["getSurveyPull", "startSurveyPull", "purgeAttendeeRemote"],
    "SurveyQuestions.tsx": ["surveyBank", "surveyTemplate", "checkSurveyQuestions"],
    "SurveyResults.tsx": ["getSurveySummary", "refreshSurveySummary", "getSurveyFreeText", "saveSurveyFreeText",
                          "startSurveySummarize", "exportSurvey"],
    "SurveyImport.tsx": ["uploadSurveyFile", "previewSurveyImport", "commitSurveyImport", "cancelSurveyImport"],
    "commonB.tsx": ["getAttendeeInputs", "saveAttendeeInputs"],
}

KST = timezone(timedelta(hours=9))
NOW = datetime(2026, 12, 12, 10, 0, tzinfo=KST)
EVENT = {
    "title": "2026 가상 연구성과 공유회", "kind": "공유회", "purpose": "학내 연구성과 공유",
    "starts_at": "2026-12-04T14:00:00+09:00", "ends_at": "2026-12-04T16:30:00+09:00",
    "venue": {"name": "가상관 101호"}, "organizer": {"department": "가상연구지원팀"},
    "program": [
        {"start": "14:00", "end": "14:10", "title": "개회·인사말씀", "owner": "가상일", "section": "1부"},
        {"start": "14:10", "end": "14:50", "title": "성과 발표", "owner": "가상이", "topic": "가상 소재 연구 성과"},
        {"start": "15:00", "end": "15:40", "title": "특강", "owner": "가상삼"},
        {"start": "16:20", "end": "16:30", "title": "폐회"},
    ],
}


def src(name: str) -> str:
    return (S5 / name).read_text(encoding="utf-8")


def code_only(text: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", text)


def api_functions() -> set[str]:
    body = API_TS[API_TS.index("export const api = {"):]
    return set(re.findall(r"^\s{2}(\w+):\s*(?:async\s*)?(?:<[^>]*>)?\(", body, re.M))


# =============================================================================
# 1. 순수 도우미를 node로 돌려 백엔드와 맞춘다
# =============================================================================

def _event() -> Event:
    return Event.model_validate({**EVENT, "id": "ev_test0001", "created_at": NOW, "updated_at": NOW})


@pytest.fixture(scope="module")
def sample():
    built = sv.build_questions(_event(), "event7", session=True, bank=["difficulty", "next_topic"])
    raw = [q.model_dump() for q in built]
    for q in raw:
        q["id"] = ""
    random.Random(7).shuffle(raw)
    # 척도가 아닌데 low_reason이 켜진 문항(번호 매기기가 꺼야 함)
    raw.append({"id": "", "kind": "text", "label": "가상 의견", "group": "", "options": [], "low_reason": True,
                "source": "user"})
    id_cases = [
        [("scale5", "s1"), ("scale5", "s2"), ("text", "t1")],
        [("scale5", "s1"), ("scale5", "s1")],
        [("text", "s1")],
        [("scale5", "t1")],
        [("choice", "t1"), ("scale5", "s100")],
        [("scale5", "s9"), ("choice", "t3")],
    ]
    neutral = ["=1+1", " =1", "＝1", "＋1", "\n=1", "\t1", "'=1", "가상01", " 가상", "-", "@x", "", "가상\t둘"]
    return {"raw": raw, "idCases": [[{"id": i, "kind": k, "label": "x", "group": "", "options": [],
                                      "low_reason": False, "source": "user"} for k, i in case] for case in id_cases],
            "neutral": neutral}


ENTRY = r"""
import * as u from '%(logic)s'
const D = %(data)s
const rec = (rid, match, extra = {}) => ({ rid, root: rid, supersedes: null, access: 'shared', ref: null, name: '가상', affiliation: '',
  position: '', signed_at: '2026-12-04T14:0' + rid.slice(-1) + ':00+09:00', png_sha256: 'h', png_file: 'sig_' + rid + '.png', match,
  match_method: 'auto', affiliation_differs: false, attendee_id: null, history: [], reflected: false, ...extra })
const records = [rec('r3', 'matched', { affiliation_differs: true, attendee_id: 'a_1' }), rec('r1', 'matched', { reflected: true, attendee_id: 'a_2' }),
  rec('r2', 'offlist'), rec('r4', 'check'), rec('r5', 'dup')]
const out = {
  labels: u.SURVEY_LABEL_SETS,
  assigned: u.assignIds(D.raw),
  idsOk: D.idCases.map((c) => u.idsOk(c)),
  cleaned: u.cleanQuestions([...D.raw.slice(0, 3), { id: 'zz', kind: 'choice', label: '  가상 고르기  ', group: ' 묶음 ', options: [' 가 ', '', '나', '가', '다,라'], low_reason: true, source: 'user' },
    { id: 'q', kind: 'text', label: 'x'.repeat(130), group: '', options: ['남은 선택지'], low_reason: false, source: 'user' }]),
  newScale: u.withNewQuestion(u.assignIds(D.raw), 'scale5').map((q) => [q.id, q.kind, q.label]),
  newText: u.withNewQuestion(u.assignIds(D.raw), 'text').map((q) => [q.id, q.kind]),
  moved: [u.moveItem([1, 2, 3], 0, 2), u.moveItem([1, 2, 3], 2, 5)],
  split: u.splitOptions(' 가 , 나\n\n가\n다 '),
  score: [4.5, 3, 1, 5, 4.2, 2.6].map((m) => [u.score100(m, 'mean_over_5'), u.score100(m, 'linear_1_5')]),
  scoreNull: u.score100(null, 'mean_over_5'),
  pct: [u.freqPercents([1, 0, 2, 3, 4]), u.freqPercents([]), u.freqPercents([0, 0, 0, 0, 3])],
  bars: [u.barSegments([1, 0, 2, 3, 4], 360), u.barSegments([0, 0, 0, 0, 0], 360), u.barSegments([1, 1, 1], 100)],
  fmt: [u.fmt2(4.456), u.fmt2(null), u.fmtRate(0.4567), u.fmtRate(1.2), u.fmtRate(null)],
  local: [u.toLocalInput('2026-12-04T14:00:00+09:00'), u.toLocalInput('2026-12-04T05:00:00Z'), u.toLocalInput('2026-12-04T14:00:30.5+09:00'),
          u.toLocalInput(''), u.toLocalInput('엉터리'), u.toLocalInput('2026-12-04T00:30:00+00:00')],
  fromLocal: [u.fromLocalInput('2026-12-04T14:00'), u.fromLocalInput(''), u.fromLocalInput('2026-12-04')],
  hhmm: [u.hhmmKst('2026-12-04T05:07:00Z'), u.stampKst('2026-12-04T14:05:00+09:00')],
  neutral: D.neutral.map((v) => u.neutralizeCell(v)),
  tsv: u.personalLinksTsv({ a_2: 'https://example.com/s?2', a_1: 'https://example.com/s?1', a_x: 'https://example.com/s?x' },
    [{ id: 'a_1', name: '=가상일', affiliation: '가상학과' }, { id: 'a_2', name: '가상이', affiliation: '' }, { id: 'a_3', name: '가상삼', affiliation: '' }]),
  filters: Object.fromEntries(Object.keys(u.RECORD_FILTER_LABELS).map((k) => [k, u.filterRecords(records, k).map((r) => r.rid)])),
  counts: u.recordFilterCounts(records),
  sorted: u.sortRecords(records).map((r) => r.rid),
  problems: [['matched', null], ['matched', 'a_1'], ['offlist', 'a_1'], ['offlist', null], ['check', null], ['check', 'a_1'], ['dup', 'a_1']]
    .map(([m, a]) => u.matchUpdateProblem(m, a)),
  preselect: u.preselectCandidates([{ attendee_id: 'a_1', reflected: false }, { attendee_id: 'a_2', reflected: true }, { attendee_id: 'a_3', reflected: false, already_checked_in: true }]),
  marks: u.checkinMarks({ a_1: true, a_2: false, a_3: true }),
  mapping: u.mappingOptions(u.assignIds(D.raw)).map((o) => o.value),
  limits: [u.SURVEY_MAX_QUESTIONS, u.SURVEY_WARN_QUESTIONS, u.SURVEY_LABEL_MAX],
}
console.log(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def js(sample, tmp_path_factory):
    if not NODE or not ESBUILD.exists():
        pytest.skip("node 또는 frontend/node_modules의 esbuild가 없습니다")
    d = tmp_path_factory.mktemp("stage5_screens_b_js")
    entry = d / "entry.mjs"
    entry.write_text(ENTRY % {"logic": (S5 / "logicB.ts").as_posix(), "data": json.dumps(sample, ensure_ascii=False)},
                     encoding="utf-8")
    bundle = d / "bundle.mjs"
    subprocess.run([str(ESBUILD), str(entry), "--bundle", "--format=esm", "--platform=node", "--log-level=error",
                    f"--outfile={bundle}"], check=True, cwd=FRONT, timeout=60)
    r = subprocess.run([NODE, str(bundle)], check=True, capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout)


def test_scale_labels_match_backend(js):
    assert {k: tuple(v) for k, v in js["labels"].items()} == sv.LABEL_SETS


def test_assign_ids_matches_backend(js, sample):
    expected = [q.model_dump() for q in sv.assign_ids(SurveyQuestion.model_validate(q) for q in sample["raw"])]
    assert js["assigned"] == expected
    # 결과는 백엔드 번호 규칙 검사를 지난다
    inputs = SurveyInputs(questions=[SurveyQuestion.model_validate(q) for q in js["assigned"]])
    assert not [f for f in sv.input_findings(inputs) if "번호" in f.message]


def test_id_rule_matches_backend_check(js, sample):
    for case, ok in zip(sample["idCases"], js["idsOk"]):
        inputs = SurveyInputs(questions=[SurveyQuestion.model_validate(q) for q in case])
        backend_bad = any("번호" in f.message for f in sv.input_findings(inputs))
        assert ok is (not backend_bad), case


def test_clean_questions_are_valid_backend_questions(js):
    qs = [SurveyQuestion.model_validate(q) for q in js["cleaned"]]
    inputs = SurveyInputs(questions=qs)
    assert not [f for f in sv.input_findings(inputs) if "번호" in f.message or "선택지" in f.message]
    choice = next(q for q in qs if q.kind == "choice")
    assert choice.options == ["가", "나", "다", "라"] and choice.label == "가상 고르기" and choice.group == "묶음"
    assert not choice.low_reason                           # 척도가 아니면 이유 칸 끔
    text = next(q for q in qs if q.label.startswith("x"))
    assert len(text.label) == sv.LABEL_MAX and text.options == []


def test_new_question_goes_after_last_scale(js):
    kinds = [k for _, k, _ in js["newScale"]]
    last_scale = max(i for i, k in enumerate(kinds) if k == "scale5")
    assert js["newScale"][last_scale][2] == ""             # 새 척도 문항은 마지막 척도 바로 뒤
    assert all(k != "scale5" for k in kinds[last_scale + 1:])
    assert js["newText"][-1][1] == "text"
    ids = [i for i, _ in js["newText"]]
    assert len(set(ids)) == len(ids)


def test_small_helpers(js):
    assert js["moved"] == [[2, 3, 1], [1, 2, 3]]
    assert js["split"] == ["가", "나", "다"]
    assert js["fmt"] == ["4.46", "—", "45.7%", "120.0%", "—"]


def test_score100_matches_backend(js):
    for m, (a, b) in zip([4.5, 3, 1, 5, 4.2, 2.6], js["score"]):
        assert a == sv.score100(m, "mean_over_5")
        assert b == sv.score100(m, "linear_1_5")
    assert js["scoreNull"] is None
    assert js["score"][0] == [90, 87.5]                    # 질문 27: 4.5점에서 두 식이 갈림
    assert sv.FORMULA_TEXT == {"mean_over_5": "평균 ÷ 5 × 100", "linear_1_5": "(평균 − 1) ÷ 4 × 100"}
    assert "mean_over_5: '평균 ÷ 5 × 100'" in API_TS and "linear_1_5: '(평균 − 1) ÷ 4 × 100'" in API_TS


def test_percent_and_bars(js):
    assert js["pct"][0] == [10, 0, 20, 30, 40]
    assert js["pct"][1] == [0, 0, 0, 0, 0] and js["pct"][2] == [0, 0, 0, 0, 100]
    bars, empty, third = js["bars"]
    assert [b["value"] for b in bars] == [1, 3, 4, 5]      # 0건 칸은 뺌
    assert round(bars[-1]["x"] + bars[-1]["w"], 1) == 360  # 끝이 너비에 맞음
    assert empty == []
    assert round(third[-1]["x"] + third[-1]["w"], 1) == 100


def test_kst_datetime_round_trip(js):
    assert js["local"] == ["2026-12-04T14:00", "2026-12-04T14:00", "2026-12-04T14:00", "", "", "2026-12-04T09:30"]
    assert js["fromLocal"] == ["2026-12-04T14:00:00+09:00", None, None]
    # 화면이 보낸 값을 백엔드 입력 모델이 그대로 받는다
    inputs = EsignInputs.model_validate({"window": {"opens_at": js["fromLocal"][0], "closes_at": None}})
    assert inputs.window.opens_at == datetime(2026, 12, 4, 14, 0, tzinfo=KST)
    assert js["hhmm"] == ["14:07", "12. 04. 14:05"]


def test_paste_cells_follow_r18(js, sample):
    """붙여 넣기용 표(개인 링크 목록)도 R18 수식 무력화 규칙을 따른다(칸 안 탭·줄바꿈은 공백)."""
    for raw, got in zip(sample["neutral"], js["neutral"]):
        assert got == re.sub(r"[\t\r\n]+", " ", neutralize_formula(raw)), repr(raw)
    lines = js["tsv"].split("\n")
    assert lines[0] == "성명\t소속\t서명 링크"
    assert lines[1] == "'=가상일\t가상학과\thttps://example.com/s?1"   # 명단 순서, 수식 무력화
    assert lines[2] == "가상이\t\thttps://example.com/s?2"
    assert len(lines) == 3                                  # 링크 없는 사람·명단에 없는 id는 뺌


def test_record_filters(js):
    f = js["filters"]
    assert f["all"] == ["r3", "r1", "r2", "r4", "r5"]
    assert f["matched"] == ["r3", "r1"] and f["offlist"] == ["r2"] and f["check"] == ["r4"] and f["dup"] == ["r5"]
    assert f["affiliation"] == ["r3"] and f["unreflected"] == ["r3"]
    assert js["counts"]["all"] == 5 and js["counts"]["unreflected"] == 1
    assert js["sorted"] == ["r1", "r2", "r3", "r4", "r5"]


def test_match_update_rule_matches_backend(js):
    """화면의 막기 규칙이 esign._check_staff_target과 같다(명단에 있는 사람이라고 보고)."""
    cases = [("matched", None), ("matched", "a_1"), ("offlist", "a_1"), ("offlist", None), ("check", None),
             ("check", "a_1"), ("dup", "a_1")]
    for (m, a), problem in zip(cases, js["problems"]):
        try:
            es._check_staff_target(m, a, {"a_1"})
            backend_ok = True
        except es.EsignError:
            backend_ok = False
        assert (problem is None) is backend_ok, (m, a)


def test_checkin_preselect(js):
    # 아직 반영 안 한 일치 건만 미리 체크(종이 쪽 출석이어도 체크 — 반영해야 기록이 '반영됨')
    assert js["preselect"] == {"a_1": True, "a_2": False, "a_3": True}
    assert js["marks"] == {"a_1": True, "a_3": True}


def test_file_mapping_values_are_backend_targets(js, sample):
    ids = {q["id"] for q in js["assigned"]}
    assert set(js["mapping"]) == ids | {"group", "at", "버림"}
    assert js["limits"] == [sv.MAX_QUESTIONS, sv.WARN_QUESTIONS, sv.LABEL_MAX]


# =============================================================================
# 2. 원본 글 대조
# =============================================================================

@pytest.mark.parametrize("page,need", list(PAGES.items()))
def test_screens_call_existing_api_functions(page, need):
    used = set(re.findall(r"\bapi\.(\w+)\(", src(page)))
    assert used - api_functions() == set(), f"{page}가 api.ts에 없는 함수를 부릅니다"
    assert set(need) <= used, f"{page}가 맡은 흐름의 함수를 부르지 않습니다: {set(need) - used}"


@pytest.mark.parametrize("name", B_FILES)
def test_no_placeholder_html_storage_or_polling(name):
    text = src(name)
    code = code_only(text)
    assert "AttendeePlaceholder" not in text
    assert not re.search(r"srcDoc|srcdoc|dangerouslySetInnerHTML|innerHTML\s*=|document\.write|<iframe", text)
    assert not re.search(r"localStorage|sessionStorage|indexedDB|console\.|history\.(push|replace)State", code)
    assert "setInterval" not in code                       # 자동 주기 확인 없음(질문 11)


def test_pages_are_wired_through_frame():
    for name, module in (("EsignPage.tsx", "esign"), ("SurveyPage.tsx", "survey")):
        text = src(name)
        assert f"useAttendeePage(eventId, '{module}')" in text
        assert f"useInputsEditor(eventId, '{module}'" in text
        assert f'module="{module}"' in text and "<PageFrame" in text
    # 입력 저장은 CAS(base_sha256)
    assert "base_sha256: view.saved ? view.sha256 : null" in src("commonB.tsx")


def test_signature_images_only_as_server_png():
    """서명 그림은 서버 PNG(no-store)를 <img>로만 — 받아 화면 상태·파일로 두지 않는다."""
    text = src("EsignRecords.tsx")
    assert re.search(r"<img[^>]*src=\{esignSigUrl\(eventId, r\.rid\)\}", text)
    for name in B_FILES:
        code = code_only(src(name))
        assert "createObjectURL" not in code and "FileReader" not in code, name
        assert code.count("esignSigUrl(") == (1 if name == "EsignRecords.tsx" else 0), name


def test_personal_links_fetched_only_to_copy():
    """개인 서명 링크(no-store)는 [목록 복사] 때만 받고 화면 상태에 두지 않는다."""
    text = code_only(src("EsignPage.tsx"))
    body = text[text.index("const copyPersonal"):]
    body = body[: body.index("\n  }\n")]
    assert "api.getEsignPersonalLinks(eventId)" in body and "personalLinksTsv(" in body
    assert not re.search(r"\bset[A-Z]\w*\(", body)
    assert text.count("getEsignPersonalLinks") == 1


def test_free_text_stays_in_screen_state():
    """주관식 원문은 화면 상태에만(no-store) — 내려받기 단추를 주지 않고, 원문 시트는 private/ 경로만 알린다."""
    text = src("SurveyResults.tsx")
    assert "api.getSurveyFreeText(eventId)" in text
    priv = text[text.index("result.private_files.map"):]
    priv = priv[: priv.index("))}")]
    assert "FetchButton" not in priv and "surveyFileUrl" not in priv
    # 요약은 설정에서 고른 AI 공급자로(D3 — 학내 전용 제한 없음), 사람이 확정
    assert "온프레미스" not in text and "학내" not in text and "masked_counts" not in text
    assert "요약 확정" in text and "saveSurveyFreeText(eventId, text)" in text
    # 발표자 이름은 기본 끔(국외 보관)
    q = src("SurveyQuestions.tsx")
    assert "useState(false)" in q[q.index("const [presenter"):q.index("const [presenter") + 60]


def test_remote_purge_needs_typed_phrase():
    for name in ("SurveyPage.tsx", "EsignRecords.tsx"):
        text = src(name)
        assert "purgeAttendeeRemote(eventId," in text and "all: true, confirm: purgeConfirmText(pageId)" in text
        assert "confirmPhrase={purgeConfirmText(pageId)}" in text


def test_evidence_only_with_funding_ack():
    """질문 17·18: 증빙용은 그 재원 구분의 확인 기록이 있을 때만 고를 수 있고, 증빙용 PDF도 용도가 증빙일 때만."""
    text = src("EsignPage.tsx")
    assert "acks.find((a) => a.funding_kind === ev.funding_kind)" in text
    assert "disabled={p === 'evidence' && !ack}" in text
    assert "purpose !== 'evidence'" in text and "start('evidence')" in text
    # 백엔드 관문과 같은 판정(설정 확인 기록 재원 구분)
    assert es.has_ack.__code__.co_names  # 함수가 있다


def test_form_limits_match_contract():
    text = src("EsignPage.tsx")
    f = EsignInputs.model_fields["kiosk_idle_sec"]
    lo = next(m.ge for m in f.metadata if hasattr(m, "ge"))
    hi = next(m.le for m in f.metadata if hasattr(m, "le"))
    blk = text[text.index('label="현장 모드 무입력 초기화(초)"'):]
    blk = blk[: blk.index("/>")]
    assert f"min={{{lo}}}" in blk and f"max={{{hi}}}" in blk
    assert "ESIGN_ORDERS.map" in text
    assert list(EsignInputs.model_fields["order"].annotation.__args__) == ["명단 순", "소속별", "가나다"]
    assert "export const ESIGN_ORDERS = ['명단 순', '소속별', '가나다'] as const" in API_TS


def test_pick_server_keys_cover_backend_server_fields():
    """증빙 표시·서버 재기록 뒤 draft에 덮어 맞추는 칸(pickServer)이 PUT이 덮지 않는 칸과 같아야 한다 — 빠지면
    [개인 링크 판 올리기] 뒤 왼쪽 입력이 가짜 '고침 있음'이 된다."""
    from app.attendee import pages as pg
    text = code_only(src("commonB.tsx"))
    blk = text[text.index("function pickServer"):]
    blk = blk[: blk.index("]")]
    keys = set(re.findall(r"'(\w+)'", blk))
    want = set(pg.SERVER_FIELDS)
    for m in pg.COMMON_MODULES:
        want |= set(pg.EXTRA_SERVER_FIELDS.get(m, ()))
    assert "link_version" in want
    assert keys == want


def test_checkin_sends_esign_source_for_offlist():
    text = src("EsignRecords.tsx")
    assert "onsite_source: 'esign'" in text and "onsite_rids: adds.map((o) => o.rid)" in text
    assert "isRosterConflict(e)" in text


def test_kiosk_link_opens_without_opener():
    text = src("EsignPage.tsx")
    assert re.search(r'href=\{kiosk\} target="_blank" rel="noopener noreferrer"', text)


def test_b_css_uses_defined_tokens():
    styles = (SRC / "styles.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[\w-]+)\s*:", styles))
    used = set(re.findall(r"var\((--[\w-]+)\)", (S5 / "stage5B.css").read_text(encoding="utf-8")))
    assert used and used - defined == set()
    assert "import './stage5B.css'" in src("commonB.tsx")
