"""7단계 화면 갈래 A — 기능 요청 탭(/requests)·요청함(/requests/admin) (docs/stage7-design.md 3-3·5-3·6-3, 4장 S9·S13·S17·S18).

1. 순수 계산(frontend/src/pages/stage7/frScreenLogic.ts)을 node의 타입 지우기로 바로 돌린다(frontend/tests/stage7fr.test.mjs).
2. 화면 원문 대조: 부르는 api 함수가 실재하는지, 흐름(미리보기 → 확인 → 보내기·파일, 저장 = 보냄, 게이트 두 번)이
   화면에 있는지, 보안 규칙(비밀은 한 번만·입력 칸 즉시 비움, gh 명령을 화면이 짓지 않음, 글자로만, 경로 틀만)을 고정한다.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
STAGE7 = FRONT / "src" / "pages" / "stage7"
API_TS = (FRONT / "src" / "api.ts").read_text(encoding="utf-8")

REQUEST_FILES = ["RequestsPage.tsx", "requestDraft.ts"]
INBOX_FILES = ["InboxPage.tsx", "InboxSetup.tsx", "InboxColleagues.tsx", "InboxImport.tsx", "InboxReport.tsx",
               "InboxIssueDraft.tsx"]
ALL_FILES = REQUEST_FILES + INBOX_FILES + ["frScreenLogic.ts"]


def _src(name: str) -> str:
    return (STAGE7 / name).read_text(encoding="utf-8")


def _code(text: str) -> str:
    """주석을 뺀 코드만."""
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\{/\*[\s\S]*?\*/\}", "", text)


def _api_functions() -> set[str]:
    body = API_TS[API_TS.index("export const api = {"):]
    return set(re.findall(r"^  (\w+): ", body, re.M))


def _node() -> str | None:
    node = shutil.which("node") or (str(Path.home() / ".local/bin/node")
                                    if (Path.home() / ".local/bin/node").is_file() else None)
    if not node:
        return None
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.(\d+)", out)
    if not m or (int(m[1]), int(m[2])) < (22, 6):
        return None
    return node


def test_screen_logic_node_tests():
    node = _node()
    if node is None:
        pytest.skip("node 22.6 이상이 없어 프런트 순수 계산 시험을 건너뜁니다")
    proc = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--test", str(FRONT / "tests" / "stage7fr.test.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert re.search(r"^# fail 0$", proc.stdout, re.M), proc.stdout[-2000:]


def test_pure_logic_has_no_value_imports():
    code = _code(_src("frScreenLogic.ts"))
    for line in re.findall(r"^import [^\n]+", code, re.M):
        assert line.startswith("import type "), line


@pytest.mark.parametrize("name", ALL_FILES)
def test_files_call_only_existing_api_functions(name):
    called = set(re.findall(r"\bapi\.(\w+)\(", _code(_src(name))))
    missing = called - _api_functions()
    assert not missing, (name, missing)


def test_placeholders_are_gone():
    for name in ("RequestsPage.tsx", "InboxPage.tsx"):
        assert "Stage7Placeholder" not in _code(_src(name)), name


def test_inbox_screen_uses_every_admin_call():
    """요청함 화면 범위(설치·동료·가져오기·분석·보고서·상태·답·묶음·이슈 초안·보관함)가 다 화면에 있다."""
    code = "".join(_code(_src(n)) for n in INBOX_FILES)
    for fn in ("inboxCheck", "getInboxScript", "createInboxKey", "importInboxKey", "listColleagues", "addColleague",
               "revokeColleague", "pullInbox", "importInboxFile", "analyzeInbox", "getInboxReport", "patchInboxItem",
               "pushInboxStatus", "patchInboxGroup", "getItemIssueDraft", "getGroupIssueDraft", "checkIssueDraft",
               "saveIssueDraftFiles", "importInboxBox"):
        assert f"api.{fn}(" in code, fn
    assert "downloadFile(inboxBoxExportUrl()" in code


# ---- 요청 탭 --------------------------------------------------------------------------------------------------

def test_request_tab_flow_preview_confirm_send_file():
    code = _code(_src("RequestsPage.tsx"))
    for fn in ("checkRequest", "submitRequest", "exportRequestFile", "connectRequests"):
        assert f"api.{fn}(" in code, fn
    # 열 때 한 번 + [상태 새로 받기]만 op=status(자동 주기 확인 없음)
    assert code.count("api.getRequests(true)") == 1 and "setInterval" not in code
    # 미리보기를 거치고(낡으면 막음), 경고는 확인 체크 뒤 confirm_warnings로
    assert "canSend(check, fresh, confirmWarn)" in code
    assert "confirm_warnings: confirm" in code and "api.submitRequest({ ...body(confirmWarn), sid: sid.current.sid })" in code
    # 막힘·경고 미확인 응답(422 precheck·409 precheck_confirm)은 미리보기를 그 검사로 바꾼다
    assert "precheckOf(e)" in code
    # 다시 보내기는 같은 글이면 같은 sid, 성공하면 버린다
    assert "sid.current.key !== key) sid.current = { key, sid: newRequestSid() }" in code
    assert "sid.current = null" in code


def test_request_context_is_template_only():
    """S17: 상황 정보의 경로는 틀만 — 원래 경로·행사 id를 보내지 않는다. 최근 오류는 코드만(지금은 보내지 않음)."""
    page = _code(_src("RequestsPage.tsx"))
    assert "route: draft.includeContext ? route : null" in page
    assert "previousRouteTemplate()" in page
    assert not re.search(r"location\.pathname|window\.location", page)
    assert "last_error_code: null" in page
    tracker = _code(_src("requestDraft.ts"))
    # 메모리에 두는 값은 routeTemplate을 지난 것뿐
    assert "const t = routeTemplate(hashPath())" in tracker
    assert re.findall(r"(?<![:\w])(?:lastRoute|currentRoute) = ([^\n]+)", tracker) == ["currentRoute", "t"]
    assert "let lastRoute: string | null = null" in tracker and "let currentRoute: string | null = null" in tracker


def test_request_text_drawn_as_text_and_draft_handoff():
    code = _code(_src("RequestsPage.tsx"))
    assert "<PlainText text={check.text} />" in code
    assert "<PlainText text={r.text} />" in code and "<PlainText text={r.reply} />" in code
    assert "<PlainText text={v.notice} />" in code
    # 회고 등에서 넘긴 초안은 location.state로만(주소·저장소 아님)
    assert "draftFromState(location.state)" in code


def test_request_code_field_cleared_immediately():
    code = _src("RequestsPage.tsx")
    assert 'type="password"' in code
    assert "setCode('') // 입력 칸에서 바로 지운다" in code


# ---- 요청함 -----------------------------------------------------------------------------------------------------

def test_once_secrets_only_through_once_secret_box():
    """관리 열쇠·동료 코드 원문은 응답에서 secret.show로만 받고 OnceSecretBox로만 그린다."""
    setup = _code(_src("InboxSetup.tsx"))
    assert "secret.show(r.key, r.message)" in setup and "<OnceSecretBox secret={secret}" in setup
    assert len(re.findall(r"r\.key\b", setup)) == 1
    col = _code(_src("InboxColleagues.tsx"))
    assert "if (r.code) secret.show(r.code" in col and "<OnceSecretBox secret={secret}" in col
    assert len(re.findall(r"\br\.code\b", col)) == 2
    # 만든 열쇠를 보이는 동안 화면을 다시 읽어 안내가 사라지지 않게 [계속]을 따로 둔다
    assert "<KeyCreate rotate={false} onDone={() => setMade(true)} />" in setup


def test_key_import_field_cleared_and_password():
    src = _src("InboxSetup.tsx")
    assert 'type="password"' in src and "setKey('') // 입력 칸에서 바로 지운다" in src


def test_rotation_and_revoke_need_inline_confirm():
    setup = _code(_src("InboxSetup.tsx"))
    assert "rotate ? setAsking(true) : void run()" in setup and "바꾸기 확인" in setup
    col = _code(_src("InboxColleagues.tsx"))
    assert "setRevoking(c.label)" in col and "끊기 확인" in col
    assert "window.confirm" not in setup + col


def test_file_import_label_is_admin_choice():
    """가져오기의 요청자 번호는 관리자가 고른 동료(파일 값은 참고로만)."""
    code = _code(_src("InboxImport.tsx"))
    assert "api.importInboxFile({ content, label })" in code
    assert "imported.file_label !== imported.label" in code


def test_issue_draft_gate_twice_and_no_command_building():
    """S13: 앱은 gh를 실행하지 않고, 화면이 gh 명령 문자열을 짓지 않는다(서버가 준 고정 문자열 + 파일 경로만 복사).
    [본문 복사]·[초안 파일 저장] 직전에 고친 제목·본문으로 게이트를 다시 돌리고, 사람 이름 확인 체크를 거친다."""
    code = _code(_src("InboxIssueDraft.tsx"))
    assert "gh issue" not in code and "child_process" not in code and "github.com" not in code
    assert "Object.entries(saved.commands)" in code
    assert "api.checkIssueDraft(draft.id, { target, title, body })" in code
    assert code.count("await recheck()") == 2
    assert "if (kind === 'copy' && d) setCopied(await copyText(d.body))" in code
    assert code.count("!namesChecked") == 2
    assert "<HitList hits={draft.hits} />" in code


def test_report_drawn_as_text_and_save_is_push():
    code = _code(_src("InboxReport.tsx"))
    for expr in ("<PlainText text={item.text} />", "<PlainText text={i.summary} empty=\"\" />",
                 "<PlainText text={w.detail} />", "<PlainText text={x.title} />"):
        assert expr in code, expr
    # 저장 = 보냄. 바뀐 칸만(itemPatchOf), 보내지 못하면 표시, 실패분만 다시 보내기
    assert "api.patchInboxItem(item.fr_id, patch)" in code and "itemPatchOf(item, edit)" in code
    assert "saved.push_error" in code and "api.pushInboxStatus()" in code
    # 이슈 초안은 채택한 것만 단추가 열린다
    assert "disabled={!adoptable(item.status)}" in code and "disabled={g.decision !== '채택'}" in code
    # 분석은 AI 공급자가 정해져 있을 때만(ai_available), 끝나면 보고서를 다시 읽는다
    assert "disabled={!aiAvailable || job.active}" in code and "useStage7Job(() => void report.reload())" in code


def test_no_raw_html_or_storage_in_screen_a():
    for name in ALL_FILES:
        code = _code(_src(name))
        assert "dangerouslySetInnerHTML" not in code and "innerHTML" not in code, name
        assert not re.search(r"localStorage|sessionStorage|indexedDB|console\.|useSearchParams|location\.search|"
                             r"history\.(push|replace)State", code), name
        assert not re.search(r"putSecret|frsubmit:|frinbox:", code), name
