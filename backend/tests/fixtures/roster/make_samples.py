"""명단 가져오기 시험 표본 만들기 — 모두 지어낸 값(docs/stage3-design.md 9장·11-2 허용 형태).

이름 '가상NN', 전화 010-0000-00NN, 메일 userNN@example.com, 차량번호는 오르는 숫자 꼴(12가3456 등),
주민번호 꼴은 900101-1234567, 학번 꼴은 1씩 오르는 8자리 숫자에 행 번호를 더한 값만 쓴다. 실제 사람·번호가 아니다.

    cd backend && .venv/bin/python tests/fixtures/roster/make_samples.py   # 이 폴더에 다시 만든다
"""
from __future__ import annotations

import csv
import io
import sys
from pathlib import Path

from openpyxl import Workbook

HERE = Path(__file__).resolve().parent
PLATES = ["12가3456", "없음", "34나5678", "", "서울 12 가 3456", "1가1111", "차 없어요", "23다4567"]
ORGS = ["가상대학교 공과대학", "가상기관 연구소", "울산대학교 교무처"]
POSITIONS = ["교수", "팀장", "연구원"]


def person(i: int) -> dict:
    return dict(name=f"가상{i:02d}", org=ORGS[i % 3], pos=POSITIONS[i % 3], phone=f"010-0000-{i:04d}",
                email=f"user{i:02d}@example.com", plate=PLATES[i % len(PLATES)])


GF_HEAD = ["타임스탬프", "이메일 주소", "성함을 입력해 주세요", "소속(학과/부서)", "직위",
           "휴대전화 번호 (- 포함)", "차량번호 (주차등록이 필요한 경우만)",
           "개인정보 수집·이용에 동의하십니까?", "안내 문자 발송을 위한 연락처 이용에 동의하십니까?",
           "차량번호를 주차 관리 업체 시스템에 입력하는 것에 동의하십니까?"]


def googleform_rows() -> list[list]:
    """구글폼 응답 꼴: 질문 문장 머리 1줄, 휴대전화 열이 차량번호 열보다 앞, 같은 사람 2회 제출(공백·하이픈만 다름).
    가상05는 연락 미동의, 가상02는 주차업체 미동의(차량번호 있음)."""
    rows: list[list] = [GF_HEAD]
    for i in range(1, 9):
        p = person(i)
        contact = "동의하지 않습니다" if i == 5 else "동의합니다"
        parking = "동의하지 않음" if i == 2 else "동의함"
        rows.append([f"2026-11-02 15:0{i}:00", p["email"], p["name"], p["org"], p["pos"],
                     p["phone"].replace("-", "") if i % 2 else p["phone"], p["plate"], "동의합니다",
                     contact, parking])
    p = person(3)
    rows.append(["2026-11-03 09:00:00", p["email"], " 가상 03 ", p["org"], "부교수", "01000000003",
                 p["plate"], "동의합니다", "동의합니다", "동의함"])
    return rows


def build(out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)

    # 1) 구글폼 응답(xlsx) + 같은 내용 CSV 인코딩 4종
    rows = googleform_rows()
    wb = Workbook()
    ws = wb.active
    ws.title = "설문지 응답 시트1"
    for r in rows:
        ws.append(r)
    wb.save(out / "googleform.xlsx")
    for enc, name in [("utf-8", "gf_utf8.csv"), ("utf-8-sig", "gf_utf8sig.csv"), ("cp949", "gf_cp949.csv")]:
        with open(out / name, "w", encoding=enc, newline="") as f:
            csv.writer(f).writerows(rows)
    buf = io.StringIO()
    csv.writer(buf, delimiter="\t", lineterminator="\r\n").writerows(rows)
    (out / "gf_utf16.txt").write_bytes(b"\xff\xfe" + buf.getvalue().encode("utf-16-le"))

    # 2) 엑셀 수기 명단: 제목 병합 행, 빈 행, 머리 2줄(가로·세로 병합), 소속 세로 병합, 글자 사이 공백 머리, 합계 행
    wb = Workbook()
    ws = wb.active
    ws.title = "명단"
    ws["A1"] = "2026 가상 행사 참석자 명단"
    ws.merge_cells("A1:G1")
    ws.append([])
    ws.append(["연번", "인적사항", None, None, "연락처", None, "비고"])            # 3행
    ws.merge_cells("B3:D3")
    ws.merge_cells("E3:F3")
    ws.merge_cells("A3:A4")
    ws.merge_cells("G3:G4")
    ws.append([None, "소속", "직 위", "성 명", "핸드폰", "E-mail", None])          # 4행
    for i in range(10, 16):
        p = person(i)
        ws.append([i - 9, p["org"], p["pos"], f"가 상 {i}", int(p["phone"].replace("-", "")),
                   p["email"].upper(), "단상" if i == 10 else None])
    ws.merge_cells("B5:B7")
    ws.append([None, "합계", None, "6명", None, None, None])
    wb.save(out / "manual.xlsx")

    # 3) UWIN에서 받은 꼴: 학번/사번 열(머리로 버림) + 시트 2개
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["번호", "학번/사번", "성명", "소속", "직급"])
    for i in range(20, 25):
        p = person(i)
        ws.append([i - 19, f"{12345678 + i}", p["name"], p["org"], p["pos"]])
    wb.create_sheet("메모").append(["이 시트는 메모"])
    wb.save(out / "uwin_like.xlsx")

    # 4) 민감 값이 엉뚱한 머리 아래 있는 꼴(값 형태로 버림): 식별번호(주민번호 꼴), ID(계좌 꼴), 빈 머리(학번 꼴)
    wb = Workbook()
    ws = wb.active
    ws.title = "명단"
    ws.append(["성명", "소속", "식별번호", "ID", "", "비고"])
    for i in range(30, 34):
        p = person(i)
        ws.append([p["name"], p["org"], "900101-1234567", "123-456-789012", f"{12345678 + i}", "확인"])
    wb.save(out / "sensitive.xlsx")
    return sorted(x.name for x in out.iterdir() if x.suffix != ".py")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    print("ok", build(target))
