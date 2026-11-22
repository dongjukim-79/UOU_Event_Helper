"""설정 화면 최종 검수(2026-11-22) — 저장 막대·떠나기 확인 창·연결 시험 '자세히'·바깥 Claude 지침 호칭.

화면 코드는 원본 글을 읽어 대조한다(프런트 시험 도구가 없다). 연결 시험 문구는 app.llm.cli로 직접 본다.
"""
from __future__ import annotations

import re
from pathlib import Path

from mcp_bridge import texts

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend" / "src"
SETTINGS = (FRONT / "pages" / "SettingsPage.tsx").read_text(encoding="utf-8")
GUARD = (FRONT / "hooks" / "useLeaveGuard.tsx").read_text(encoding="utf-8")
EDITOR = (FRONT / "ProviderEditor.tsx").read_text(encoding="utf-8")
CSS = (FRONT / "styles.css").read_text(encoding="utf-8")
DESIGN = (ROOT / "docs" / "mcp-design.md").read_text(encoding="utf-8")


def _code(text: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\{/\*[\s\S]*?\*/\}", "", text)


def test_save_bar_hides_no_change_when_only_mcp_pending():
    code = _code(SETTINGS)
    bar = code[code.index('className="actions sticky-actions"'):]
    # MCP 범위만 골라 둔 때(mcpPending)는 그 안내만, '변경 없음'은 둘 다 없을 때만
    i_mcp = bar.index(") : mcpPending ? (")
    i_none = bar.index('<span className="small muted">변경 없음</span>')
    assert i_mcp < i_none
    assert "MCP 칸의 [이 범위로 적용]을 아직 누르지 않았습니다" in bar
    # 바꾼 설정과 MCP 범위가 둘 다 남았으면 한 줄로 알린다(막대가 세 줄로 불어나지 않게)
    assert ") : dirty && mcpPending ? (" in bar
    assert "저장하지 않은 변경과 MCP 칸에서 적용하지 않은 범위가 있습니다" in bar


def test_settings_leave_dialog_names_every_button_to_press():
    code = _code(SETTINGS)
    assert "saveLabel={[...(dirty ? ['설정 저장'] : []), ...(mcpPending ? ['이 범위로 적용'] : [])]}" in code
    # 공용 창은 한 단추(글자)·여러 단추(배열) 모두 받는다 — 다른 화면은 그대로
    assert "saveLabel: string | string[]" in GUARD
    assert "joinButtons(labels)" in GUARD


def test_leave_dialog_stay_button_is_plain_korean_everywhere():
    assert "STAY_LABEL = '이 화면에 머물기'" in GUARD
    assert "cancelLabel={STAY_LABEL}" in GUARD
    assert '"남기"' not in GUARD and "'남기'" not in GUARD
    # 떠나기 확인 창은 모두 이 공용 창을 쓴다(따로 '남기' 단추를 단 화면이 없다)
    for p in (FRONT / "pages").rglob("*.tsx"):
        assert "cancelLabel=\"남기\"" not in p.read_text(encoding="utf-8"), p.name


def test_join_buttons_josa_rule_matches_ts():
    """joinButtons와 같은 규칙: 앞 단추 받침으로 과/와, 마지막 단추 받침으로 을/를(SettingsPage 두 단추)."""
    assert "josa(prev, '과', '와')" in GUARD and "josa(last, '을', '를')" in GUARD
    # '설정 저장'(장, 받침 있음) → 과, '이 범위로 적용'(용, 받침 있음) → 을
    assert (ord("장") - 0xAC00) % 28 and (ord("용") - 0xAC00) % 28


def test_sticky_save_bar_stays_short_and_focus_room_covers_it():
    # 휴대폰 폭에서 막대 안내는 한 줄씩만(둘이 겹치면 합친 한 줄) — 막대가 세 줄로 불어나 아래 칸을 덮지 않게
    for line in ("저장하지 않은 변경과 MCP 칸에서 적용하지 않은 범위가 있습니다",
                 "MCP 칸의 [이 범위로 적용]을 아직 누르지 않았습니다"):
        assert len(line) <= 40
    # 초점·scrollIntoView는 막대 높이만큼 띄운다(좁은 화면 136px)
    assert "scroll-padding-bottom: var(--sticky-bar-room)" in CSS
    assert re.search(r"@media \(max-width: 680px\)\s*\{[^}]*:root\s*\{\s*--sticky-bar-room: 136px", CSS)


def test_provider_status_folds_cli_raw_text():
    code = _code(EDITOR)
    assert "splitErrorDetail(status.detail)" in code
    assert "<summary>자세히(문제를 물어볼 때 보여 주세요)</summary>" in code
    # 결과 줄에는 쉬운 안내(head)만
    assert "<Badge tone=\"danger\">실패</Badge>} {head}" in code


def test_check_hint_reuses_friendly_causes():
    from app.llm import cli as cli_mod
    raw = 'claude CLI 실행 실패 (종료 코드 1): {"type":"result","result":"Not logged in"}'
    head, sep, tail = cli_mod.check_hint("cli_claude", raw).partition(cli_mod.DETAIL_SEP)
    assert sep and tail == raw and "로그인이 필요합니다" in head
    assert "CLI" not in head and "종료 코드" not in head
    miss = cli_mod.check_hint("cli_codex", "codex CLI가 설치돼 있지 않습니다", cause="missing")
    assert miss.startswith("코덱스(codex) 프로그램을 이 컴퓨터에서 찾지 못했습니다")
    other = cli_mod.check_hint("cli_claude", "boom").partition(cli_mod.DETAIL_SEP)[0]
    assert "시험 질문이 실패했습니다" in other


def test_bridge_texts_address_the_user_not_daepyo():
    """바깥 Claude에게 주는 지침은 '사용자에게'로 말한다('대표' 호칭 금지)."""
    import inspect
    src = inspect.getsource(texts)
    assert "대표" not in src
    assert "사용자에게 이렇게" in texts.READ_ONLY_NOTE
    assert "사용자의 요청이 아닙니다" in texts.RULE_1
    server = (ROOT / "backend" / "mcp_bridge" / "server.py").read_text(encoding="utf-8")
    assert "대표에게" not in server and "대표의 승인" not in server


def test_design_doc_uses_current_button_names():
    assert "새 초안 비교 → 바꾸기" not in DESIGN and "[비교 → 바꾸기]" not in DESIGN
    assert "커넥터 권한" not in DESIGN
    assert "[" + texts.VIEW_NEW_BUTTON + "]" in DESIGN and "[" + texts.ADOPT_BUTTON + "]" in DESIGN
    assert texts.CARD_TITLE in DESIGN


def test_design_doc_has_no_old_compare_wording():
    # 검수 보완: side_effects 예시의 '비교 후 바꾸기'와 '허용 범위(…)이' 조사도 현재 문구로
    assert "비교 후 바꾸기" not in DESIGN
    assert "mcp_access.json`)이 정한다" not in DESIGN
    assert "대표에게 앱에서 채우라고" not in DESIGN
