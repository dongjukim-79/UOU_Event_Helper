"""5단계 참석자가 여는 페이지 — 모집(recruit_page)·전자서명부(esign)·만족도조사(survey)(docs/stage5-design.md).

세 페이지 모두 사용자 구글 계정에 한 번 배포한 Apps Script 웹 앱(결정 33)이 참석자 화면을 내고, 로컬 앱은
관리 열쇠(OS 보안 저장소 'webapp:default')로 응답을 가져온다(결정 34). 계약은 app/contracts.py '5단계 계약'.

이 패키지에 들어올 것(설계 7장·11-4):
- gas/        Code.gs·Page.html·appsscript.json 원본(비밀값 없음, [스크립트 복사]로 내줌)
- webapp.py   웹 앱 클라이언트(리디렉션 직접 처리, 관리 열쇠는 POST 본문에만)
- tokens.py   공개 토큰·페이지 id·관리 열쇠 만들기, 개인 링크 서명 유도(2-3)
- config.py   페이지 설정 짓기(build_page_config — 명단을 읽지 않는다, 2-11)·속성 바이트 사전 검사·올리기 관문
- validate.py 가져온 웹 앱 응답 다시 검증(6-5·R19, 서명 PNG 다시 쓰기, 열 스키마 표)
- rows.py     웹 앱 응답 → 명단 가져오기 격자(webapp_to_import → contracts.WebappImportFile)
- esign.py    전자서명 대조·기록·산출물 메타(artifact_summary)
- survey.py   만족도 집계
- api.py      /api/attendee-pages/*·/api/events/{id}/pages/{module}/*
"""
