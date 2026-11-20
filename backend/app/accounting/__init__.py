"""6단계 회계 — 영수증 인식(receipts)(docs/stage6-design.md).

- paths.py         행사 폴더 안 회계 파일 위치(한 곳에서만 정한다)
- meta.py          산출물 메타 요약 읽개(서명부·영수증). 다른 모듈이 reads_artifacts로 읽을 때 받는 유일한 값(2-6).
                   상호·카드 끝자리·이름·서명은 담지 않는다.
- receipts.py      영수증 올리기·인식(모든 공급자, 이미지 입력)·검사·사람 확인·원본 지우기
- receipts_api.py  영수증 행사 경로 라우터
- api.py           회계 공통 입력 경로(…/accounting/{module}/inputs)

2026-11-20 대표 지시로 외부 회계 시스템 연동 기능(초안 저장·지출 서류 준비·엔진 연동)은 앱에서 뺐다(docs/decisions.md).
회계 시스템 입력·결재는 사람이 학교 시스템에서 직접 한다.
"""
