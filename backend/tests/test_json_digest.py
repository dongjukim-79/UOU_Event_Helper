"""AI 작업 화면 — JSON 답의 원문 대신 쉬운 요약(app.llm.json_digest)."""
from app.llm.json_digest import DigestWriter
from app.llm.progress import ConsoleLog

ANSWER = """{
  "fields": {
    "title": {"value": "2027 신입생 오리엔테이션", "source": "s1", "evidence": "행사명: 2027 신입생 오리엔테이션", "confidence": "high"},
    "kind": {"value": null, "source": null, "evidence": "", "confidence": "low"},
    "date": {"value": "2027-02-25", "source": "s1", "evidence": "", "confidence": "high"},
    "venue.name": {"value": "대학본부 국제관", "source": "s1", "evidence": "", "confidence": "medium"}
  },
  "program": [{"start": "10:00", "end": "10:10", "title": "개회", "owner": "학장", "source": "s1"}],
  "budget_extra": [{"name": "다과", "category": "회의비", "unit_price": "5000", "source": "s1"}]
}"""


def _feed(text: str, *, force: bool, chunk: int = 7) -> list[str]:
    log = ConsoleLog()
    w = DigestWriter(log.writer(), force=force)
    for i in range(0, len(text), chunk):     # 조각조각 와도 같은 결과
        w.text(text[i:i + chunk])
    w.end()
    return log.lines()


def test_json_answer_becomes_plain_summary():
    lines = _feed(ANSWER, force=True)
    joined = "\n".join(lines)
    assert "· 행사명: 2027 신입생 오리엔테이션" in lines
    assert "· 날짜: 2027-02-25" in lines and "· 장소: 대학본부 국제관" in lines
    assert "· 프로그램: 개회" in lines and "· 담당: 학장" in lines
    assert "· 예산 항목: 다과" in lines and "· 비목: 회의비" in lines
    # 원문·코드값·근거는 보이지 않는다
    for bad in ('"value"', "{", "s1", "high", "confidence", "evidence", "행사명: 2027 신입생 오리엔테이션\""):
        assert bad not in joined
    assert lines[-1].startswith("정리를 마쳤습니다")


def test_plain_text_answer_passes_through():
    lines = _feed("1. 목적\n  - 신입생 적응을 돕는다.\n", force=False)
    assert lines[:2] == ["1. 목적", "  - 신입생 적응을 돕는다."]


def test_unforced_json_looking_text_is_summarized():
    lines = _feed('```json\n{"summary": "고칠 곳 두 군데", "approved": false}\n```', force=False)
    assert "· 요약: 고칠 곳 두 군데" in lines and "· 통과: 아니오" in lines
