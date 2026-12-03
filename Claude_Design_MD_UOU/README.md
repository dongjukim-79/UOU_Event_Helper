# UOU 디자인 문법 (DESIGN-UOU.md)

울산대학교 업무용 화면·문서·홍보물을 같은 모양으로 만들기 위한 디자인 규칙과 학교 로고 모음이에요.
AI(Claude 등)에게 「이 문서대로 만들어」라고 건네거나, 사람이 직접 보고 따라 만들 때 씁니다.

**이 저장소가 정본이에요.** 각 프로젝트의 사본은 여기서 받아 쓰고, 고칠 일이 있으면 이 저장소에서만 고쳐요.

**▶ 미리보기 페이지: https://dongjukim-79.github.io/uou-design-md/**

[![미리보기](assets/preview.png)](https://dongjukim-79.github.io/uou-design-md/)

> 공개 페이지는 윤고딕 대신 Pretendard로 보여요. 실제 업무 문서는 윤고딕을 써요.

## 들어 있는 것

| 위치 | 내용 |
|---|---|
| `DESIGN-UOU.md` | 디자인 규칙 본문(색·글꼴·간격·부품·인쇄 규칙). 앞머리(YAML)에 색·글자 값이 이름표로 들어 있어요 |
| `UOU_CI/svg/` | 학교 로고 SVG 18개(심볼마크·로고마크·로고타입·시그니처, 흰색판 포함) |
| `UOU_CI/svg/applied/` | 부서 시그니처 343개. `index.html`을 열면 부서 이름으로 찾아 내려받을 수 있어요 |
| `UOU_CI/legacy_gif/` | 예전 gif 로고 3개(옛 문서 호환용) |
| `tools/` | 윤고딕을 HTML에 넣는 도구, Markdown을 UOU 모양 HTML로 바꾸는 도구 |
| `UOU_CI_font/` | 윤고딕 글꼴 자리(파일은 없어요 — 아래 참고) |
| `CHANGELOG.md` | 판별로 바뀐 내용 |
| `index.html`, `assets/` | 미리보기 페이지(GitHub Pages)와 README 그림 |

## 울리니 판 (파생판)

정본에서 갈라져 나온 판이에요. 업무용 기본은 이 정본이고, 마스코트가 필요한 자료만 아래 판을 써요.

| 판 | 성격 |
|---|---|
| [uou-design-ulrinee-classic](https://github.com/dongjukim-79/uou-design-ulrinee-classic) | 공식형 — 정본 문법 그대로, 울리니를 보조 캐릭터로 |
| [uou-design-ulrinee-modern](https://github.com/dongjukim-79/uou-design-ulrinee-modern) | 모던형 — 같은 UOU Green, 여백 크고 그림자 없는 화면 + 울리니 |

## 받은 뒤 할 일

1. **윤고딕 글꼴 넣기.** 윤고딕(YDYGO `.ttf` 10개)은 상용 글꼴이라 저장소에 없어요. 학교에서 받은 파일을 `UOU_CI_font/`에 넣어 주세요. 없으면 Pretendard → Noto Sans KR 순으로 대신 보여요.
2. **(필요할 때만) 로고 원본.** 인쇄소에 넘길 AI 원본(`UOU_CI/ai/`)과 전체 시트 SVG(`UOU_CI/svg/sheets/`)는 크기가 커서 저장소에 없어요. 필요하면 관리자에게 따로 받아 같은 자리에 넣어요.

## 로고 사용 조건

- 학교 로고(UI)와 마스코트는 상표권으로 보호되는 학교 공식 자산이에요. **학교 업무용 비상업 도구·문서에만** 써요.
- 다시 그리거나 색을 바꾸거나 늘이지 말고, 파일을 그대로 써요.
- 학교 CIS 매뉴얼(PDF)은 아직 구하지 못했어요. 그래서 문서의 여백·최소 크기는 우리가 정한 기본값이에요.
- 이 저장소는 **공개**예요(2026-12-04부터). 윤고딕 파일은 넣지 않아요. 로고를 학교 업무 밖에서 쓰지 않도록 안내해 주세요.

## 프로젝트에 넣는 법

프로젝트 안에 이 저장소 내용을 폴더째 복사해서 써요(예: `Claude_Design_MD_UOU/`). 새 판이 나오면 같은 자리에 덮어써요. 이때 그 PC에만 있는 글꼴·원본은 남겨요.

```bash
rsync -a --exclude .git --exclude UOU_CI_font ~/Dev/uou-design-md/ <프로젝트>/Claude_Design_MD_UOU/
```

프로젝트에서 AI에게는 이렇게 알려 주면 돼요: 「사람이 보는 화면·문서는 `Claude_Design_MD_UOU/DESIGN-UOU.md`를 따른다.」

## 고치는 법

1. 이 저장소에서 고치고 `CHANGELOG.md`에 한 줄 남겨요.
2. 앞머리 `revision:` 날짜를 바꿔요.
3. 커밋하고 올린 뒤 각 프로젝트 사본을 위 방법으로 다시 받아요.
