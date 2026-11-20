<!--
행사도우미 지침 파일. 사용자는 이 파일을 고치지 않는다(결정 19). 덧붙일 지침은 양식 묶음 guide/<모듈>.md와 요청별 추가 지침으로 넣는다.
출처 표기: ReportAI(https://github.com/DaeUng79/ReportAI, Copyright (c) 2026 DAX Lab, MIT License)의 기법
(역할·단계별 지침 파일 분리, 자리표시자 치환, 출력 골격 강제, 검토 결과를 JSON 한 줄로 받기, 단계별 온도 차등)을 참고했다.
문장은 옮기지 않고 새로 썼다. 이 머리 주석은 AI에게 보내지 않는다(app/prompting/template.py가 벗긴다).
-->
# {{title}} 계획(안)

<전문 1~2문장, "~하고자 함"으로 끝냄>

## 1. 행사 개요
〔표:개요〕

## 2. 세부 진행
〔표:진행〕
<!-- section: kind:세미나 | kind:공유회 | kind:워크숍 -->

□ 발표 세션
〔표:발표〕
<!-- section: kind:경진대회 -->

가. 참가 대상·신청 방법
<개조식 2~4줄>

나. 심사 기준·절차
<개조식 2~4줄>

다. 시상 내역
{{awards_lines}}
<!-- /section -->

## 3. 소요 예산
〔표:예산〕

## 4. 행정사항(추진 일정)
{{schedule_lines}}
<!-- section: extra:배경·목적 -->

## 추진 배경 및 목적
<배경 1~2줄과 목적 1~2줄, 개조식>
<!-- section: extra:고려사항 -->

## 추진 시 고려사항
<'ㅇ 예상 문제 → 대응' 쌍 2~4개>
<!-- section: extra:기대효과 -->

## 기대 효과
<개조식 2~3줄>
<!-- section: attachments -->

{{attachment_lines}}
<!-- /section -->
