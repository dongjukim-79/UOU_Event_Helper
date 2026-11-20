<!--
행사도우미 지침 파일. 사용자는 이 파일을 고치지 않는다(결정 19). 덧붙일 지침은 양식 묶음 guide/<모듈>.md와 요청별 추가 지침으로 넣는다.
출처 표기: ReportAI(https://github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab, MIT License)의 기법
(역할·단계별 지침 파일 분리, 자리표시자 치환, 출력 골격 강제, 검토 결과를 JSON 한 줄로 받기, 단계별 온도 차등)을 참고했다.
문장은 옮기지 않고 새로 썼다. 이 머리 주석은 AI에게 보내지 않는다(app/prompting/template.py가 벗긴다).
-->
# {{venue_name}} 사용 신청 내용

□ 사용 목적: <'행사명 개최' 꼴로 짧게 쓴 사용 목적>
□ 사용 내용: <이 장소에서 무엇을 하는지 1문장>

〔표:장소〕

## 협조 공문 초안

수신  {{venue_recipient}}
제목  {{title}} 개최에 따른 {{venue_name}} 사용 협조 요청

1. <도입 1문장: 행사를 아래와 같이 개최하고자 하니 장소 사용에 협조해 달라는 문장>
  가. 행사명: {{title}}
  나. 사용 일시: {{use_datetime_text}}
  다. 사용 장소: {{venue_name}}
  라. 참석 대상·인원: {{audience_text}}
<!-- section: equipment -->
  마. 지원 요청: 붙임 장비·집기 요청 내용 참고

붙임  장비·집기 요청 내용 1부.  끝.

# 붙임 장비·집기 요청 내용
〔표:협조〕
<!-- section: no_equipment -->
  마. 사용 목적: <'행사명 개최' 꼴로 짧게 쓴 사용 목적>  끝.
<!-- /section -->
