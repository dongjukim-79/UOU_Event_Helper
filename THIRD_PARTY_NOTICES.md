# 제3자 고지

행사도우미가 참고하거나 함께 설치해 쓰는 외부 저작물이다. 각 저작물의 저작권은 원저작자에게 있다.

## 참고한 기법

### ReportAI
- 출처: https://github.com/DaeUng79/ReportAI
- 저작권: Copyright (c) 2026 DAX Lab
- 라이선스: MIT License
- 쓰임: `backend/app/prompts/`의 지침 파일 구성 기법(역할·단계별 지침 파일 분리, 자리표시자 치환,
  출력 골격 강제, 검토 결과를 JSON 한 줄로 받기, 단계별 온도 차등)을 참고했다. 문장은 옮기지 않고 새로 썼다.
  각 지침 파일 머리 주석에 출처를 적었다.

## 설치해 쓰는 도구

### kordoc
- 출처: https://github.com/chrisryugj/kordoc (npm `kordoc`, 4.24.80 고정 — `backend/app/exporter/node/package.json`)
- 저작권: Copyright (c) 2026 chrisryugj
- 라이선스: MIT License
- 쓰임: Markdown → HWPX 변환, HWPX 검수·쪽 렌더(SVG), .hwp → .hwpx 변환, 양식 역할 표 추출.
  저장소에는 넣지 않고 설치 스크립트(`scripts/install_exporter.*`)가 `npm ci`로 받는다.
  kordoc이 함께 받는 하위 패키지는 각 패키지 폴더(`node_modules/*/LICENSE`)의 라이선스를 따른다.

### Playwright for Python
- 출처: https://github.com/microsoft/playwright-python (PyPI `playwright`, 1.65.2 고정)
- 저작권: Copyright (c) Microsoft Corporation
- 라이선스: Apache License 2.0
- 쓰임: 쪽 SVG를 A4 PDF로 인쇄(헤드리스 Chromium 또는 설치된 Chrome·Edge).
  Chromium 브라우저는 `playwright install chromium`으로 따로 받으며 Chromium 자체의 라이선스를 따른다.

### python-multipart
- 출처: https://github.com/Kludex/python-multipart (PyPI `python-multipart`, 0.0.33 고정)
- 라이선스: Apache License 2.0
- 쓰임: 견본·양식 묶음 zip 업로드 해석.

### pypdfium2
- 출처: https://github.com/pypdfium2-team/pypdfium2 (PyPI `pypdfium2`, 5.8.0 고정)
- 라이선스: Apache License 2.0 또는 BSD 3-Clause (함께 든 PDFium은 BSD 3-Clause 등, 휠 안 라이선스 파일을 따른다)
- 쓰임: '자료에서 가져오기'에서 글자가 없는 스캔 PDF 쪽을 그림으로 바꿔 AI에 보냄.

## 함께 넣은 글꼴

### Pretendard 1.3.9
- 출처: https://github.com/orioncactus/pretendard (공식 릴리스 v1.3.9, `alternative/*.ttf` 400·600·700 원본)
- 저작권: Copyright (c) 2021, Kil Hyung-jin, with Reserved Font Name Pretendard.
- 라이선스: SIL Open Font License 1.1
- 쓰임: 학교 서체(윤고딕)가 없는 PC의 인쇄물·홍보물 대체 글꼴. 파일·라이선스 전문·해시는
  `backend/app/assets/fonts/pretendard/`(`LICENSE`, `THIRD_PARTY_NOTICES.md`)에 있다. 고치거나 서브셋하지 않았다.

그 밖의 파이썬·Node 의존성(FastAPI, Pydantic, React 등)은 각 패키지에 든 라이선스를 따른다.
