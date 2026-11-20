"""개발 도구: `python -m app.attendee.gas --stamp` — Code.gs의 CODE_SHA 줄을 지금 원문 해시로 다시 박는다."""
from __future__ import annotations

import sys

from app.attendee.gas import stamp_code_sha

if sys.argv[1:] == ["--stamp"]:
    print(stamp_code_sha())
else:
    print("사용법: python -m app.attendee.gas --stamp")
