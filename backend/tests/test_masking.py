"""가림·복원 시험. 값은 모두 지어낸 것이다."""
import pytest

from app.llm.masking import Masker, MaskLeak


def test_phone_forms_and_same_value_same_symbol():
    m = Masker()
    out = m.mask("연락처 010-0000-0000, 다시 01000000000, 사무실 052-000-0000")
    assert out == "연락처 [전화1], 다시 [전화1], 사무실 [전화2]"
    assert m.counts == {"전화": 3}
    assert m.unmask(out) == "연락처 010-0000-0000, 다시 010-0000-0000, 사무실 052-000-0000"


def test_email_car_rrn():
    m = Masker()
    text = "메일 test.user@example.ac.kr 차량 12가3456 / 서울12가3456 / 123나4567 주민 900101-1234567"
    out = m.mask(text)
    assert "test.user@example.ac.kr" not in out
    assert out == "메일 [메일1] 차량 [차량1] / [차량2] / [차량3] 주민 [주민번호]"
    back = m.unmask(out)
    assert "test.user@example.ac.kr" in back and "서울12가3456" in back
    assert "[주민번호]" in back            # 주민번호는 복원하지 않는다
    assert m.counts["주민번호"] == 1


def test_digits_inside_longer_number_untouched():
    m = Masker()
    assert m.mask("계좌 1234010000000009876") == "계좌 1234010000000009876"


def test_names_longest_first_and_min_length():
    m = Masker(["홍길", "홍길동", "김", " "])
    out = m.mask("홍길동과 홍길, 김 선생")
    assert out == "[이름1]과 [이름2], 김 선생"
    assert m.unmask(out) == "홍길동과 홍길, 김 선생"


def test_existing_token_in_source_is_not_confused():
    m = Masker(["홍길동"])
    texts = ["예시 표기 [이름1] 는 그대로", "홍길동 참석"]
    m.reserve(texts)
    a, b = m.mask(texts[0]), m.mask(texts[1])
    assert a == "예시 표기 [이름1] 는 그대로"
    assert b == "[이름2] 참석"
    # 응답에 원문의 [이름1] 이 그대로 와도 이름으로 바꾸지 않는다.
    assert m.unmask("[이름1] / [이름2]") == "[이름1] / 홍길동"


def test_existing_token_reserved_within_single_text():
    m = Masker(["홍길동"])
    out = m.mask("[이름1] 그리고 홍길동")
    assert out == "[이름1] 그리고 [이름2]"


def test_name_equal_to_token_word_does_not_break_tokens():
    m = Masker(["전화"])
    out = m.mask("전화 010-0000-0000")
    assert out == "[이름1] [전화1]"
    m.assert_clean(out)


def test_unknown_symbol_left_as_is():
    m = Masker(["홍길동"])
    m.mask("홍길동")
    assert m.unmask("[이름7] 과 [이름1]") == "[이름7] 과 홍길동"


def test_assert_clean_detects_leftovers():
    m = Masker(["홍길동"])
    m.mask("홍길동 010-0000-0000")
    with pytest.raises(MaskLeak):
        m.assert_clean("[이름1] 그리고 홍길동")
    with pytest.raises(MaskLeak) as ei:
        m.assert_clean("새 번호 010-1111-2222")
    assert "010-1111-2222" not in str(ei.value)      # 오류 메시지에 값을 넣지 않는다
    m.assert_clean("[이름1] [전화1]")


def test_phone_variants_masked_and_clean():
    # 괄호 지역번호, 구분자 없는 지역번호, +82 국제 표기, 내선번호, 점·공백 구분(값은 지어낸 것)
    variants = ["052)000-1111", "(052) 000-1112", "0520001113", "+82-52-000-1114", "+82 10-0000-1115",
                "내선 1116", "내선번호: 117", "052.000.1118", "052 000 1119", "02-000-1120", "0200001121",
                "07000001122"]
    m = Masker()
    out = m.mask(" / ".join(variants))
    assert m.counts == {"전화": len(variants)}
    for v in variants:
        assert v not in out
    m.assert_clean(out)
    with pytest.raises(MaskLeak):
        Masker().assert_clean("문의 052)000-1111")


def test_phone_patterns_leave_dates_and_amounts():
    m = Masker()
    text = "2026-12-04 14:00~16:30, 2026. 12. 4.(금), 40명 5000원 300000원, 가상팀-101(2026. 11. 2.), (010-0000-0000)"
    assert m.mask(text) == ("2026-12-04 14:00~16:30, 2026. 12. 4.(금), 40명 5000원 300000원, "
                            "가상팀-101(2026. 11. 2.), ([전화1])")
