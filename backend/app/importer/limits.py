"""가져오기 한도(docs/event-import-design.md 2-5). 바꾸면 화면 안내(frontend importLogic)도 같이 본다."""
from __future__ import annotations

MB = 1024 * 1024

MAX_FILES = 200                 # 한 번에 올리는 파일 수(브라우저가 거른 뒤). 넘으면 413
REQUEST_LIMIT = 100 * MB        # 요청 전체. 넘으면 413
MULTIPART_OVERHEAD = 256 * 1024
FILE_LIMIT = 30 * MB            # 파일 하나(zip 안 파일도). 넘으면 그 파일만 건너뜀
ZIP_LIMIT = 50 * MB             # zip 하나
ZIP_ENTRIES = 500               # zip 안 항목 수
ZIP_TOTAL = 150 * MB            # zip을 푼 합계
PDF_PAGES_TEXT = 30             # 텍스트 PDF에서 읽는 쪽 수
SCAN_PAGES_PER_PDF = 4          # 스캔 PDF에서 그림으로 바꿔 AI에 보내는 앞 쪽 수
SCAN_MIN_CHARS_PER_PAGE = 20    # 공백을 뺀 글자가 쪽당 평균 이보다 적으면 스캔으로 본다
MAX_IMAGES = 8                  # AI에 보내는 그림 합계(그림 + 스캔 쪽)
IMAGE_LIMIT = 8 * MB            # 그림 한 장
IMAGE_LONG_SIDE = 2048          # 받는 그림 긴 변 상한(브라우저 파생본은 1,600)
SCAN_LONG_SIDE = 1600           # 스캔 쪽 그림 긴 변
FILE_CHARS = 20_000             # 파일 하나 읽은 글(앞에서부터)
AI_CHARS = 60_000               # AI에 보내는 글 합계
REF_KEEP_CHARS = 50_000         # 참고 자료 한 건 저장
KORDOC_TIMEOUT_S = 60.0         # kordoc 파일 하나 제한 시간

TMP_TTL_S = 24 * 3600           # 임시 폴더 수명
TMP_KEEP = 5                    # 동시에 남기는 가져오기 수

AI_MAX_TOKENS = 4000
EVIDENCE_CHARS = 160            # ImportValue.evidence 상한(AI 지침은 120자)
MAX_CONFLICTS = 8               # AI needs_decision 받는 수
