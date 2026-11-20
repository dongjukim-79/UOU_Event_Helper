<!--
행사도우미 지침 파일(결과보고 상세 골격). 사용자는 이 파일을 고치지 않는다(결정 19). 절 제목·순서는 양식 묶음 skeleton/report.md로 바꾼다.
출처 표기: ReportAI(https://github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab, MIT License)의 기법
(역할·단계별 지침 파일 분리, 자리표시자 치환, 출력 골격 강제, 검토 결과를 JSON 한 줄로 받기, 단계별 온도 차등)을 참고했다.
문장은 옮기지 않고 새로 썼다. 이 머리 주석은 AI에게 보내지 않는다(app/prompting/template.py가 벗긴다).
-->
# {{title}} 결과보고

<전문 1~2문장, 행사명과 목적을 담아 "~보고하고자 함"으로 끝냄>

## 1. 행사 개요
〔표:개요〕

## 2. 추진 내용
〔표:진행〕

□ 주요 내용
<ㅇ 진행 순서별로 한 일 3~5줄, 과거형 명사형>
<!-- section: changes -->

□ 변경사항
〔표:변경〕
<!-- section: qna -->

## 질의응답 주요내용
〔질의응답〕
<!-- /section -->

## 3. 참석 현황
〔표:참석〕

## 4. {{results_heading}}
<!-- section: targets -->

□ 정량 성과
〔표:성과〕
<!-- section: survey -->

□ 만족도
〔표:만족도〕
〔주관식요약〕
<ㅇ 만족도 해석 1~2줄, 문항 사이 상대 비교만>
<!-- section: retro -->

□ 정성 성과
<ㅇ 회고 '잘된 점'·결과물 가운데 성과 성격인 것 1~3줄>
<!-- section: no_retro -->

□ 정성 성과
ㅇ [확인 필요: 회고 없음 — 직접 쓰세요]
<!-- /section -->

## 5. {{spend_heading}}
〔표:집행〕

## 6. {{eval_heading}}
<!-- section: retro -->

□ {{good_label}}
<ㅇ 회고 '잘된 점' 1~3줄>

□ {{bad_label}}
<ㅇ 회고 '아쉬운 점' 1~3줄>

□ {{next_label}}
<ㅇ 회고 '다음에 바꿀 점'·주관식 요약의 요청 1~3줄, "~할 계획임" 또는 "~ 검토 예정">
<!-- section: no_retro -->

□ {{good_label}}
ㅇ [확인 필요: 회고 없음 — 직접 쓰세요]

□ {{bad_label}}
ㅇ [확인 필요: 회고 없음 — 직접 쓰세요]

□ {{next_label}}
ㅇ [확인 필요: 회고 없음 — 직접 쓰세요]
<!-- section: photos -->

## 현장 사진
〔사진〕
<!-- /section -->

## 붙임
〔붙임〕
