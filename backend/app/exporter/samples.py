"""지어낸 예시 원고 — kordoc 회귀 표본과 '한글에서 열어 보기' 예시 HWPX 4종(docs/stage2-design.md 8장).

모든 값은 지어낸 것이다(가상 학교·가상 부서·가상 번호). 실제 문서 원문·개인정보를 넣지 않는다.

    python -m app.exporter.samples <출력 폴더>      # 예시 HWPX 4종(+PDF·평문·붙임) 만들기
    python -m app.exporter.samples --fingerprint    # 회귀 지문 다시 계산(버전을 올릴 때만, regress 참고)
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import zipfile
from pathlib import Path

from app.contracts import OfficialHead

# ---- 예시 원고(현재본 꼴: 평문 날짜, 경계 주석 포함) ----------------------------------------

PLAN = """# 2027학년도 가상 연구성과 공유회 계획(안)

학내 연구성과를 구성원과 나누고 분야 간 협업 과제를 발굴하고자 아래와 같이 공유회를 개최하고자 함.

## 1. 행사 개요

<!-- block:개요 sha=0a1b2c -->
| 구분 | 내용 |
|---|---|
| 행사명 | 2027학년도 가상 연구성과 공유회 |
| 일시 | 2027. 3. 18.(목) 14:00~17:00 |
| 장소 | 가상관 101호 세미나실 |
| 대상 | 교직원·대학원생 40명 |
| 주최 | 가상연구처 |
| 소요 예산 | 1,080,000원 |
<!-- /block -->

## 2. 세부 진행

<!-- block:진행 sha=1b2c3d -->
| 시각 | 분 | 순서 | 담당 | 비고 |
|---|---|---|---|---|
| 14:00 | 10 | 개회 및 인사말씀 | 가상연구지원팀 | 마이크 2 |
| 14:10 | 80 | 성과 발표(4팀) | 발표자 | 화면 |
| 15:30 | 20 | 휴식 | | 다과 |
| 15:50 | 60 | 토론·네트워킹 | 사회자 | |
| 16:50 | 10 | 폐회 | 가상연구지원팀 | |
<!-- /block -->

## 3. 소요 예산

<!-- block:예산 sha=2c3d4e -->
| 연번 | 항목 | 산출근거 | 금액(원) | 비고 |
|---|---|---|---|---|
| 1 | 다과비 | 5,000원 × 40명 | 200,000 | |
| 2 | 현수막 제작 | 60,000원 × 2개 | 120,000 | 실내·실외 |
| 3 | 자료집 인쇄 | 4,000원 × 40부 | 160,000 | |
| 4 | 발표 사례금 | 150,000원 × 4명 | 600,000 | |
| 합계 | | | 1,080,000 | |
<!-- /block -->

## 4. 행정사항(추진 일정)

- 2027. 2. 4.(목) 내부결재 상신
- 2027. 3. 11.(목) 장소 사용 신청 마감
- 2027. 3. 17.(수) 리허설·최종 점검

붙임  1. 세부 일정표 1부.
"""

BUDGET = """# 2027학년도 가상 연구성과 공유회 예산표

<!-- block:예산 sha=2c3d4e -->
| 연번 | 항목 | 산출근거 | 금액(원) | 비고 |
|---|---|---|---|---|
| 1 | 다과비 | 5,000원 × 40명 | 200,000 | |
| 2 | 현수막 제작 | 60,000원 × 2개 | 120,000 | 실내·실외 |
| 3 | 자료집 인쇄 | 4,000원 × 40부 | 160,000 | |
| 4 | 발표 사례금 | 150,000원 × 4명 | 600,000 | |
| 합계 | | | 1,080,000 | |
<!-- /block -->

재원: 가상 연구지원 사업비
"""

COOP = """수신  수신자 참조
제목  2027학년도 가상 연구성과 공유회 개최에 따른 업무 협조 요청

1. 관련: 가상연구지원팀-123(2027. 2. 10.), "2027학년도 가상 연구성과 공유회 계획(안)"
2. 위 호와 관련하여 2027학년도 가상 연구성과 공유회를 아래와 같이 개최하고자 하오니 업무에 협조하여 주시기 바랍니다.
   가. 행사명: 2027학년도 가상 연구성과 공유회
   나. 일시: 2027. 3. 18.(목) 14:00~17:00
   다. 장소: 가상관 101호 세미나실
   라. 참석 인원: 40명
   마. 협조 요청 사항: 붙임 1 참고
3. 회신: 2027. 3. 4.(목)까지 전자우편 <!-- block:연락처 sha=3d4e5f -->가상연구지원팀 000-0000<!-- /block -->

붙임  1. 부서별 업무 협조 요청 내용 1부.
      2. 2027학년도 가상 연구성과 공유회 계획(안) 1부.  끝.

--- 붙임 1 (별도 파일) ---

