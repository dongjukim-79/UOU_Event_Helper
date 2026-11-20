"""5단계 화면 갈래 A(설치 안내 마법사·모집 화면)가 설계와 백엔드 계약에 맞는지 소스로 본다(docs/stage5-design.md 2-4·3-1·
6-2·7-3 1·3). 프런트 시험 도구가 없어 3·4단계처럼 소스 대조로 고정한다. 실제 흐름(올리기 → 시험 신청 → 가져오기 → 3단계
마법사 확정 → 대기자 올리기 → 접수 닫기)은 스크래치 앱 + Code.gs 하네스 + Playwright로 확인했다(보고서)."""
from __future__ import annotations

import re
from pathlib import Path

from app.attendee import recruit

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
STAGE5 = FRONT / "pages" / "stage5"
RECRUIT = (STAGE5 / "RecruitPage.tsx").read_text(encoding="utf-8")
SETUP = (STAGE5 / "AttendeeSettingsPage.tsx").read_text(encoding="utf-8")
IMPORT = (FRONT / "pages" / "stage3" / "RosterImport.tsx").read_text(encoding="utf-8")


def _code(src: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*", "", src)


def test_screens_are_filled_not_placeholders():
    assert "AttendeePlaceholder" not in RECRUIT
    assert "AttendeePlaceholder" not in SETUP
    assert (STAGE5 / "recruit.css").is_file() and "import './recruit.css'" in RECRUIT
    assert (STAGE5 / "setup.css").is_file() and "import './setup.css'" in SETUP


# ---- 모집 화면 ----------------------------------------------------------------------------

def test_recruit_form_covers_all_user_inputs():
    """RecruitPageInputs의 사람 칸을 모두 고칠 수 있고, 서버 칸은 화면이 만들지 않는다."""
    user_fields = ["intro", "attendance_mode", "capacity", "on_full", "deadline", "ask_position", "ask_phone",
                   "ask_email", "ask_car", "sub_events", "questions", "under14"]
    for f in user_fields:
        assert re.search(rf"\b{f}\b", RECRUIT), f
    code = _code(RECRUIT)
    for f in recruit.SERVER_FIELDS:
        # 서버 칸을 화면이 고쳐 보내지 않는다(set({ page_id: … }) 같은 것 없음)
        assert not re.search(rf"set\(\{{\s*{f}\s*:", code), f
    # CAS 저장
    assert "saveRecruitInputs(eventId, { inputs: cleanInputs(draft), base_sha256: saved.sha256 })" in RECRUIT


def test_recruit_question_rules_match_backend():
    ids = re.search(r"const QUESTION_IDS = \[([^\]]+)\]", RECRUIT).group(1)
    assert tuple(re.findall(r"'(q\d)'", ids)) == recruit.QUESTION_IDS
    assert f"o.length > {recruit.OPTION_MAX}" in RECRUIT
    assert f"s.length > {recruit.OPTION_MAX}" in RECRUIT
    words = re.findall(r"'([^']+)'", re.search(r"const SENSITIVE_WORDS = \[([^\]]+)\]", RECRUIT).group(1))
    # 서버가 막는 덧붙인 민감 낱말은 화면 미리 알림도 잡는다(서버가 다시 본다)
    for w in recruit._EXTRA_SENSITIVE:
        assert any(x in w for x in words), w
    # 짧은 글은 보기를 두지 않는다(서버 question_errors와 같은 뜻)
    assert "options: q.kind === 'short' ? []" in RECRUIT


def test_recruit_under14_syncs_esign():
    """14세 미만 스위치는 행사 단위 — 모집에서 바꾸면 전자서명 입력도 같은 값으로(2-8, 질문 5)."""
    fn = RECRUIT[RECRUIT.index("async function syncUnder14"):]
    fn = fn[:fn.index("\n}\n")]
    assert "getAttendeeInputs(eventId, 'esign')" in fn and "saveAttendeeInputs(eventId, 'esign'" in fn
    assert "base_sha256: cur.sha256" in fn and "'not_found'" in fn


def test_recruit_pull_continues_into_stage3_wizard():
    """[응답 가져오기] → 작업 → getRecruitPull → 3단계 마법사(같은 import_id, 열 대응부터)."""
    assert "api.startRecruitPull(eventId)" in RECRUIT
    assert "api.getRecruitPull(eventId, j.id)" in RECRUIT
    assert "useAttendeeJob(view.running_job" in RECRUIT
    assert re.search(r"<RosterImport[\s\S]*?initial=\{pull\.preview\}", RECRUIT)
    # 끝난 작업마다 화면 보기를 다시 읽는다(시험 확인 시각 → [접수 열기])
    assert "void reload()" in RECRUIT[RECRUIT.index("const onFinish"):RECRUIT.index("const job = useAttendeeJob")]


def test_roster_import_accepts_webapp_preview():
    """3단계 마법사: initial을 주면 파일 걸음을 건너뛰고 그 import_id를 맡는다(떠나면 취소)."""
    assert "initial?: RosterImportPreview | null" in IMPORT
    assert "useState<Step>(initial ? 'columns' : 'file')" in IMPORT
    assert "useRef<string | null>(initial?.import_id ?? null)" in IMPORT
    # 웹 앱 가져오기면 '다른 파일 고르기' 대신 가져오기 취소
    assert "onBack={() => void (fromPull ? cancel() : restart())}" in IMPORT
    # 연락처 변경·취소 '확인 필요'(conflicts) — 기본은 명단 값 유지
    assert "연락처 변경·참석 취소" in IMPORT and "(choices[k] ?? '명단') === c" in IMPORT
    for k in ("contact_changed", "cancel_check", "waitlist"):
        assert f"preview.{k}" in IMPORT, k
    # 업로드 경로는 그대로(.webapp.json을 받지 않음)
    assert "const ACCEPT = '.xlsx,.csv,.tsv,.txt'" in IMPORT


def test_recruit_intake_parts():
    # 시험 신청 관문(질문 22)·대기 목록과 명단으로 올리기(질문 20)·포스터 QR·주소 교체·구글 쪽 모두 지우기
    assert "function TestGate" in RECRUIT and "!!inputs.test_checked_at" in RECRUIT
    assert "api.getWaitlist(eventId)" in RECRUIT
    assert "api.promoteWaitlist(eventId, root, r.revision)" in RECRUIT     # 명단 revision CAS
    assert "!e.promoted_at" in RECRUIT
    assert "api.recruitPosterQr(eventId, { replace })" in RECRUIT and "r.result === 'other'" in RECRUIT
    assert "state.rotate({})" in RECRUIT
    assert "purgeConfirmText(pageId)" in RECRUIT and "confirmPhrase={phrase}" in RECRUIT
    assert "{ all: true, confirm: phrase }" in RECRUIT
    # 공개 주소 QR은 공용 부품(서버 SVG), 주소 공지 안내(2-2 사칭 위험)
    assert re.search(r"<QrView[\s\S]*?access=\"apply\"", RECRUIT)
    assert "공문·부서 홈페이지" in RECRUIT


def test_recruit_narrow_screen_is_read_only():
    assert "useWideScreen()" in RECRUIT and "readOnly={!wide}" in RECRUIT
    assert "disabled={readOnly || form.busy}" in RECRUIT


def test_recruit_preview_mirrors_page_html_without_raw_html():
    """[미리보기]는 Page.html과 같은 순서의 React 모양(웹 앱 원문을 HTML로 띄우지 않음, 계약 시험과 같은 규칙)."""
    page_html = (Path(recruit.__file__).parent / "gas" / "Page.html").read_text(encoding="utf-8")
    for title in ("개인정보 수집·이용 동의", "안내 연락(문자·메일)을 위한 연락처 수집·이용 동의",
                  "차량번호의 주차 관리 업체 제공 동의", "개인정보 국외 보관 동의", "만 14세 이상입니다", "이미 신청했고 취소하려면"):
        assert title in page_html, title
        assert title in RECRUIT, title
    assert "이 주소가 맞는지는 부서 공지(공문·홈페이지)에 실린 주소와 비교하거나" in page_html
    assert "이 주소가 맞는지는 부서 공지(공문·홈페이지)에 실린 주소와 비교하거나" in RECRUIT
    assert not re.search(r"srcDoc|dangerouslySetInnerHTML|innerHTML", RECRUIT)


def test_recruit_no_polling():
    code = _code(RECRUIT) + _code(SETUP)
    assert "setInterval" not in code
    # [새로 보기]·연결 시험은 사람이 누를 때만(질문 11)
    assert "countAttendeePage" not in code


# ---- 설치 안내 마법사 -------------------------------------------------------------------------

def test_setup_wizard_follows_design_steps():
    """2-4 걸음 순서: 계정 → 시트 → 매니페스트·스크립트 → 열쇠 → 배포 → 주소 → 연결 시험 → 트리거 → 고지 연락처 → 띠·공지 → 시험 제출."""
    order = ["id: 'account'", "id: 'sheet'", "id: 'script'", "id: 'key'", "id: 'deploy'", "id: 'url'", "id: 'check'",
             "id: 'trigger'", "id: 'notice'", "id: 'banner'", "id: 'test'"]
    pos = [SETUP.index(o) for o in order]
    assert pos == sorted(pos)
    for needle in ("실행: 나", "모든 사용자", "Google 계정이 있는 모든 사용자", "확인되지 않은 앱", "고급",
                   "installTrigger", "ADMIN_KEY", "매니페스트", "This application was created by a Google Apps Script user",
                   "공문·부서 홈페이지", "누구와도 공유하지 않습니다", "2단계 인증", "새 버전", "기존 열쇠 넣기"):
        assert needle in SETUP, needle
    # Code.gs의 트리거 설치 함수 이름과 같다
    code_gs = (Path(recruit.__file__).parent / "gas" / "Code.gs").read_text(encoding="utf-8")
    assert "function installTrigger()" in code_gs


def test_setup_wizard_uses_shared_parts_and_no_auto_check():
    for part in ("ScriptCopyPanel", "WebappKeyPanel", "WebappCheckTable", "PrivacyAckEditor", "EvidenceAcksEditor",
                 "webappUrlHint"):
        assert part in SETUP, part
    assert "api.saveAttendeePageSettings({ ...base, ...patch })" in SETUP
    # 연결 시험은 단추로만 — useEffect 안에서 부르지 않는다
    for m in re.finditer(r"useEffect\(\(\) => \{([\s\S]*?)\n  \}, \[", SETUP):
        assert "attendeePagesCheck" not in m.group(1)
    assert "onClick={() => void runCheck()}" in SETUP
    # 열쇠 원문은 이 화면이 다루지 않는다(WebappKeyPanel 안에만)
    assert "createWebappKey" not in SETUP and ".key)" not in SETUP


def test_setup_wizard_done_marks_follow_check():
    """걸음 완료는 저장된 설정·열쇠 상태·연결 시험 결과로만(사람 체크 상자나 브라우저 저장소 없음)."""
    fn = SETUP[SETUP.index("function checkPassed"):]
    fn = fn[:fn.index("\n}\n")]
    for needle in ("c.access === 'ok'", "c.script_version === c.expected_version", "c.page_version === c.expected_page_version",
                   "c.timezone_ok === true", "c.key_saved"):
        assert needle in fn, needle
    assert not re.search(r"localStorage|sessionStorage", _code(SETUP))
