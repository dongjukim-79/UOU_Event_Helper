"""3단계 주차등록(docs/stage3-design.md 3-4, 4장, 6-5).

- `parking-run.mjs`  Node 래퍼. 엔진(<engine_dir>/automation/nicepark.js)을 동적 import해 감싸 부른다.
                     엔진 코드는 이 저장소에 넣지 않고 고치지 않는다(결정 28·30).
- `engine`           엔진·node 찾기, 래퍼 환경변수, 세션 폴더, 점검(GET /api/parking/check)
- `records`          행사별 기록(private/parking/), 저널 맞추기, 대상 고르기·검사
- `lock`             PC 전역 잠금(409 parking_busy)
- `runner`           작업 본문(실행·세션 만들기)과 취소·앱 종료 처리, 수명주기 훅
- `api`              APIRouter(main.py 등록은 통합 갈래)
"""
