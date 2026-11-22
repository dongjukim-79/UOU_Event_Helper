"""새 행사 '가져오기'(docs/event-import-design.md) — 올린 파일·폴더·zip을 읽어 새 행사 폼 값을 미리 채운다.

순서: intake(받기·경로·이전 행사 폴더 알아보기) → ziputil(zip 풀기) → convert(형식별 읽은 글) → budget_rules(예산 표
코드 규칙) → prior(이전 행사 폴더, AI 없음) 또는 extract(AI 1회, 못 읽으면 1번 더) → merge(답 다듬기·정해야 할 것).
references는 행사 폴더 references/에 읽은 글을 남기고 2단계 문서 초안·재작성 요청에 참고 블록으로 넣는다.
"""
