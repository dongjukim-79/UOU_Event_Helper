"""7단계 회고 기록 — `retro`(docs/stage7-design.md 3-2, 질문 23-1 (a)·24~32).

회고는 2단계 글 문서 기계(AI 통째 생성)를 쓰지 않는다(질문 26). 코드가 모은 **사실 카드** + 사람이 쓴 **항목** +
AI가 그 둘에서 뽑은 **제안함**(근거 id 필수, 사람이 [넣기]를 누른 것만 항목이 됨)으로 만든다.

    <행사 폴더>/
      outputs/retro/retro.json      RetroRecord — 항목·장소/업체 메모·제안함·사실 카드 스냅샷(private/ 밖, 삭제 대상 아님)
      outputs/retro/document.md     코드가 그린 보기·내보내기용 Markdown(사실 카드 + 항목 + 메모)
      outputs/retro/carry.json      CarryFile — 이 행사가 이어받은 지난 회고(출처 id·항목 id·상태만, 글 복사 없음)
      outputs/retro/suggest.json    마지막 AI 제안 결과(버린 수·문구 — 값 없음)
      private/retro/pasted.json     붙여 넣은 의견 원문 list[str] — AI로 보내지 않음, 결정 37 삭제 흐름(private/other)
    <설정 폴더>/retro_library/      다른 PC에서 가져온 확정 회고(.uouretro.json)

| 파일 | 하는 일 |
|---|---|
| checks.py | 저장 검사 S6·S7(이름 사전·연락처 형태 오류, 경칭 꼴 주의) |
| store.py | 읽기·쓰기·CAS 저장·확정·붙여 넣은 의견·Markdown |
| facts.py | 사실 카드(일정 지연·일찍 끝냄·출석·만족도·비용·홍보물·이어받기) — 코드, AI 없음 |
| suggest.py | AI 제안(엄격 JSON) 준비·실행·근거 검사(5-2) |
| carry.py | 지난 회고 후보·이어받기 체크리스트·일정 업무 만들기·오프셋 조정 제안(3-2-6·3-2-7) |
| transfer.py | .uouretro.json 내보내기·가져오기(설정 폴더 retro_library/ + 공유 폴더) |
| meta.py | 결과보고가 읽는 RetroArtifactSummary(확정본만, 이름 없음 — 3-2-8) |
| progress.py | 일정 화면 완료 후보(retro_finalize) |
| api.py | HTTP 경로(6-2). main.py 등록은 통합 갈래가 한다 |
"""
MODULE = "retro"
