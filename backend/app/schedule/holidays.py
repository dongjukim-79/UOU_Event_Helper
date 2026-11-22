"""대한민국 공휴일(대체공휴일·선거일 포함) 내장 목록 — 사람이 넣지 않는다(피드백 T13, 2026-11-22).

자료는 `data/kr_holidays.json` 한 파일이다. 매년 우주항공청 월력요항(관보 게재)이 나오면 다음 해를 더해
앱 업데이트로 배포한다(웹에서 받아 오지 않는다 — 앱은 외부에 접속하지 않는다).
정부가 임시공휴일을 정하면 이 파일을 고친다. 개교기념일처럼 학교만 쉬는 날은 사용자가
설정 > 고급 > '학교 휴일'에 더한다(Settings.holidays_extra — 저장 칸 이름은 옛 그대로).

내장 파일이 덮는 해(COVERED_YEARS)에는 일정표가 '공휴일 목록 없음' 경고를 띄우지 않는다(planner.uncovered_years).
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "data" / "kr_holidays.json"


def _load(path: Path = DATA_FILE) -> tuple[dict[date, str], tuple[int, ...]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    names: dict[date, str] = {}
    years: list[int] = []
    for y, rows in raw["years"].items():
        year = int(y)
        years.append(year)
        for d, name in rows:
            day = date.fromisoformat(d)
            if day.year != year:
                raise ValueError(f"공휴일 파일의 {y}년 목록에 다른 해 날짜가 있습니다: {d}")
            names[day] = name
    return names, tuple(sorted(years))


HOLIDAY_NAMES, COVERED_YEARS = _load()
KR_HOLIDAYS: frozenset[date] = frozenset(HOLIDAY_NAMES)


def holiday_name(d: date) -> str | None:
    return HOLIDAY_NAMES.get(d)


def holidays(extra: Iterable[date] = ()) -> set[date]:
    """내장 공휴일 + 사용자가 더한 학교 휴일."""
    return set(KR_HOLIDAYS) | set(extra)
