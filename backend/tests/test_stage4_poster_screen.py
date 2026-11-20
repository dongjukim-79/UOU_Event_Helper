"""4단계 화면 갈래 A(포스터 화면) 시험.

프런트에는 시험 도구가 없어 3단계 화면 시험(test_stage3_screen_a.py)처럼 두 가지로 본다.
1. 순수 도우미(frontend/src/pages/stage4/posterLogic.ts)를 esbuild로 묶어 node로 돌리고, 결과를 백엔드 규칙에 넣어 본다:
   입력 저장 본문(PromoInputs), 문구 표 고침(store.apply_roles), 판형별 덮어쓰기 기본 글자(templates.extract·
   _check_override), 422 promo_fact_leak 칸 짚기(values.find_fact_leaks), 측정 항목 표(checks.promo.ISSUE_RULES),
   기본 콘셉트(values.DEFAULT_CONCEPTS·concepts_for), 미리보기 고르기. node·esbuild가 없으면 건너뛴다.
2. 화면 원본 글을 읽어 규칙(AI HTML은 글자 칸에만, 브라우저 저장소 안 씀, 준비 중 자리 없음, 쓰는 API)을 대조한다.
값은 모두 지어낸 것(가상NN, 052-000-0000)이다.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.checks import promo as cp
from app.contracts import PromoInputs
from app.promo import contract_check as cc
from app.promo import store as ps
from app.promo import values as pv
from app.promo.sanitize import sanitize
from app.promo.templates import _check_override
from app.promo.templates.blocks import extract, markers_in
from promo_poster_support import GOOD, good_inputs, make_event

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
S4 = FRONT / "src" / "pages" / "stage4"
ESBUILD = FRONT / "node_modules" / ".bin" / "esbuild"
NODE = shutil.which("node")
POSTER_FILES = ["PosterPage.tsx", "PosterInputs.tsx", "PosterVariants.tsx", "PosterCurrent.tsx", "PosterFormats.tsx",
                "posterLogic.ts"]


def _src(name: str) -> str:
    return (S4 / name).read_text(encoding="utf-8")


# ---- 백엔드 쪽 표본 ----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    """GOOD 시안을 대표로 고른 것과 같은 현재본(사실 조각이 행사 값으로 채워짐)."""
    _, event, _ = make_event(tmp_path_factory.mktemp("poster_screen"))
    inputs = good_inputs()
    body, _ = cc.extract_html(GOOD, "stop")
    cur = pv.fill_markers(sanitize(body).html, pv.fact_values(event, inputs))
    roles = [r.model_dump() for r in ps.roles_of(cur)]
    leak_texts = [("행사 성격 한 줄", "12월 10일 가상관 1층 대강당에서 여는 공유회"), ("부제", "오후 14:00 시작"),
                  ("콘셉트 지시", "밝은 초록 바탕")]
    leak = pv.find_fact_leaks(leak_texts, event)
    return {"event": event, "inputs": inputs, "cur": cur, "roles": roles, "leak": leak}


ENTRY = r"""
import * as u from '%(logic)s'
const D = %(data)s
const roles = D.roles
const title0 = roles.find((r) => r.role === 'title' && !r.locked)
const locked = roles.find((r) => r.locked)
const edits = { [u.partKey(title0)]: '바꾼 제목 조각', [u.partKey(locked)]: '잠긴 것을 바꿈' }
const base = {
  brief: '  교직원 생성형 AI 활용 사례 공유 ', brief_confirmed: true, headline: '', subtitle: ' 부제 ', apply_text: '',
  contact: '교무처 052-000-0000', qr_url: '   ', signature: null, show_program: true, show_program_owner: false,
  variants: 9, concept: '', formats: ['a4_p', 'a3_p', 'a4_p'],
}
const sig = { file: 'svg/applied/가상.svg', section: '개편 후', matched: 'user', white: 'none' }
const exp = (format, format_id, at, from_sha256, file) => ({ format, format_id, file, from_sha256, font_sha256: 'f', at, scale: 1, warnings: [] })
const files = [exp('png', 'a4_p', '2026-11-17T01:00:00', 'old', 'p1.png'), exp('png', 'a4_p', '2026-11-17T02:00:00', 'cur', 'p2.png'),
               exp('pdf', 'a4_p', '2026-11-17T03:00:00', 'cur', 'p2.pdf'), exp('png', 'w16x9', '2026-11-17T04:00:00', 'cur', 'w.png')]
