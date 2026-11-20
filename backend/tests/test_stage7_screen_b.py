"""7단계 화면 갈래 B(회고 화면·결과보고 화면·지난 회고 카드)가 백엔드 계약·보안 규칙과 어긋나지 않는지 원문으로 본다.

프런트에는 단위 시험 틀이 없으므로(새 의존성 금지) 2~6단계 관례대로 원문 대조로 고정한다. 실제 흐름은
스크래치 서버 + Playwright로 눌러 본 기록이 보고에 있다.
"""
from __future__ import annotations

import re
from pathlib import Path

from app import contracts as c
from app.retro import api as retro_api
from app.retro import carry as cy

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
STAGE7 = FRONT / "pages" / "stage7"
RETRO = (STAGE7 / "RetroPage.tsx").read_text(encoding="utf-8")
PREV = (STAGE7 / "PreviousRetroCard.tsx").read_text(encoding="utf-8")
REPORT = (STAGE7 / "ReportPage.tsx").read_text(encoding="utf-8")
DOCTAB = (STAGE7 / "ReportDocTab.tsx").read_text(encoding="utf-8")


def _code(src: str) -> str:
    """주석을 뺀 원문(주석의 낱말로 시험이 통과하지 않게)."""
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return "\n".join(re.sub(r"(^|\s)//.*$", "", line) for line in src.splitlines())


def _max_len(model, field: str) -> int:
    for m in model.model_fields[field].metadata:
        if getattr(m, "max_length", None) is not None:
            return m.max_length
    raise AssertionError(f"{model.__name__}.{field}에 max_length가 없다")


# ---- 회고 화면 ------------------------------------------------------------------------------

def test_retro_limits_match_contracts():
    assert f"RETRO_TEXT_MAX = {_max_len(c.RetroItem, 'text')}" in RETRO
    for f in ("situation", "cause", "action", "prevention"):
        assert _max_len(c.RetroDetail, f) == 300
    assert "RETRO_DETAIL_MAX = 300" in RETRO
    # 상세 칸 넷이 계약 칸 이름과 같다
    for f in ("situation", "cause", "action", "prevention"):
        assert f"['{f}'," in RETRO, f
    assert "'원인(추정)'" in RETRO


def test_retro_for_report_default_next_only():
    """'결과보고에 넣기'는 다음에 바꿀 점만 기본 켬(3-2-3)."""
    assert "for_report: section === 'next'" in _code(RETRO)


def test_retro_screen_uses_cas_and_all_routes():
    code = _code(RETRO)
    for call in ("api.getRetro(", "api.saveRetro(", "retroSaveOf(", "api.saveRetroPasted(", "api.startRetroSuggest(",
                 "api.finalizeRetro(", "retroExportUrl(", "api.patchTask(", "api.getSchedule("):
        assert call in code, call
    # 저장·확정은 읽은 revision으로(409 conflict → 충돌 안내)
    assert "base_revision: v.record.revision" in code
    assert "e.code === 'conflict'" in code and "<ConflictBox" in code
    # 확정 때 붙여 넣은 의견 지우기 기본 체크(3-2-9)
    assert "setClearPasted(true)" in code and "clear_pasted: clearPasted" in code
    # 저장하지 않은 수정이 있으면 확정·창 닫기를 막는다
    assert "disabled={dirty || saving" in code and "beforeunload" in code


def test_retro_suggestion_take_marks_ai_and_hides_taken():
    code = _code(RETRO)
    assert "origin: 'ai'" in code
    # 이미 넣은 제안은 제안함에서 감춘다 — 서버 _drop_taken과 같은 기준(같은 칸·같은 글의 ai 항목)
    assert "x.origin === 'ai'" in code and "${x.section}|${norm(x.text)}" in code


def test_retro_done_on_only_for_finished_tasks():
    """끝낸 날 고치기는 끝난 업무만(서버도 아니면 422) — 완료·건너뜀일 때만 칸을 보인다."""
    code = _code(RETRO)
    assert "task.status !== '완료' && task.status !== '건너뜀'" in code
    assert "{ done_on: val }" in code


def test_retro_pasted_never_goes_to_ai_or_report():
    """붙여 넣은 의견은 전용 경로로만 저장하고 항목·제안 요청에 섞지 않는다(3-2-3)."""
    code = _code(RETRO)
    assert "saveRetroPasted(eventId" in code
    # 제안 요청에는 본문을 보내지 않는다(서버가 사실 카드·항목만 씀)
    assert "api.startRetroSuggest(id)" in code


def test_retro_feature_request_is_copy_only():
    """앱 탓인 '아쉬운 점'은 요청 탭 초안으로 복사만 — 자동 전송 없음, 상세 원인·조치는 넣지 않는다."""
    code = _code(RETRO)
    assert "copyText(featureRequestDraft(item))" in code
    body = code[code.index("export function featureRequestDraft"):]
    body = body[:body.index("\n}\n")]
    assert "detail" not in body
    assert "api.submitRequest" not in code and "api.sendRequest" not in code


def test_retro_vendor_note_has_no_contact_fields():
    """업체 메모는 종류·글 두 칸뿐(S7) — 상호·담당자·연락처 칸을 그리지 않는다."""
    code = _code(RETRO)
    assert "vendor_kind" in code
    for banned in ("vendor_name", "contact", "phone", "상호 입력", "담당자 이름"):
        assert banned not in code, banned


# ---- 지난 회고 카드 ---------------------------------------------------------------------------

