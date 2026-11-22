"""피드백 3차 1묶음(설정 갈래) 화면 원문 대조 — 폴더 선택·모델 고르기·고급 접기·내보내기 두 줄·상태 칩."""
from __future__ import annotations

import re
from pathlib import Path

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
SETTINGS = (FRONT / "pages" / "SettingsPage.tsx").read_text(encoding="utf-8")
SETUP = (FRONT / "pages" / "SetupPage.tsx").read_text(encoding="utf-8")
EDITOR = (FRONT / "ProviderEditor.tsx").read_text(encoding="utf-8")
APP = (FRONT / "App.tsx").read_text(encoding="utf-8")
CHIP = (FRONT / "components" / "AiStatusChip.tsx").read_text(encoding="utf-8")
API = (FRONT / "api.ts").read_text(encoding="utf-8")


def _code(src: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\{/\*[\s\S]*?\*/\}", "", src)


def test_events_root_uses_folder_picker_on_both_screens():
    for src in (SETTINGS, SETUP):
        code = _code(src)
        assert 'purpose="events_root"' in code and "<FolderField" in code
        assert 'id="s-root"' not in code and 'id="setup-root"' not in code   # 글자 칸 하나만 있던 옛 칸
    # 없는 폴더면 지금처럼 [폴더 만들고 저장]
    assert "save({ createRoot: true })" in SETTINGS and "rootMissing &&" in SETTINGS
    assert "setupEventsRoot(root.trim(), createRoot)" in SETUP
    # 회고 공유 폴더도 같은 부품
    assert 'purpose="retro_share"' in SETTINGS


def test_model_is_chosen_from_list_with_default_first():
    code = _code(EDITOR)
    assert "<ModelSelect" in code and "api\n      .providerModels(providerId, kind)" in code
    assert "modelChoices(kind, list?.models ?? [], value)" in code and "CUSTOM_MODEL" in code
    assert "'(선택 — 비우면 CLI 기본)'" not in code
    assert "providerModels: (id: string, kind: ProviderKind" in API


def test_limits_are_folded_with_changed_mark_and_reset():
    code = _code(EDITOR)
    assert "고급 — 동시 실행 수·제한 시간 (문제가 있을 때만)" in code and "바꾼 값 있음" in code and "기본값으로 되돌리기" in code
    assert "AI에게 동시에 몇 개까지 맡길지. 구독은 1 권장" in code
    assert "이 시간 안에 답이 없으면 실패로 처리" in code
    assert code.count("<ProviderLimits") == 1   # ProviderFields 안 한 곳(처음 실행 고급 API도 같은 부품)


def test_ai_card_merges_providers_and_module_table():
    code = _code(SETTINGS)
    assert '<h2 id="s-ai-h">AI</h2>' in code
    assert "<h2>모델 공급자</h2>" not in code and "<h2>모델 지정</h2>" not in code
    assert "고급 — 문서마다 다른 AI 쓰기" in code and "따로 지정 {overridesNow}개" in code
    assert "open={overridesSaved > 0}" in code
    assert "module_providers: mp" in code   # 저장 형식 그대로


def test_exporter_shows_two_lines_and_hides_node_path():
    code = _code(SETTINGS)
    assert "Node.js 실행 파일 경로 (선택)" not in code
    assert "exportSummary(check)" in code and "자세히(문제를 물어볼 때 보여 주세요)" in code
    assert "{sum.nodeProblem && (" in code and "문제 해결 — Node.js" in code
    # 글꼴은 경로 대신 끌어다 놓기(1.6) — 안내는 사실대로(인쇄 + HWPX로 만든 PDF에도 쓴다: exporter/pdf.py @font-face)
    assert "PDF 모양이 HWPX와 더" not in code and "<FontsSettingsCard" in code
    assert 'id="s-fontdir"' not in code and 'id="s-font"' not in code
    card = (FRONT / "pages" / "FontsSettingsCard.tsx").read_text(encoding="utf-8")
    assert "명패·서명부·홍보물 인쇄와 한글 문서로 만든 PDF에 씁니다" in card and "<DropZone" in card
    assert "accept={FONT_ACCEPT}" in card and "folders" in card
    assert 'className="fold card advanced-fold settings-advanced"' in code


def test_topbar_chip_reads_light_status_and_links_to_ai():
    assert "<AiStatusChip refreshKey={view} />" in _code(APP)
    code = _code(CHIP)
    assert "api\n      .aiStatus()" in code and "state={{ focus: 'ai' }}" in code
    assert "checkProvider" not in code   # 앱을 열 때 연결 시험(CLI 실행)을 하지 않는다
    assert "aiStatus: () => request<AiStatus>('GET', '/api/ai/status')" in API
    assert "window.dispatchEvent(new Event(AI_STATUS_EVENT))" in EDITOR


def test_verifier_plain_words_and_folded_error_reveal():
    """검증 보정: 개발자 말 제거, 접힌 칸 속 주소 오류는 접이식을 펼쳐 그 칸으로 옮긴다."""
    code = _code(SETUP)
    assert "<h2>1. 행사 폴더</h2>" in code and "행사 루트</h2>" not in code
    assert "<h2>3. AI</h2>" in code and "고급·옵션 (API 키로 쓰기)" in code
    for src in (SETUP, SETTINGS):
        assert "kindRadioLabel(k, PROVIDER_KIND_LABELS[k])" in src
    s = _code(SETTINGS)
    assert "errorTarget.current ?? (errorOnRoot.current" in s
    assert "el instanceof HTMLDetailsElement) el.open = true" in s
    assert 'id={`s-prov-${p.id}`}' in s and 'id="s-prov-main"' in s
    assert "'${bad.name || bad.id}'" not in s   # 내부 id를 화면에 보이지 않는다


def test_settings_saves_each_group_on_change_or_blur():
    """취향: 칸을 바꾸고 벗어나면 그 묶음만 저장하고 '저장됨'. [설정 저장] 막대는 저장 안 된 것이 남을 때만."""
    code = _code(SETTINGS)
    for g in ("root", "profile", "ai", "exporter", "bundle", "preview", "promo", "accounting", "retro", "holidays"):
        assert f"{{...zone('{g}')}}" in code, g
    assert "withGroup(base.settings, snapshot, group)" in code and "api.putSettings(next)" in code
    assert "{(barDirty || mcpPending || (saveFailed && !!error)) && (" in code
    assert "<McpConnectorCard onPendingChange={setMcpPending} />" in code   # [이 범위로 적용]은 그대로
    # 없는 행사 폴더는 저절로 만들지 않고 [폴더 만들고 저장]으로 묻는다
    assert "setRootMissing(code === 'folder_missing')" in code and "save({ createRoot: true })" in code
    # 학교 휴일(이름 바꿈) — 법정 공휴일은 내장
    assert "<h2 id=\"s-hol-h\">학교 휴일</h2>" in code and "fontsApi" in code
    assert "공휴일 추가</h2>" not in code
