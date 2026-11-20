"""3단계 자리배치(docs/stage3-design.md 3-3, 6-4).

    layouts.py  배치 틀(단상 1~2줄·회의 원형/장방형/U자·원탁 연회)과 테이블별 좌석 위치·우선 순위
    suggest.py  자동 배치 제안(의전 순서 → 중앙 1번, 단상 기준 우·좌 교차), 고정 좌석(pinned)·모드 3종
    checks.py   6-4 검사(좌석 미배정·중복·단상 인원·서열 배치·좌석 부족)
    svg.py      배치도 SVG(객석에서 무대를 본 그림, 맨 위 '무 대') — 화면과 인쇄가 같은 SVG
    store.py    private/seating.json(revision CAS)과 [좌석 확정] → 명단 seat
    api.py      HTTP 라우터(/api/events/{id}/seating...)

객석 지정석(격자·좌석 카드, kind 'theater')은 질문 19 (a)대로 넣지 않았다 — 만들려 하면 거부한다.
그림 좌표는 A3 가로(420×297mm) 기준 viewBox 단위다. A4로 찍으면 비율대로 줄어든다.
"""
