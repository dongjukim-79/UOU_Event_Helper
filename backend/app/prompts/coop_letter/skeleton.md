<!--
행사도우미 지침 파일. 사용자는 이 파일을 고치지 않는다(결정 19). 덧붙일 지침은 양식 묶음 guide/<모듈>.md와 요청별 추가 지침으로 넣는다.
출처 표기: ReportAI(https://github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab, MIT License)의 기법
(역할·단계별 지침 파일 분리, 자리표시자 치환, 출력 골격 강제, 검토 결과를 JSON 한 줄로 받기, 단계별 온도 차등)을 참고했다.
문장은 옮기지 않고 새로 썼다. 이 머리 주석은 AI에게 보내지 않는다(app/prompting/template.py가 벗긴다).
-->
수신  {{recipient}}
제목  {{title}} 개최에 따른 업무 협조 요청

1. 관련: {{approval_line}}
2. <도입 1문장: "위 호와 관련하여"로 시작해 행사를 아래와 같이 개최하고자 하니 업무에 협조해 달라는 문장>
  가. 행사명: {{title}}
  나. 일시: {{datetime_text}}
  다. 장소: {{venue_name}}
  라. 참석 인원: {{capacity_text}}
<!-- section: coop_table -->
  마. 협조 요청 사항: <요청 내용을 묶은 요약 1문장> (붙임 1 참고)
<!-- section: no_coop_table -->
  마. 협조 요청 사항: <요청 내용 요약 1문장>
<!-- /section -->
3. 회신: {{reply_text}} 〔연락처〕

{{attachment_lines}}
<!-- section: coop_table -->

# 붙임 1 부서별 업무 협조 요청 내용
〔표:협조〕
<!-- /section -->
