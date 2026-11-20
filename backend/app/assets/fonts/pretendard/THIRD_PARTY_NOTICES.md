# 제3자 고지 — Pretendard

이 폴더의 글꼴 파일은 행사도우미가 만든 것이 아니다. 저작권은 원저작자에게 있다.

- 이름: Pretendard 1.3.9
- 출처: https://github.com/orioncactus/pretendard (공식 릴리스 `v1.3.9`의 `Pretendard-1.3.9.zip`)
- 저작권: Copyright (c) 2021, Kil Hyung-jin, with Reserved Font Name Pretendard.
- 라이선스: SIL Open Font License 1.1 — 전문은 같은 폴더의 `LICENSE`(릴리스 zip의 `LICENSE.txt` 원본 그대로)

## 넣은 파일(원본 그대로 — 고치거나 서브셋하지 않았다)

| 파일 | 릴리스 zip 안 위치 | 굵기 | SHA-256 |
|---|---|---|---|
| `Pretendard-Regular.ttf` | `public/static/alternative/Pretendard-Regular.ttf` | 400 | `6d0af5258997aec7354a6e340fc2325ba321c410ca48b3af858c8c3d6e92a324` |
| `Pretendard-SemiBold.ttf` | `public/static/alternative/Pretendard-SemiBold.ttf` | 600 | `5e1c548732af70873103066c16e1369b9a8a871f0b38c321a1d5bc73e43cea2d` |
| `Pretendard-Bold.ttf` | `public/static/alternative/Pretendard-Bold.ttf` | 700 | `c16b88c670d23e83fa1170c954cbc4822d3b8dad3c3cde15d798a94b43d97985` |
| `LICENSE` | `LICENSE.txt` | — | `b04538c9abec39a3db75108cf0af0fd9c77032fe8aa2cf38345b4d250e98e38e` |

릴리스 zip의 SHA-256: `04be351a74d6bf7d60c480a3087e51d185485d35a52023142af1df19eb8c428a` (2026-11-17 받음).

## 쓰임

- 학교 서체(윤고딕) 파일이 없는 PC에서 인쇄물(3단계 명패·서명부·자리배치도)과 홍보물(4단계)을 그리는 대체 글꼴.
  설정 `promo.vendor_font = "pretendard"`이면 앱 밖으로 나가는 파일에도 쓴다(`backend/app/printing/fonts.py`).
- TTF를 쓰는 까닭: Chrome PDF에 CID TrueType으로 들어간다(2026-11-17 실측, `pdffonts`). OTF는 Type 3로 들어갔다.
- 앱이 내보내는 묶음 zip(편집 원본·발표 보기·지시서 붙임)에 이 글꼴을 담을 때는 OFL 2항에 따라 `fonts/LICENSE`를
  함께 넣는다. 글꼴 파일만 따로 팔지 않는다(OFL 1항).
