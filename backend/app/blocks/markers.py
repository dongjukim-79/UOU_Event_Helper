"""고정 블록 표식 목록(docs/stage2-design.md 2-3).

AI 원고에는 숫자·개인정보가 들어가는 표·칸 자리에 표식만 쓰게 하고, 코드가 바꿔 끼운다.
표식 이름(key)은 〔…〕 안의 글자다. 경계 주석에는 표 표식의 '표:'를 뗀 이름을 쓴다
(〔표:예산〕 → <!-- block:예산 … -->, 〔내빈:2〕 → <!-- block:내빈:2 … -->).

- table: 표. 줄을 통째로 차지한다.
- lines: 여러 줄 묶음(공문 사실 줄, 붙임 목록 등). 줄을 통째로 차지한다.
- inline: 줄 안의 칸(이름·연락처). 같은 줄 안에서 바꾼다.

〔쪽나눔〕은 고정 블록이 아니라 내보내기 지시 표식이다. 원고에 끝까지 남고 '남은 표식' 검사에서 뺀다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

BlockKind = Literal["table", "lines", "inline"]

PAGE_BREAK = "〔쪽나눔〕"
PAGE_BREAK_KEY = "쪽나눔"

# 〔…〕 안에는 줄바꿈·괄호 없이 1~20자
MARKER_RE = re.compile(r"〔([^〔〕\n]{1,20})〕")
GUEST_RE = re.compile(r"^내빈:(\d{1,3})$")
AFFILIATION_RE = re.compile(r"^소속:(\d{1,3})$")


@dataclass(frozen=True)
class MarkerSpec:
    key: str                  # 〔…〕 안의 글자. 내빈은 '내빈:n' 꼴(대표 key '내빈')
    kind: BlockKind
    repeatable: bool = False  # 여러 번 나와도 됨(〔내빈:n〕·〔사회자〕)
    core: bool = True         # 설계 2-3 표에 있는 표식. False는 I 단위가 덧붙인 확장 표식
    description: str = ""


MARKERS: dict[str, MarkerSpec] = {s.key: s for s in [
    # ---- 설계 2-3 ----
    MarkerSpec("표:개요", "table", description="행사명·일시(요일)·장소·대상·인원·주최·예산 합계"),
    MarkerSpec("표:진행", "table", description="program의 구획·시각·분·순서·담당·비고"),
    MarkerSpec("표:발표", "table", description="발표 행의 순서·소속·주제·분"),
    MarkerSpec("표:예산", "table", description="예산표(비목 소계, 합계 행)"),
    MarkerSpec("표:협조", "table", description="부서별 협조 요청 표(장비 요청 행 포함)"),
    MarkerSpec("표:장소", "table", description="장소 신청 정리표 + 기한·경유·제출처"),
    MarkerSpec("연락처", "inline", description="담당 부서·이름·전화(프로필)"),
    MarkerSpec("사회자", "inline", repeatable=True, description="사회자 소속·직위·이름"),
    MarkerSpec("내빈", "inline", repeatable=True, description="n번째 내빈의 소속·직위·이름(〔내빈:n〕)"),
    # ---- 확장(10장 범위 표의 '코드가 만드는 부분' 중 2-3 표에 표식이 없는 것) ----
    MarkerSpec("표:시상", "table", core=False, description="경진대회 시상 내역(상명·팀 수·상금)"),
    MarkerSpec("일정", "lines", core=False, description="계획서 행정사항(추진 일정) 날짜 줄"),
    MarkerSpec("붙임", "lines", core=False, description="붙임 목록(공문이면 '끝.' 포함)"),
    MarkerSpec("머리", "lines", core=False, description="공문 수신·제목 줄 / 보도자료 머리·배포일 줄"),
    MarkerSpec("사실", "lines", core=False, description="공문 가~라 사실 줄(행사명·일시·장소·인원)"),
    MarkerSpec("관련", "inline", core=False, description="공문 '관련' 줄의 내부결재 번호·계획(안) 이름"),
    MarkerSpec("회신", "inline", core=False, description="공문 회신 기한·방법"),
    # 질문 6(docs/stage3-design.md 2-7): 내빈 소속 칸. 2026-11-20 D4로 지침은 소속을 그대로 싣고 이 표식을 쓰라고 하지
    # 않지만, AI가 쓰거나 옛 원고에 남은 〔소속:n〕은 코드가 끼운다
    MarkerSpec("소속", "inline", repeatable=True, core=False, description="n번째 내빈의 소속(〔소속:n〕)"),
    # ---- 3단계 안내 문안(docs/stage3-design.md 3-5). 대상군·문자/메일마다 되풀이되므로 모두 repeatable.
    # 받는 사람별 칸 〔받는분〕·〔좌석〕은 고정 블록이 아니다 — 내보낼 때 사람마다 app.notice가 채운다 ----
    MarkerSpec("안내:사실", "lines", repeatable=True, core=False, description="안내 일시·장소·도착·기타 링크 줄"),
    MarkerSpec("안내:좌석", "lines", repeatable=True, core=False, description="좌석 배치도 링크 줄"),
    MarkerSpec("안내:주차", "lines", repeatable=True, core=False, description="주차 안내 문구·링크 줄"),
    MarkerSpec("안내:문의", "inline", repeatable=True, core=False, description="문의처(프로필 부서·이름·전화)"),
    MarkerSpec("안내:발신", "inline", repeatable=True, core=False, description="보내는 사람(프로필 부서·이름)"),
    # ---- 7단계 결과보고(docs/stage7-design.md 3-1-2·3-1-3). 숫자·사람 입력 칸은 모두 코드가 끼운다 ----
    MarkerSpec("표:변경", "table", core=False, description="계획 대비 바뀐 일시·장소·인원 + 사유(사람)"),
    MarkerSpec("표:참석", "table", core=False, description="정원·신청·출석·출석률·참여율·역할 구분별"),
    MarkerSpec("표:성과", "table", core=False, description="정량 목표 대비 실적·결과물(전년 대비)"),
    MarkerSpec("표:만족도", "table", core=False, description="문항 평균 표 + 5점 평균·100점·응답률·목표 한 줄"),
    MarkerSpec("주관식요약", "lines", core=False, description="5단계에서 사람이 확정한 주관식 요약"),
    MarkerSpec("표:집행", "table", core=False, description="계획 예산·집행액(확정 영수증 합계)·집행률·비목별 계획"),
    MarkerSpec("질의응답", "lines", core=False, description="국가R&D 질의응답 요지(사람 입력 그대로)"),
    MarkerSpec("사진", "lines", core=False, description="현장 사진 붙임(그림·칸·캡션·촬영일)"),
    MarkerSpec("표:개요요약", "table", core=False, description="1장 요약 개요(행사명·일시·장소·실제 참석)"),
    MarkerSpec("표:성과요약", "table", core=False, description="1장 요약 성과(출석·만족도·집행 각 한 줄)"),
    MarkerSpec("표:예산대비", "table", core=False, description="사업단 표지 계획/실제 예산 표"),
    MarkerSpec("표지서명", "lines", core=False, description="사업단 표지 '상기와 같이…'·날짜·신청인·사업단장 귀하"),
]}


def marker(key: str) -> str:
    """key → 표식 글자 ('표:예산' → '〔표:예산〕')."""
    return f"〔{key}〕"


def spec_of(key: str) -> MarkerSpec | None:
    """표식 key의 선언. 〔내빈:n〕은 '내빈' 선언. 모르는 key면 None."""
    if GUEST_RE.match(key):
        return MARKERS["내빈"]
    if AFFILIATION_RE.match(key):
        return MARKERS["소속"]
    if key in ("내빈", "소속"):
        return None      # 번호 없는 내빈·소속 표식은 쓰지 않는다
    return MARKERS.get(key)


def is_block_key(key: str) -> bool:
    return spec_of(key) is not None


def boundary_name(key: str) -> str:
    """경계 주석에 쓰는 이름. 표 표식은 '표:'를 뗀다."""
    return key[2:] if key.startswith("표:") else key


def key_from_boundary(name: str) -> str:
    """경계 주석 이름 → 표식 key."""
    if f"표:{name}" in MARKERS:
        return f"표:{name}"
    return name


def guest_key(no: int) -> str:
    return f"내빈:{no}"


def affiliation_key(no: int) -> str:
    return f"소속:{no}"
