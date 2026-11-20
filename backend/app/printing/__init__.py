"""3단계 인쇄 산출물(docs/stage3-design.md 3-1·3-2·3-3·5장) — 명패·종이 서명부·자리배치도.

AI를 쓰지 않는다. 명단(private/roster/roster.json)을 한 번 읽어 그 사본으로 HTML을 만들고,
`html_to_pdf`(헤드리스 Chromium, 임시 파일 goto + @font-face 로드 확인 + fonts.ready 뒤 글자 맞춤)로 PDF를 낸다.
서명부는 kordoc으로 HWPX도 낸다(행 높이·열 너비 후처리).

    fonts.py      인쇄 글꼴 고르기(학교 서체 → Pretendard → 맑은 고딕, 파일 해시)
    html_pdf.py   html_to_pdf·render_many → PrintResult
    fit.py        글자 맞춤 스크립트(window.__fit)
    rosterdata.py 명단 읽기, 명단 HMAC(사람별 출력 기록·바뀜 판정은 app.changes)
    store.py      인쇄 입력(outputs/<모듈>/inputs.json)·meta(PrintMeta)·출력 파일 목록
    nameplate.py  명패 대상·문안·판형·대조표
    signin.py     서명부 행·HTML·머리 Markdown·HWPX(후처리)
    checks.py     6-2·6-3 검사
    service.py    출력 작업 한 건(동기, 작업 관리자가 to_thread로 부른다)
    api.py        HTTP 라우터(/api/events/{id}/print/...)

이름이 든 파일은 private/outputs/<모듈>/ 에만 쓴다. outputs/<모듈>/meta.json에는 이름이 없다.
"""
