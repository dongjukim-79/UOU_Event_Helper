"""개인정보 형태 정규식 — 명단 정규화·검사·기능 요청 보내기 전 검사·커밋 전 훅이 함께 쓴다.
(AI 요청 가림 llm/masking.py는 2026-11-20 D4로 없앴다.)

같은 값을 한쪽은 막고 다른 쪽은 놓치는 일이 없게 정규식을 한 곳에 둔다
(docs/stage3-design.md 2-4·2-5). 숫자 앞뒤에 숫자가 붙어 있으면 더 긴 번호의 일부이므로 걸지 않는다.
"""
from __future__ import annotations

import re
import unicodedata

# 종류 이름(옛 가림 기호 접두어와 같다 — 이슈 게이트가 그 꼴을 막는다).
NAME, PHONE, EMAIL, CAR, RRN = "이름", "전화", "메일", "차량", "주민번호"
CARD = "카드"   # 6단계(docs/stage6-design.md 2-7): 카드번호 형태 — 주민번호처럼 한 기호로 바꾸고 복원하지 않는다

# 주민등록번호·외국인등록번호: 뒷자리 첫 숫자 1~8(5~8은 외국인), 구분자는 하이픈 또는 공백 한 칸
RRN_RE = re.compile(r"(?<!\d)\d{6}[- ][1-8]\d{6}(?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# 국제 표기: +82-52-259-0000, +82 10 0000 0000, +82(0)52-259-0000
PHONE_INTL_RE = re.compile(r"\+82[-. ]?(?:\(0\))?0?\d{1,2}[-. )]?\d{3,4}[-. ]?\d{4}(?!\d)")
# 휴대전화: 010-0000-0000, 01000000000, 010.0000.0000, 010 0000 0000
PHONE_MOBILE_RE = re.compile(r"(?<!\d)01[016789][-. ]?\d{3,4}[-. ]?\d{4}(?!\d)")
# 지역번호: 052-000-0000, 052)000-0000, (052) 000-0000, 052.000.0000, 052 000 0000
PHONE_AREA_RE = re.compile(r"(?<![\d+])(?:\(0\d{1,2}\)[ ]?|0\d{1,2}(?:\)[ ]?|[-. ]))\d{3,4}[-. ]\d{4}(?!\d)")
# 구분자 없는 지역번호: 0520000000·0700000000(10~11자리), 02로 시작하는 9~10자리
PHONE_BARE_RE = re.compile(r"(?<![\d+])0(?:2\d{7,8}|[3-7]\d{8,9})(?!\d)")
# 내선번호: 내선 0000, 내선번호: 000, 내선)0000
PHONE_EXT_RE = re.compile(r"내선[ ]?(?:번호)?[ ]?[:：)]?[ ]?\d{3,4}(?!\d)")
# 카드번호(6단계, 2-7·S10): 숫자 16자리, 네 자리 묶음 사이 구분자(하이픈·공백 한 칸)는 같은 것으로 통일해야 한다.
# 가운데 8자리는 '*' 가림 표기('1234-56**-****-7890')도 받는다. 앞뒤에 숫자·'*'가 붙으면 더 긴 번호의 일부라 걸지 않는다.
# 16자리 금액·일련번호도 걸리는 과잉 가림은 실측으로 알고 받아들인다(안전한 쪽, receipt-probe 5장) — 금액은 숫자 칸으로 따로 받는다
CARD_RE = re.compile(r"(?<![\d*])\d{4}([- ]?)[\d*]{4}\1[\d*]{4}\1\d{4}(?![\d*])")
# 느슨한 카드번호(6단계 영수증 기록 검사 전용, S10): 네 자리로 시작해 구분자(하이픈·점·공백, 섞여도 됨)로 나뉜 13~19자리
# (AMEX 15자리 4-6-5, 묶음 크기가 다른 꼴, 가운데 '*' 가림 포함). 자릿수는 card_like_spans가 센다 — PATTERNS에는 넣지 않는다
CARD_LOOSE_RE = re.compile(r"(?<![\d*])\d{4}(?:[-. ]?[\d*]{2,6}){2,4}(?![\d*])")
# 구분자 없는 주민등록번호 꼴(13자리: 생년월일 6 + 성별 1~8 + 6). 13자리 일련번호와 겹칠 수 있어 가림에는 쓰지 않고
# 영수증 기록 검사·지급용 영수증 판정(S11)에만 쓴다
RRN_BARE_RE = re.compile(r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[1-8]\d{6}(?!\d)")


def card_like_spans(text: str) -> list[tuple[int, int]]:
    """느슨한 카드번호 꼴(13~19자리)의 위치. 영수증 기록에 넣기 전 검사(S10)가 쓴다."""
    out = []
    for m in CARD_LOOSE_RE.finditer(text or ""):
        g = m.group(0)
        n = sum(1 for ch in g if ch.isdigit() or ch == "*")
        sep = any(ch in "-. " for ch in g)
        if 13 <= n <= 19 and (sep or n >= 14):    # 붙여 쓴 13자리는 상품 바코드(EAN-13)와 겹쳐 뺀다
            out.append(m.span())
    return out


# 차량번호: 앞 숫자는 주차 엔진·런처와 같은 1~3자리(nicepark.js handleMultiSelect·getVisiblePlates,
# launcher server.js extractPlate가 모두 \d{1,3}). 옛 지역 번호판 '서울12가3456'도 건다.
# 명단 정규화(extract_plate)는 공백·하이픈을 지운 뒤 찾으므로, 가림도 '12가 3456'·'12 가 3456'·'12가-3456'처럼
# 숫자·한글 사이 공백·하이픈 한 칸을 받는다(같은 값을 한쪽은 번호판, 다른 쪽은 평문으로 보지 않게).
# 번호판 가운데 글자(자가용·영업용·렌터카·택배·군용) — 띄어 쓴 꼴은 이 글자일 때만 건다('40명 5000원'을 가리지 않게)
PLATE_HANGUL = "가나다라마거너더러머버서어저고노도로모보소오조구누두루무부수우주아바사자배하허호육해공국합"
CAR_RE = re.compile(r"(?<![0-9])(?:(?:[0-9]{1,3}|[가-힣]{2}[0-9]{2})[가-힣][0-9]{4}"
                    r"|[0-9]{1,3}[ \-]?[" + PLATE_HANGUL + r"][ \-]?[0-9]{4})(?![0-9])")
# 명단 정규화용: 지역명을 뺀 번호판 본체(앞 숫자 1~3자리 + 한글 1자 + 숫자 4자리).
# 숫자는 ASCII만 — 파이썬 \d는 전각 숫자도 받아 래퍼(JS \d, ASCII)와 판정이 갈린다. 전각은 NFKC로 먼저 바꾼다.
PLATE_CORE_RE = re.compile(r"(?<![0-9])([0-9]{1,3})([가-힣])([0-9]{4})(?![0-9])")

# 명단 민감 열의 값 형태(2-4). 가림 대상은 아니고 '버림'·검사(6-1)·커밋 전 훅이 쓴다.
# 계좌: 숫자·하이픈만으로 되고 숫자가 10~14자리 (추정 규칙 — 11-1). 숫자 개수는 looks_like_account가 센다
ACCOUNT_RE = re.compile(r"^\d[\d-]*\d$")
# 학번: 숫자만 8~10자리(한 열 값의 절반 이상이 이 꼴이면 학번 열로 본다 — 판정은 명단 쪽)
STUDENT_ID_RE = re.compile(r"^\d{8,10}$")

# 형태 검사가 찾는 순서·종류(feedback.textcheck). 이름은 사전 정규식이 따로 붙는다.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (RRN, RRN_RE),
    (CARD, CARD_RE),
    (EMAIL, EMAIL_RE),
    (PHONE, PHONE_INTL_RE),
    (PHONE, PHONE_MOBILE_RE),
    (PHONE, PHONE_AREA_RE),
    (PHONE, PHONE_BARE_RE),
    (PHONE, PHONE_EXT_RE),
    (CAR, CAR_RE),
]


def card_last4(value: str | None) -> str | None:
    """카드번호 형태(또는 아무 숫자 글)에서 끝 4자리만(S10 — 앞자리·가운데는 버린다). 숫자가 4자리 미만이면 None."""
    digits = "".join(ch for ch in unicodedata.normalize("NFKC", value or "") if "0" <= ch <= "9")
    return digits[-4:] if len(digits) >= 4 else None


def has_card_number(text: str) -> bool:
    return bool(CARD_RE.search(text or ""))


def plate_ok(plate: str) -> bool:
    """정규화된 번호판 본체('NN가NNNN', 앞 숫자 1~3자리)인가. 명단 검사와 주차 대상이 같이 쓴다."""
    return bool(PLATE_CORE_RE.fullmatch(plate or ""))


def extract_plate(text: str) -> str:
    """값에서 번호판 본체를 뽑아 'NN가NNNN' 꼴로 돌려준다. 없으면 빈 문자열.

    공백·하이픈을 지운 뒤 찾으므로 '12 가 3456'·'서울 12가-3456'도 '12가3456'이 된다.
    '없음'·'차 없어요' 같은 값은 빈 문자열이다.
    """
    if not text:
        return ""
    compact = re.sub(r"[\s\-]", "", unicodedata.normalize("NFKC", text))
    m = PLATE_CORE_RE.search(compact)
    return "".join(m.groups()) if m else ""


def looks_like_account(value: str) -> bool:
    v = (value or "").strip()
    return bool(ACCOUNT_RE.match(v)) and 10 <= sum(c.isdigit() for c in v) <= 14


def looks_like_student_id(value: str) -> bool:
    return bool(STUDENT_ID_RE.match((value or "").strip()))


def looks_like_rrn(value: str) -> bool:
    return bool(RRN_RE.search(value or ""))