const defaults = u.overrideDefaults(D.cur)
const out = {
  payload: u.inputsPayload(base),
  unconfirmed: u.inputsPayload({ ...base, brief: '  ', brief_confirmed: true }),
  same: [u.sameInputs(base, { ...base, brief: '교직원 생성형 AI 활용 사례 공유' }), u.sameInputs(base, { ...base, contact: 'x' })],
  merged: u.mergeImported({ ...base, signature: sig }, { brief: '다른 행사 설명', brief_confirmed: true, headline: '가져온 머리', signature: null, formats: ['w16x9'], variants: 2 }),
  conceptNames: [u.conceptNames('', 4), u.conceptNames('내 지시', 3)],
  concepts: u.DEFAULT_CONCEPTS,
  leak: u.leakFields(D.leakMessage),
  leakFields: u.LEAK_FIELDS,
  groups: u.groupRoles(roles).map((g) => [g.key, g.parts.length]),
  roleEdits: u.roleEdits(roles, edits),
  blank: u.blankEdits(roles, { [u.partKey(title0)]: '  ' }),
  defaults,
  overrideOk: Object.fromEntries(Object.entries(defaults).map(([k, t]) => [k, [u.overrideOk(t, t + ' 더함'), u.overrideOk(t, t.replace(/\{\{[^{}]+\}\}/g, '')), u.overrideOk(t, t + '<b>')]])),
  nested: u.overrideDefaults('<main><p data-role="title">가 &amp; 나<br>다 <span class="fact" data-fact="일시">2026. 12. 10.</span><span data-role="cta">안쪽</span></p><style>p{}</style><p data-role="title">둘째</p><p data-role="cta">  행동\n  문구 </p></main>'),
  issueRules: u.ISSUE_RULES,
  issueLines: [u.issueLine({ check: 'font_small', where: 'title#0', value: 11.25, limit: 16 }), u.issueLine({ check: 'mystery', where: '', value: null, limit: null })],
  counts: u.resultCounts({ issues: [{ check: 'overlap', where: '', value: null, limit: null }, { check: 'safe_area', where: '', value: null, limit: null }, { check: 'empty_area', where: '', value: null, limit: null }] }),
  overrideRoles: u.OVERRIDE_ROLES,
  roleLabels: u.ROLE_LABELS,
  preview: [
    u.pickPreview(files, 'v1', 'cur', true),
    u.pickPreview(files, 'v1', 'new', false),
    u.pickPreview(files, 'v1', 'new', true),
    u.pickPreview([], 'v1', 'new', true),
    u.pickPreview([], null, null, false),
  ],
  sorted: u.sortVariants([{ id: 'a', created_at: '2026-11-17T01:00:00' }, { id: 'b', created_at: '2026-11-17T03:00:00' }]).map((v) => v.id),
  fmtVariants: u.formatVariants([{ id: 'a', created_at: '1', origin: 'format_ai', for_format: 'w16x9' }, { id: 'b', created_at: '2', origin: 'draft', for_format: null }, { id: 'c', created_at: '3', origin: 'format_ai', for_format: 't9x16' }], 'w16x9').map((v) => v.id),
}
console.log(JSON.stringify(out))
"""


@pytest.fixture(scope="module")
def js(sample, tmp_path_factory):
    if not NODE or not ESBUILD.exists():
        pytest.skip("node 또는 frontend/node_modules의 esbuild가 없습니다")
    d = tmp_path_factory.mktemp("poster_screen_js")
    data = {"cur": sample["cur"], "roles": sample["roles"], "leakMessage": sample["leak"].message}
    entry = d / "entry.mjs"
    entry.write_text(ENTRY % {"logic": (S4 / "posterLogic.ts").as_posix(), "data": json.dumps(data, ensure_ascii=False)},
                     encoding="utf-8")
    bundle = d / "bundle.mjs"
    subprocess.run([str(ESBUILD), str(entry), "--bundle", "--format=esm", "--platform=node", "--log-level=error",
                    f"--outfile={bundle}"], check=True, cwd=FRONT, timeout=60)
    r = subprocess.run([NODE, str(bundle)], check=True, capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout)


# ---- 입력 ------------------------------------------------------------------------------------

def test_inputs_payload_is_valid_promo_inputs(js):
    p = js["payload"]
    m = PromoInputs.model_validate(p)          # 서버 PUT …/inputs가 받는 모양
    assert m.brief == "교직원 생성형 AI 활용 사례 공유" and m.subtitle == "부제"
    assert m.qr_url is None                    # 빈 QR 주소 → null
    assert m.variants == 4                     # 1~4로 묶음(서버 ge=1·le=4)
    assert m.formats == ["a4_p", "a3_p"]       # 겹친 판형은 하나로
    assert m.brief_confirmed is True


def test_blank_brief_is_never_confirmed(js):
    assert js["unconfirmed"]["brief_confirmed"] is False
    PromoInputs.model_validate(js["unconfirmed"])


def test_dirty_check_ignores_whitespace_only(js):
    assert js["same"] == [True, False]


def test_imported_inputs_need_brief_reconfirm_and_keep_signature(js):
    m = js["merged"]
    PromoInputs.model_validate(m)
    assert m["brief"] == "다른 행사 설명" and m["brief_confirmed"] is False   # 다른 행사 설명은 다시 확인받는다
    assert m["headline"] == "가져온 머리" and m["formats"] == ["w16x9"] and m["variants"] == 2
    assert m["signature"]["file"] == "svg/applied/가상.svg"                   # 이 행사 시그니처를 지킨다


def test_default_concepts_match_backend(js):
    assert [tuple(c) for c in js["concepts"]] == list(pv.DEFAULT_CONCEPTS)
    assert js["conceptNames"][0] == [n for n, _ in pv.concepts_for(PromoInputs(), 4)]
    assert js["conceptNames"][1] == [n for n, _ in pv.concepts_for(PromoInputs(concept="내 지시"), 3)]


# ---- 422 promo_fact_leak --------------------------------------------------------------------

def test_leak_fields_cover_every_outgoing_label():
    labels = {k for k, _ in pv.outgoing_texts(PromoInputs(brief="가", headline="나", subtitle="다", concept="라"),
                                              request="마")}
    src = _src("posterLogic.ts")
    for label in labels:
        assert f"'{label}':" in src, label


def test_leak_message_points_at_the_right_fields(js, sample):
    to_key = js["leakFields"]
    want: dict[str, list[str]] = {}
    for label, kind in sample["leak"].items:
        want.setdefault(to_key[label], [])
        if kind not in want[to_key[label]]:
            want[to_key[label]].append(kind)
    assert want                                   # 표본은 실제로 걸린다
    assert js["leak"] == want
    assert "concept" not in js["leak"]            # 걸리지 않은 칸은 짚지 않는다


# ---- 문구 표 -----------------------------------------------------------------------------------

def test_role_groups_follow_backend_roles(js, sample):
    keys = []
    for r in sample["roles"]:
        k = f"{r['role']}#{r['index']}"
        if k not in keys:
            keys.append(k)
    assert [g[0] for g in js["groups"]] == keys


def test_role_edits_skip_locked_and_apply_on_backend(js, sample):
    edits = js["roleEdits"]
    assert len(edits) == 1 and edits[0]["text"] == "바꾼 제목 조각"   # 잠긴 조각은 보내지 않는다
    new = ps.apply_roles(sample["cur"], edits)
    texts = [r.text for r in ps.roles_of(new)]
    assert "바꾼 제목 조각" in texts
    # 사실 조각은 그대로
    assert [r.text for r in ps.roles_of(new) if r.locked] == [r["text"] for r in sample["roles"] if r["locked"]]


def test_blank_edit_is_caught_before_server(js):
    assert js["blank"] == ["제목 1"]


def test_role_labels_cover_table_roles(js):
    for role in ps.TABLE_ROLES:
        assert role in js["roleLabels"]


# ---- 판형별 문구 덮어쓰기 ------------------------------------------------------------------------

def test_override_roles_match_backend(js):
    assert tuple(js["overrideRoles"]) == ps.OVERRIDE_ROLES


def test_override_defaults_are_accepted_by_backend(js, sample):
    vb = extract(sample["cur"])
    want = {k for k in vb.blocks if k.split("#")[0] in ps.OVERRIDE_ROLES}
    assert set(js["defaults"]) == want
    for key, text in js["defaults"].items():
        orig = markers_in(vb.blocks[key])
        assert _check_override(key, text, orig), (key, text)
        assert _check_override(key, text + " 더함", orig)
    # 제목의 사실 조각은 표식으로, <br>은 줄바꿈으로
    assert js["defaults"]["title#0"] == "AI 활용\n{{행사명}}"
    assert js["defaults"]["eyebrow#0"] == "함께 나누는 사례"


def test_override_ok_matches_backend_rule(js, sample):
    vb = extract(sample["cur"])
    for key, (plus, dropped, tagged) in js["overrideOk"].items():
        text = js["defaults"][key]
        orig = markers_in(vb.blocks[key])
        assert plus is _check_override(key, text + " 더함", orig)
        assert dropped is _check_override(key, re.sub(r"\{\{[^{}]+\}\}", "", text), orig)
        assert tagged is False and _check_override(key, text + "<b>", orig) is False


def test_override_defaults_count_blocks_like_backend(js):
    n = js["nested"]
    # 블록 안의 다른 data-role은 세지 않는다(templates.blocks.extract), style 안 글자는 버린다, 엔티티는 푼다
    assert n == {"title#0": "가 & 나\n다 {{일시}}안쪽", "title#1": "둘째", "cta#0": "행동 문구"}
    vb = extract('<main><p data-role="title">가 &amp; 나<br>다 <span class="fact" data-fact="일시">2026. 12. 10.</span>'
                 '<span data-role="cta">안쪽</span></p><style>p{}</style><p data-role="title">둘째</p>'
                 '<p data-role="cta">  행동\n  문구 </p></main>')
    assert {k for k in vb.blocks if k.split("#")[0] in ps.OVERRIDE_ROLES} == set(n)


# ---- 판형 결과 --------------------------------------------------------------------------------

def test_issue_rules_match_backend(js):
    assert {k: tuple(v) for k, v in js["issueRules"].items()} == cp.ISSUE_RULES


def test_issue_line_shows_values_without_text(js):
    a, b = js["issueLines"]
    assert a == {"level": "주의", "kind": "글자 크기", "text": "글자가 판형 하한보다 작습니다 — title#0 (11.3px / 하한 16px)"}
    assert b["level"] == "주의" and b["kind"] == "mystery"
    assert js["counts"] == {"errors": 1, "cautions": 1}


def test_preview_pick(js):
    fresh_png, thumb, stale_png, stale_thumb, none = js["preview"]
    assert fresh_png == {"source": "export", "file": "p2.png", "fresh": True}
    assert thumb == {"source": "thumb", "vid": "v1", "fresh": True}            # 손대지 않은 대표 → 시안 썸네일
    assert stale_png == {"source": "export", "file": "p2.png", "fresh": False}  # 고친 뒤 다시 렌더 안 함
    assert stale_thumb == {"source": "thumb", "vid": "v1", "fresh": False}
    assert none == {"source": None, "fresh": False}


def test_variant_ordering(js):
    assert js["sorted"] == ["b", "a"]
    assert js["fmtVariants"] == ["a"]


# ---- 화면 원본 ---------------------------------------------------------------------------------

def test_poster_files_exist_and_placeholder_is_gone():
    for name in POSTER_FILES:
        assert (S4 / name).is_file(), name
    assert (S4 / "poster.css").is_file()
    assert "PromoPlaceholder" not in _src("PosterPage.tsx")


@pytest.mark.parametrize("name", POSTER_FILES)
def test_no_browser_storage_or_console(name):
    src = _src(name)
    assert not re.search(r"localStorage|sessionStorage|indexedDB|console\.", src), name


@pytest.mark.parametrize("name", POSTER_FILES)
def test_ai_html_stays_text(name):
    """질문 33: AI HTML은 글자 칸(textarea)에만 둔다 — 문서로 만들거나 띄우지 않는다."""
    src = _src(name)
    assert not re.search(r"<iframe|srcDoc|srcdoc|dangerouslySetInnerHTML|innerHTML|outerHTML|document\.write|"
                         r"DOMParser|createContextualFragment|insertAdjacentHTML|Blob\(|createObjectURL", src), name


def test_html_editor_uses_text_area_and_server_png():
    src = _src("PosterCurrent.tsx")
    assert "api.getPosterCurrent(eventId)" in src and "api.savePosterCurrent(eventId" in src
    assert 'className="p4p-code"' in src and "<textarea" in src
    assert "isPromoConflict(e)" in src and "isPromoHtmlError(e)" in src
    # 넓은 화면에서만 고친다(7-3 4)
    assert "if (!wide)" in src


def test_poster_page_uses_poster_api():
    used = set()
    for name in POSTER_FILES:
        used |= set(re.findall(r"api\s*\.(\w+)\(", _src(name)))
    need = {"getPoster", "savePosterInputs", "posterBriefSuggestion", "promoSignatures", "posterVariants",
            "posterRevise", "posterFormatAi", "posterChoose", "getPosterCurrent", "savePosterCurrent",
            "savePosterRoles", "savePosterOverrides", "setPosterFormatVariant", "renderPoster", "importPoster",
            "listEvents"}
    assert need <= used, need - used


def test_fact_leak_is_handled_without_name_check():
    src = _src("PosterPage.tsx")
    assert "isPromoFactLeak(e)" in src and "leakFields(" in src
    # D4(2026-11-20): 이름 후보 확인(mask_check)을 없앴다 — 확인 판·names_confirmed를 보내지 않는다
    assert "isMaskCheckError" not in src and "names_confirmed" not in src and "MaskConfirm" not in src
    assert "isJobBusy(e)" in src and "isPromoNoVariant(e)" in src
    # 시안을 만드는 동안 다시 읽어 하나씩 띄운다
    assert "LIVE_RELOAD_MS" in src