def test_carry_saves_states_only_no_text():
    """carry.json에는 상태만 — 글을 복사하지 않는다(질문 29)."""
    code = _code(PREV)
    fn = code[code.index("export function carryFileOf"):]
    fn = fn[:fn.index("\n}\n")]
    assert "text" not in fn and "area" not in fn
    assert set(c.CarryState.model_fields) == {"from_event_id", "item_id", "state", "task_key"}
    for k in ("from_event_id:", "item_id:", "state:", "task_key:"):
        assert k in fn, k


def test_carry_task_offset_within_server_bounds():
    lo = next(m.ge for m in retro_api.TaskRequest.model_fields["offset_days"].metadata if hasattr(m, "ge"))
    hi = next(m.le for m in retro_api.TaskRequest.model_fields["offset_days"].metadata if hasattr(m, "le"))
    assert (lo, hi) == (-365, 365)
    m = re.search(r"CARRY_TASK_DEFAULT_OFFSET = (-?\d+)", PREV)
    assert m and lo <= int(m.group(1)) <= hi
    assert "Math.max(-365, Math.min(365," in PREV
    assert f"maxLength={{{retro_api.TaskRequest.model_fields['title'].metadata[0].max_length}}}" in PREV


def test_carry_card_calls_and_human_picks():
    code = _code(PREV)
    for call in ("api.getRetroCarry(", "api.getRetroPrevious(", "api.saveRetroCarry(", "api.makeRetroCarryTask(",
                 "api.getRetroOffsetSuggestions(", "api.importRetroLibrary(", "api.patchTask("):
        assert call in code, call
    # 사람이 고른다 — 후보를 자동으로 고르는 코드가 없다(첫 후보를 저장하지 않음)
    assert "candidates[0]" not in code
    # 다른 회고로 바꾸면 체크가 지워지므로 확인 창을 거친다
    assert "다른 회고를 고를까요?" in code


def test_offset_apply_is_manual_and_override_confirmed():
    """오프셋 제안은 자동 적용하지 않고, 이미 offset_override가 있으면 덮어쓰기 전에 확인(5-2)."""
    code = _code(PREV)
    assert "s.has_override ? setConfirm(s)" in code
    assert "{ offset_override: s.suggested_offset }" in code and "{ clear_offset_override: true }" in code
    assert cy.MAX_SHIFT == 14 and cy.LATE_MIN == 3   # 화면 문구 '3일 이상'과 같은 값
    assert "3일 이상" in PREV


def test_event_page_card_hidden_on_error():
    """행사 화면은 카드 읽기 실패(모듈 닫힘 404 등)면 카드를 감춘다 — 행사 화면을 막지 않게."""
    assert "return always ? <Stage7Error" in PREV and ": null" in PREV


# ---- 결과보고 화면 -----------------------------------------------------------------------------

def test_report_export_photo_confirm_uses_dialog_not_window_confirm():
    """S5: 얼굴 식별 사진 확인은 확인 창으로, 확인한 뒤에만 confirmed=['identifiable_photos']."""
    code = _code(DOCTAB)
    assert "photosConfirmed ? ['identifiable_photos'] : []" in code
    assert "setExportAsk({ formats, n })" in code
    # 서버 409 confirm(그 사이에 생김)도 창으로
    assert "e.code === 'confirm'" in code
    # 사진 확인에 window.confirm을 쓰지 않는다
    assert not re.search(r"window\.confirm\([^)]*사진", code)
    assert "window.confirm" not in _code(REPORT)


def test_report_generate_asks_needs_confirm_without_name_check():
    code = _code(DOCTAB)
    assert "facts?.needs_confirm.length" in code and "setPendingGen(aiPart)" in code
    # D4(2026-11-20): 이름 후보 확인(mask-check)을 없앴다
    assert "maskCheck" not in code and "MaskConfirm" not in code and "names_confirmed" not in code
    assert "api.generateReport(eventId, aiPart" in code


def test_report_doc_tab_part_aware_calls():
    code = _code(DOCTAB)
    for call in ("api.getDoc(eventId, MODULE, part)", "api.saveDoc(eventId, MODULE, { markdown: draft, base_sha256: base }, part)",
                 "api.refillReport(eventId, part", "api.getGeneration(eventId, MODULE, rec.id, part)",
                 "api.adoptGeneration(", "api.exportReport("):
        assert call in code, call
    # 재작성본 보기(질문 10)와 1장 요약 쪽수 경고(3-1-8)
    assert "rejected_rewrite" in code and "재작성본 보기" in code
    assert "summaryPdf.pages >= 2" in code


def test_report_text_drawn_as_text_only():
    """S18: 결과보고 원고는 마크다운 렌더러 없이 글자로만."""
    for src in (REPORT, DOCTAB, RETRO, PREV):
        code = _code(src)
        assert "MarkdownView" not in code and "dangerouslySetInnerHTML" not in code


def test_report_retro_memo_choices():
    """회고가 메모 상태면 [회고 지금 확정하고 쓰기]·[메모 항목으로 쓰기](확인 창)를 고른다(3-1-4)."""
    code = _code(REPORT)
    assert "reportApi.retroFinalize(eventId)" in code
    assert "retro_use_memo: on" in code
    assert "회고 지금 확정하고 쓰기" in code and "메모 항목으로 쓰기" in code
    assert "ask === 'memo'" in code and "ask === 'finalize'" in code


def test_report_inputs_memoized():
    """[입력] 탭 편집본이 부모의 다시 그리기마다 서버 값으로 되돌아가지 않게 inputs를 고정한다."""
    assert "useMemo(() => normalizeReportInputs(doc?.inputs ?? {}), [doc])" in REPORT
