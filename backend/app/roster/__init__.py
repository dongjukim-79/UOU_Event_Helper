"""3단계 참석자 명단(docs/stage3-design.md 2장).

| 모듈 | 하는 일 |
|---|---|
| store | roster.json 읽기·쓰기(revision CAS), 행사별 비밀값(salt)·HMAC, 화면 저장(edited·묘비) |
| normalize | 성명·전화·이메일·차량번호·구분·참석 여부·동의 값 정규화(형태 정규식은 app.privacy.patterns) |
| reader | 올린 파일(xlsx·csv·tsv·txt) → 칸 격자. 인코딩 판별, 병합 칸 펼치기 |
| columns | 머리 행 찾기, 열 대응 추정(동의어 규칙), 민감 열 걸러 내기, 대응 기억 |
| importer | 앱 캐시 staging, 행 읽기, 파일 안 중복, 다시 가져오기 병합(4단계 키·edited·묘비) |
| checks | 명단 검사(6-1) |
| hashing | @roster HMAC 바뀜(2-6)과 출력 스냅숏 비교 |
| scenario | 시나리오 내빈 보내기(2-7) |
| api | HTTP 라우터(7-2 명단 부분) |

명단 값은 AI에 보내지 않는다(uses_llm=False). 검사·오류 문구에는 이름·연락처 값을 넣지 않는다.
"""
