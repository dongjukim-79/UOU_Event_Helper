<!--
행사도우미 지침 파일(결과보고 1장 요약 골격). 사용자는 이 파일을 고치지 않는다(결정 19). 절 제목·순서는 양식 묶음 skeleton/report_summary.md로 바꾼다.
출처 표기: ReportAI(https://github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab, MIT License)의 기법
(역할·단계별 지침 파일 분리, 자리표시자 치환, 출력 골격 강제, 검토 결과를 JSON 한 줄로 받기, 단계별 온도 차등)을 참고했다.
문장은 옮기지 않고 새로 썼다. 이 머리 주석은 AI에게 보내지 않는다(app/prompting/template.py가 벗긴다).
-->
# {{title}} 결과보고(요약)

〔표:개요요약〕
<!-- section: no_cover -->

## 1. 추진 내용
<ㅇ 진행 순서에서 한 일 2~3줄, 과거형 명사형>

## 2. 주요 성과
〔표:성과요약〕
<ㅇ 결과물·회고 '잘된 점' 가운데 성과 성격인 것 1~2줄>

## 3. {{eval_heading}}
<!-- section: plain_retro -->

□ {{good_label}}
<ㅇ 회고 '잘된 점' 1~2줄>

□ {{bad_label}}
<ㅇ 회고 '아쉬운 점' 1~2줄>

□ {{next_label}}
<ㅇ 회고 '다음에 바꿀 점'·주관식 요약의 요청 1~2줄, "~할 계획임" 또는 "~ 검토 예정">
<!-- section: plain_no_retro -->

□ {{good_label}}
ㅇ [확인 필요: 회고 없음 — 직접 쓰세요]

□ {{bad_label}}
ㅇ [확인 필요: 회고 없음 — 직접 쓰세요]

□ {{next_label}}
ㅇ [확인 필요: 회고 없음 — 직접 쓰세요]
<!-- section: cover -->

## 운영성과 요약
〔표:성과요약〕
<◎ 진행 순서·결과물·회고 '잘된 점'에서 운영성과 3~4줄, 과거형 명사형>

## 예산 집행(계획 대비 실제)
〔표:예산대비〕

〔표지서명〕
<!-- /section -->
