"""2단계 남은 문제 — 갈래 합치기 회귀 시험. 값은 모두 지어낸 것이다.

stale 갈래(검사 입력 지문의 검사 규칙 판)와 checks 갈래(검사 종류 분리·판 올림)가 맞물리는지 본다:
옛 판에서 옛 종류('상투구')로 저장된 대조 결과는, 판이 올라간 지금 실제 검사기로 다시 검사되어 새 종류
('기관명 겹침')로 보인다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.checks import version as checks_version
from app.contracts import Finding
from app.docs import stale as doc_stale
from app.docs import store as ds
from app.events.schema import Budget, BudgetItem, EventInput, Venue
from app.events.store import EventStore

KST = timezone(timedelta(hours=9))
DOC = "# 가상 계획\n\nㅇ 본교 가상대학교 구성원이 함께 참여함\n"


@pytest.fixture
def ev(tmp_path):
    store = EventStore(tmp_path / "행사")
    event, name = store.create(EventInput(
        title="가상 연구성과 공유회", kind="공유회", purpose="성과 공유",
        starts_at=datetime(2026, 12, 4, 14, 0, tzinfo=KST), ends_at=datetime(2026, 12, 4, 17, 0, tzinfo=KST),
        venue=Venue(name="가상관 101호", kind="강의실"),
        budget=Budget(source="가상사업비", items=[BudgetItem(name="다과비", unit_price=5000, quantity=40, unit="명")]),
    ))
    return event, store.root / name


def test_old_kind_findings_rechecked_with_new_kind_after_version_bump(ev, monkeypatch):
    event, folder = ev
    now_version = checks_version.CHECKS_VERSION
    old = [Finding(level="주의", kind="상투구", message="'본교 가상대학교'는 겹칩니다.", line=3)]

    # 옛 판으로 저장(옛 규칙의 종류 '상투구')
    monkeypatch.setattr(checks_version, "CHECKS_VERSION", "2026-11-16.0-가상")
    ds.save_doc(event, folder, "plan", DOC, None, checker=lambda *a: old)
    meta = ds.read_meta(folder, "plan")
    disk = ds.read_part(folder, "plan")
    assert meta.findings == old

    # 지금 판으로 돌아오면 지문이 달라 실제 검사기로 다시 검사한다 — 같은 줄이 새 종류로 나온다
    monkeypatch.setattr(checks_version, "CHECKS_VERSION", now_version)
    got = doc_stale.current_findings(event, folder, "plan", meta, disk, checker=ds.default_checker)
    dup = [f for f in got if "본교" in f.message]
    assert dup and {f.kind for f in dup} == {"기관명 겹침"}
    assert all(f.kind != "상투구" for f in dup)


def test_checks_version_has_single_home():
    """판 상수는 app.checks.version 한 곳에만 둔다(지문은 호출 때 그 모듈 속성을 읽는다)."""
    from pathlib import Path

    app_dir = Path(ds.__file__).resolve().parents[1]
    homes = [p.relative_to(app_dir).as_posix() for p in app_dir.rglob("*.py")
             if "CHECKS_VERSION =" in p.read_text(encoding="utf-8")]
    assert homes == ["checks/version.py"]