<!-- block:협조 sha=4e5f6a -->
| 연번 | 부서 | 요청 내용 | 기한 | 회신 방법 |
|---|---|---|---|---|
| 1 | 가상시설팀 | 의자 40개·탁자 10개 배치 | 2027. 3. 17. | 전자우편 |
| 2 | 가상정보팀 | 무선 마이크 2개·빔프로젝터 점검 | 2027. 3. 17. | 전화 |
| 3 | 가상홍보팀 | 행사 사진 촬영 | 2027. 3. 18. | 전자우편 |
<!-- /block -->
"""

PAGEBREAK = """# 가상 학술 세미나 진행 시나리오

## 진행표

| 시각 | 분 | 순서 | 담당 | 비고 |
|---|---|---|---|---|
| 14:00 | 5 | 개식 | 사회자 | |
| 14:05 | 10 | 인사말씀 | 가상연구처장 | 마이크 |
| 14:15 | 60 | 발표 세션 | 발표자 | 화면 |
| 15:15 | 15 | 질의응답 | 사회자 | |
| 15:30 | 5 | 폐식 | 사회자 | |

〔쪽나눔〕

## 사회자 대본

| 순서 | 멘트 | 지문 |
|---|---|---|
| 개식 | 지금부터 가상 학술 세미나를 시작하겠습니다. | (음향: 개식 음악) |
| 인사말씀 | 가상연구처장님의 인사말씀이 있겠습니다. | (단상 안내) |
| 폐식 | 이것으로 모든 순서를 마치겠습니다. 감사합니다. | (음향: 폐식 음악) |

〔쪽나눔〕

## 준비물 점검

- 무선 마이크 2개와 예비 건전지
- 발표 자료 사전 수합(2027. 3. 17.까지)
"""

OFFICIAL = OfficialHead(org="가상대학교", to_default="수신자 참조")

# 예시 파일 이름 → (모듈 id, 원고)
EXAMPLES: dict[str, tuple[str, str]] = {
    "1_계획서": ("plan", PLAN),
    "2_예산표": ("budget_table", BUDGET),
    "3_협조공문": ("coop_letter", COOP),
    "4_쪽나눔_시나리오": ("scenario", PAGEBREAK),
}


# ---- 회귀 지문 --------------------------------------------------------------------------

REGRESS_FILE = Path(__file__).resolve().parent / "regress.json"


def regress_cases() -> dict[str, tuple[str, list[str]]]:
    """회귀 표본: 이름 → (kordoc 입력 Markdown, generate 옵션). 후처리 전 kordoc 출력만 비교한다."""
    from app.exporter.kordoc import build_generate_options
    from app.exporter.markdown import prepare_for_kordoc, split_attachment, split_official_head, strip_comments
    plan_md = prepare_for_kordoc(PLAN)
    body = split_official_head(strip_comments(split_attachment(COOP).body))
    coop_md = prepare_for_kordoc(f"# {body.title}\n\n{body.body.strip()}\n")
    return {
        "plan": (plan_md, build_generate_options(preset="계획서", total_row="bottom", font="신명조")),
        "coop_letter": (coop_md, build_generate_options(preset="기안문", font="신명조",
                                                        doc_head={"org": "가상대학교", "to": "수신자 참조"},
                                                        end_mark=False)),
    }


def hwpx_fingerprint(path: Path) -> str:
    """본문·서식 XML만으로 만든 지문(zip 시각·압축과 무관)."""
    h = hashlib.sha256()
    with zipfile.ZipFile(path) as z:
        for name in ("Contents/header.xml", "Contents/section0.xml"):
            h.update(name.encode())
            h.update(z.read(name))
    return h.hexdigest()


def compute_fingerprints(k) -> dict[str, str]:
    out = {}
    with tempfile.TemporaryDirectory(prefix="uou_regress_") as tmp:
        for name, (md, opts) in regress_cases().items():
            p = Path(tmp) / f"{name}.hwpx"
            k.generate(md, p, opts)
            out[name] = hwpx_fingerprint(p)
    return out


def write_examples(out_dir: Path, *, pdf: bool = True, node_path: str | None = None) -> list[Path]:
    """예시 4종을 out_dir에 만든다. 만든 파일 경로 목록."""
    from app.exporter.service import ExportOptions, export_document
    out_dir.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    for stem, (module, md) in EXAMPLES.items():
        fmts = ["hwpx", "pdf"] if pdf else ["hwpx"]
        res = export_document(md, out_dir, ExportOptions(module_id=module, stem=stem, formats=fmts, official=OFFICIAL),
                              node_path=node_path)
        made += [f.path for f in res.files]
    return made


def _main(argv: list[str]) -> int:
    from app.exporter.kordoc import KORDOC_VERSION, Kordoc
    if argv and argv[0] == "--fingerprint":
        fp = compute_fingerprints(Kordoc.locate())
        REGRESS_FILE.write_text(json.dumps({"kordoc": KORDOC_VERSION, "fingerprints": fp}, ensure_ascii=False, indent=2) + "\n",
                                encoding="utf-8")
        print(f"회귀 지문을 다시 썼습니다: {REGRESS_FILE}")
        return 0
    if not argv:
        print(__doc__)
        return 2
    for p in write_examples(Path(argv[0]).expanduser()):
        print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
