"""3단계 화면 갈래 B(인쇄·자리배치·주차·안내·설정 > 주차) 시험.

프런트에 시험 도구가 없어 두 가지로 본다.
1. 순수 계산(frontend/src/pages/stage3/screenLogicB.ts)을 node의 타입 지우기로 바로 돌린다(frontend/tests/stage3b.test.mjs).
   node가 없거나 22.6보다 옛 판이면 건너뛴다.
2. 화면 파일 원문 대조: 부르는 api 함수가 api.ts에 있는지, 개인정보를 주소·저장소·console에 남기지 않는지,
   계산 규칙이 백엔드와 같은지(명패 대상·자리배치 대상·번호판 정규식).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
STAGE3 = FRONT / "src" / "pages" / "stage3"
API_TS = (FRONT / "src" / "api.ts").read_text(encoding="utf-8")
PAGES = ["PrintPage.tsx", "SeatingPage.tsx", "ParkingPage.tsx", "NoticePage.tsx", "ParkingSettingsPage.tsx"]
LOGIC = STAGE3 / "screenLogicB.ts"


def _node() -> str | None:
    node = shutil.which("node")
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
        [node, "--experimental-strip-types", "--no-warnings", "--test", str(FRONT / "tests" / "stage3b.test.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert re.search(r"^# fail 0$", proc.stdout, re.M), proc.stdout[-2000:]


def _src(name: str) -> str:
    return (STAGE3 / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("page", PAGES)
def test_pages_call_only_existing_api_functions(page):
    text = _src(page)
    called = set(re.findall(r"\bapi\.(\w+)\(", text))
    assert called, page
    for fn in called:
        assert re.search(rf"^\s*{fn}: ", API_TS, re.M), f"{page}: api.{fn}이 api.ts에 없습니다"


@pytest.mark.parametrize("page", [*PAGES, "screenLogicB.ts"])
def test_pages_do_not_keep_personal_values(page):
    """명단 값은 화면 상태에만 — localStorage·sessionStorage·console·주소 쿼리에 남기지 않는다(7-2)."""
    text = _src(page)
    for bad in ("localStorage", "sessionStorage", "console.", "indexedDB"):
        assert bad not in text, f"{page}: {bad}"
    # 주소에 사람 id·연락처를 붙이지 않는다(쿼리 문자열을 직접 만들지 않음)
    assert not re.search(r"[`'\"][^`'\"]*\?(?:ids|attendee|phone|email|plate)=", text), page


def test_logic_has_only_type_imports():
    """node가 타입만 지우고 바로 돌릴 수 있게, 계산 파일은 값 import가 없어야 한다."""
    text = LOGIC.read_text(encoding="utf-8")
    for line in re.findall(r"^import .*$", text, re.M):
        assert line.startswith("import type"), line


def test_plate_rule_matches_backend():
    from app.privacy.patterns import PLATE_CORE_RE
    text = LOGIC.read_text(encoding="utf-8")
    m = re.search(r"const PLATE_CORE = /(.+)/\n", text)
    assert m and m.group(1) == PLATE_CORE_RE.pattern


def test_nameplate_and_seating_rules_match_backend():
    """화면의 대상 계산이 백엔드와 같은 사람을 고르는지 지어낸 명단으로 대조한다(node로 TS를 돌린다)."""
    node = _node()
    if node is None:
        pytest.skip("node 22.6 이상이 없습니다")
    import json

    from app.contracts import Attendee, NameplateInputs, SeatingPlan
    from app.printing.nameplate import targets
    from app.seating.suggest import eligible

    people = [
        Attendee(id="a_01", name="가상01", category="내빈", precedence=2),
        Attendee(id="a_02", name="가상02", category="참석자"),
        Attendee(id="a_03", name="가상03", category="발표자", attendance="불참"),
        Attendee(id="a_04", name="가상04", category="참석자", nameplate=True, precedence=1),
        Attendee(id="a_05", name="가상05", category="내빈", nameplate=False),
        Attendee(id="a_06", name="가상06", category="스태프", tags=["단상"]),
        Attendee(id="a_07", name="가상07", category="발표자"),
    ]
    expect = {
        "np0": [a.id for a in targets(people, NameplateInputs(include_attendees=False))],
        "np1": [a.id for a in targets(people, NameplateInputs(include_attendees=True))],
        "stage": [a.id for a in eligible(people, SeatingPlan(kind="stage"))],
        "banquet": [a.id for a in eligible(people, SeatingPlan(kind="banquet"))],
    }
    data = json.dumps([a.model_dump(mode="json") for a in people], ensure_ascii=False)
    script = (
        f"import * as L from {json.dumps(LOGIC.as_uri())};\n"
        f"const p = {data};\n"
        "console.log(JSON.stringify({np0: L.nameplateTargets(p, false).map(a => a.id),"
        " np1: L.nameplateTargets(p, true).map(a => a.id),"
        " stage: L.seatingEligible(p, 'stage').map(a => a.id),"
        " banquet: L.seatingEligible(p, 'banquet').map(a => a.id)}))\n"
    )
    proc = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", script],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == expect


def test_seating_print_call_is_declared():
    """자리배치 출력은 화면 B가 더한 api.startSeatingPrint(POST /print/seating)로 한다."""
    assert re.search(r"^\s*startSeatingPrint: \(id: string\) => request<JobView>\('POST', printPath\(id, 'seating'\)", API_TS, re.M)
    assert "api.startSeatingPrint(" in _src("SeatingPage.tsx")
