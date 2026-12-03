---
version: alpha
revision: 2026-12-04
name: University of Ulsan (울산대학교)
description: A heritage-grounded academic design language anchored by **UOU Green** (screen `#006B3C`; print spot color DIC 643) — the deep forest green that has signaled the University of Ulsan since its CIS was formalized. **This document is a design grammar (colors, typography, spacing, and content-area component patterns) intended to be applied to NEW content pages and applications. It is NOT a recipe for cloning the official University of Ulsan website shell** — there is no global-nav, no signature-lockup, no language-toggle, no sitemap-link, and no footer component documented here. Builders should NOT auto-render any "ulsan.ac.kr-style" top bar, breadcrumb, or footer chrome unless the user explicitly asks for the official site shell. UOU Green dominates content surfaces; UOU Gray and UOU Yellow appear only as supporting accents (Yellow specifically reserved for emphasis moments such as event banners or "신규(NEW)" badges). Typography is anchored by the institutional **윤고딕 (YoonGothic / YDYGO)** typeface kept locally at `UOU_CI_font/` (not committed — commercial font), with Pretendard / Noto Sans KR / Malgun Gothic as graceful web fallbacks — confident, legible, and tuned for dense bilingual content (Korean + English).

colors:
  primary: "#006B3C"
  logo-green: "#00A663"
  logo-gray: "#5C5B5C"
  primary-deep: "#004D2B"
  primary-light: "#2E8B57"
  secondary-gray: "#58595B"
  secondary-gray-light: "#9EA0A2"
  accent-yellow: "#F2A900"
  accent-yellow-soft: "#FFD966"
  ink: "#1A1A1A"
  ink-muted-80: "#333333"
  ink-muted-60: "#666666"
  ink-muted-40: "#999999"
  body: "#222222"
  body-on-dark: "#FFFFFF"
  body-muted-on-dark: "#D0D0D0"
  hairline: "#E5E5E5"
  divider-soft: "#F0F0F0"
  canvas: "#FFFFFF"
  canvas-warm: "#F7F7F5"
  surface-pearl: "#FAFAFA"
  surface-section-dark: "#004D2B"
  surface-footer: "#1A1A1A"
  surface-footer-deep: "#0D0D0D"
  status-new: "#E63946"
  status-error: "#B3261E"
  status-error-bg: "#FDF0EF"
  status-error-line: "#E8B4B0"
  status-caution: "#8A4F00"
  status-caution-bg: "#FFF7E6"
  status-caution-line: "#E6C48A"
  status-info: "#0066B2"
  on-primary: "#FFFFFF"
  on-dark: "#FFFFFF"
  link-on-light: "#006B3C"
  link-hover: "#004D2B"
  focus-ring: "#F2A900"

typography:
  hero-display:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', -apple-system, sans-serif"
    fontSize: 52px
    fontWeight: 700
    lineHeight: 1.2
    letterSpacing: -1.04px
  display-lg:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 40px
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: -0.8px
  display-md:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 32px
    fontWeight: 700
    lineHeight: 1.3
    letterSpacing: -0.64px
  section-title:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 28px
    fontWeight: 700
    lineHeight: 1.35
    letterSpacing: -0.56px
  heading-lg:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 22px
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: -0.44px
  heading-md:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 1.45
    letterSpacing: -0.36px
  lead:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 20px
    fontWeight: 400
    lineHeight: 1.55
    letterSpacing: -0.4px
  body-lg:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 17px
    fontWeight: 400
    lineHeight: 1.65
    letterSpacing: -0.34px
  body:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 1.7
    letterSpacing: -0.3px
  body-strong:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 1.7
    letterSpacing: -0.3px
  caption:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: -0.26px
  caption-strong:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 13px
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: -0.26px
  fine-print:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: -0.24px
  micro-legal:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 11px
    fontWeight: 400
    lineHeight: 1.4
    letterSpacing: -0.22px
  nav-primary:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 1.0
    letterSpacing: -0.32px
  nav-utility:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.0
    letterSpacing: -0.13px
  button-label:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 1.0
    letterSpacing: -0.3px
  badge-label:
    fontFamily: "YoonGothic, Pretendard, 'Noto Sans KR', 'Malgun Gothic', sans-serif"
    fontSize: 11px
    fontWeight: 700
    lineHeight: 1.0
    letterSpacing: 0px

rounded:
  none: 0px
  xs: 2px
  sm: 4px
  md: 8px
  lg: 12px
  xl: 20px
  pill: 9999px
  full: 9999px

spacing:
  xxs: 4px
  xs: 8px
  sm: 12px
  md: 16px
  lg: 24px
  xl: 32px
  xxl: 48px
  xxxl: 64px
  section: 96px
  hero: 120px

shadows:
  none: "none"
  card-soft: "0 2px 8px rgba(0, 0, 0, 0.06)"
  card-hover: "0 6px 20px rgba(0, 0, 0, 0.10)"
  nav-fixed: "0 1px 4px rgba(0, 0, 0, 0.08)"
  modal: "0 12px 40px rgba(0, 0, 0, 0.18)"

components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.button-label}"
    rounded: "{rounded.sm}"
    padding: 12px 24px
  button-primary-active:
    backgroundColor: "{colors.primary-deep}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.sm}"
  button-outline:
    backgroundColor: "transparent"
    textColor: "{colors.primary}"
    typography: "{typography.button-label}"
    rounded: "{rounded.sm}"
    padding: 12px 24px
    border: "1px solid {colors.primary}"
  button-outline-on-dark:
    backgroundColor: "transparent"
    textColor: "{colors.on-dark}"
    typography: "{typography.button-label}"
    rounded: "{rounded.sm}"
    padding: 12px 24px
    border: "1px solid {colors.on-dark}"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink-muted-80}"
    typography: "{typography.button-label}"
    rounded: "{rounded.sm}"
    padding: 10px 16px
  button-icon-square:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    size: 44px
    border: "1px solid {colors.hairline}"
  text-link:
    backgroundColor: "transparent"
    textColor: "{colors.link-on-light}"
    typography: "{typography.body}"
  text-link-on-dark:
    backgroundColor: "transparent"
    textColor: "{colors.on-dark}"
    typography: "{typography.body}"
  hero-band:
    backgroundColor: "{colors.surface-section-dark}"
    textColor: "{colors.on-dark}"
    typography: "{typography.hero-display}"
    rounded: "{rounded.none}"
    padding: 120px 64px
  hero-photographic:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.on-dark}"
    typography: "{typography.hero-display}"
    rounded: "{rounded.none}"
    padding: 120px 64px
  section-band-light:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    typography: "{typography.section-title}"
    rounded: "{rounded.none}"
    padding: 96px 64px
  section-band-warm:
    backgroundColor: "{colors.canvas-warm}"
    textColor: "{colors.ink}"
    typography: "{typography.section-title}"
    rounded: "{rounded.none}"
    padding: 96px 64px
  section-band-dark:
    backgroundColor: "{colors.surface-section-dark}"
    textColor: "{colors.on-dark}"
    typography: "{typography.section-title}"
    rounded: "{rounded.none}"
    padding: 96px 64px
  notice-card:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    typography: "{typography.heading-md}"
    rounded: "{rounded.md}"
    padding: 24px
    border: "1px solid {colors.hairline}"
    shadow: "{shadows.none}"
  notice-card-hover:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    shadow: "{shadows.card-hover}"
  notice-card-featured:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-dark}"
    typography: "{typography.heading-md}"
    rounded: "{rounded.md}"
    padding: 24px
  news-tile:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    typography: "{typography.heading-md}"
    rounded: "{rounded.md}"
    padding: 0
    border: "1px solid {colors.hairline}"
  quick-link-card:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    typography: "{typography.body-strong}"
    rounded: "{rounded.md}"
    padding: 24px
    border: "1px solid {colors.hairline}"
  quick-link-card-active:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-dark}"
    rounded: "{rounded.md}"
  badge-new:
    backgroundColor: "{colors.status-new}"
    textColor: "{colors.on-dark}"
    typography: "{typography.badge-label}"
    rounded: "{rounded.xs}"
    padding: 3px 6px
  badge-yellow:
    backgroundColor: "{colors.accent-yellow}"
    textColor: "{colors.ink}"
    typography: "{typography.badge-label}"
    rounded: "{rounded.xs}"
    padding: 3px 6px
  badge-category:
    backgroundColor: "transparent"
    textColor: "{colors.primary}"
    typography: "{typography.caption-strong}"
    rounded: "{rounded.xs}"
    padding: 2px 6px
    border: "1px solid {colors.primary}"
  search-input:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.sm}"
    padding: 12px 16px
    height: 44px
    border: "1px solid {colors.ink-muted-60}"
  tab-active:
    backgroundColor: "transparent"
    textColor: "{colors.primary}"
    typography: "{typography.heading-md}"
    border-bottom: "2px solid {colors.primary}"
    padding: 12px 16px
  tab-inactive:
    backgroundColor: "transparent"
    textColor: "{colors.ink-muted-60}"
    typography: "{typography.heading-md}"
    padding: 12px 16px
  chart-series-focus:
    color: "{colors.primary}"
  chart-series-rest:
    color: "{colors.secondary-gray-light}"
  chart-reference-line:
    color: "{colors.ink-muted-60}"
    strokeDasharray: "4 4"
---

## Overview

> ### ⚠️ Scope of this design system
>
> **This is a design grammar, not a website clone.** Apply the colors, typography, spacing, and content-area components below to your own content pages, internal tools, research pages, presentations, or applications.
>
> **Do NOT auto-render any of the following unless the user explicitly asks for the official ulsan.ac.kr site shell:**
> - Global top navigation bar (the row with 대학소개 / 대학·대학원 / 입학 / 학사 / 산학협력 / 연구 / 캠퍼스 라이프)
> - Utility row (로그인 / ENG / 中文 / Sitemap / Family Sites)
> - The website's header lockup bar (Girin signature + global navigation as one top bar)
> - Breadcrumb trail (홈 > 대학소개 > …)
> - Site footer with address/contact/copyright
>
> **Signatures themselves are not banned.** The rule is: *no signature as part of a recreated website shell; signatures on promotional and print material are expected.* A small app-header signature next to the app's own title is allowed (see **Placement rules for apps**), and posters, banners, signs and slides carry a signature as described in **Print Rules**.
>
> Those elements belong to the operational ulsan.ac.kr website and are intentionally NOT documented as components in this file. If a builder needs them for an official sub-site, they should be sourced from the university's CIS/web team — not generated from this design grammar.
>
> **What this system IS for:** a content page, a research-group landing page, a slide deck, an internal dashboard, a course-material site, or any artifact that should *feel* like UOU but live on its own.

The University of Ulsan's design language is a **dense, institutionally-confident Korean academic presence**. When applied to a content page, it organizes information as a stack of horizontal bands: a brand-statement hero, content sections (notice/news tile grids, program intros), a deep-green feature band as a mid-page anchor, and quick-access utility zones. The dominant moment is **UOU Green** (`{colors.primary}` #006B3C — the screen green, deliberately deeper than the DIC 643 print color; see **Green: screen vs. print**) appearing in primary CTAs, link colors, the dark feature band that anchors mid-page rhythm, category tags, and active states.

The information density is significantly higher than Western product sites — this is the rule across Korean academic surfaces, where pages must function simultaneously as marketing surface, news desk, and resource hub. The design grammar handles that load by leaning on three structural moves: (1) a generous photographic or color-block hero, (2) tightly-organized tile grids with subtle 1px hairline borders rather than heavy elevation, and (3) a deep-green feature band (`{colors.surface-section-dark}`) that visually centers the page rhythm.

Typography is anchored by **윤고딕 (YoonGothic / YDYGO)** — the institutional typeface kept locally in `UOU_CI_font/`, with Pretendard / Noto Sans KR as web fallbacks — carrying characteristic tight negative tracking (`-0.02em` to `-0.04em` on display sizes) that gives Korean Hangul its modern, confident cadence. Body copy runs at 15px (smaller than Western standards but normal for Korean web) at 1.7 line-height, which is the leading required to make Hangul + interspersed English read comfortably in dense layouts.

The official UOU **Girin (기린)** symbol mark is a heritage asset governed by the university's CIS — this design grammar does NOT redraw or restyle the mark. The official CI assets are provided as **SVG** at `UOU_CI/svg/` — converted path-for-path from the official AI originals on the UOU UI page (see **Logo Assets (SVG)** below); reference those files directly rather than recreating the mark. The AI originals are kept locally at `UOU_CI/ai/` for print production. This document only describes how UOU-flavored content surfaces should look, not how the institutional logo is constructed.

## Visual Theme & Atmosphere

A *Korean institutional academic system* with traceable design-conservative roots. The system reads as: **established, trustworthy, regionally rooted (Ulsan / industrial heritage), academically serious**. There is no playful chrome, no decorative gradients, no novelty animations. The brand moments are:

1. **UOU Green dominant** (`{colors.primary}` #006B3C — the screen UI green, set deeper than DIC 643's screen value #00A663 so that white text and small text pass WCAG AA; see **Green: screen vs. print**). It anchors primary CTA fills, link color on light surfaces, the dark feature band, category tags, tab-active states, and the rare "featured" emphasis tile.
2. **Photographic hero** — full-bleed campus photography (Mugeo campus aerials, lab/research imagery, student life), typically darkened with an overlay so the white headline reads. This is where the brand's emotional moment lives.
3. **Tile grids over cards** — news and notices are organized as a 3-or-4-column tile grid with a single 1px hairline border (`{colors.hairline}` #E5E5E5) and no shadow at rest. Hover lifts elevation gently (`{shadows.card-hover}`).
4. **Yellow as exception** (`{colors.accent-yellow}` #F2A900 — screen rendering of DIC 207). Used only on "신규(NEW)" badges, event announcements, focus rings, and rare emphasis moments. Never used as a general accent.
5. **Gray as structure** (`{colors.secondary-gray}` #58595B — screen rendering of DIC 654). Used for body-secondary text, hairlines, and supporting metadata. Never used decoratively.

**Color-block page rhythm:** White hero (or photographic dark hero) → White content tile section → Dark green feature band (CTA / vision statement / featured highlight) → Warm-cream supporting zone → White content section → (page ends, OR a closing dark band if context demands). The dark-green band in the middle is the page's spine — without it, the layout would read as flat utility. Pages should have **one** deep-green feature band, not several.

## Logo Assets (SVG)

All logos are **SVG only**. They were converted path-for-path (no tracing, no redrawing, no embedded raster) from the official AI originals published on the UOU UI page (`ulsan.ac.kr` › 대학소개 › 대학상징 › 울산대 UI, checked 2026-11-16). Sheet files were split into one logo per file and cropped to the artwork with a 2pt margin. Do not redraw, re-color (except the white negatives below), stretch, or rearrange them.

> 사용 조건 (학교 UI 페이지 고지): UI와 마스코트는 상표권 등으로 보호되는 공식 자산이며, 계약·사전 승인 없는 **상업적** 사용은 금지된다. 학교 업무용 비상업 도구·문서에서만 쓴다.

### Files — `UOU_CI/svg/`

| File | What it is | Use for |
|---|---|---|
| `uou-symbol-mark.svg` | 심볼마크 (기린·교표·1970·교명 원형) | 표지, 상장·수료증, 공식 행사 인쇄물 |
| `uou-logomark-solid.svg` | 로고마크 UOU (채움) | 파비콘, 작은 아이콘, 앱 마크 |
| `uou-logomark-solid-white.svg` | 로고마크 UOU 흰색 (Negative) | 짙은 초록 바탕 |
| `uou-logomark-outline.svg` | 로고마크 UOU (윤곽선) | 장식·워터마크 |
| `uou-logotype-ko.svg` / `-white` | 국문 로고타입 "울산대학교" | 글자 로고만 필요할 때 |
| `uou-logotype-en.svg` | 영문 로고타입 "UNIVERSITY OF ULSAN" | 영문 자료 |
| `uou-logotype-ko-foundation-stacked.svg` | "학교법인 울산공업학원" 위 + 울산대학교 | 법인 명의 문서 |
| `uou-logotype-ko-foundation-inline.svg` | 학교법인 울산공업학원 + 울산대학교 가로 | 법인 명의 문서 |
| `uou-signature-uou-horizontal.svg` / `-white` | 시그니처: UOU + 울산대학교 + 영문 (가로) | **앱 머리글**, 포스터·현수막 하단 |
| `uou-signature-uou-vertical.svg` / `-white` | 시그니처: UOU 위 + 울산대학교 + 영문 (세로) | 배너 상단, 정사각 판형 |
| `uou-signature-uou-vertical-en.svg` | 시그니처: UOU 위 + 영문 | 영문 판형 |
| `uou-signature-kirin-horizontal.svg` | 시그니처: 기린 심볼 + 울산대학교 + 영문 (가로) | 공식 문서 머리, 보도자료 |
| `uou-signature-kirin-horizontal-ko.svg` | 기린 심볼 + 울산대학교 (가로, 국문만) | 공식 문서 머리 |
| `uou-signature-kirin-vertical.svg` / `-ko` | 기린 심볼 위 + 교명 (세로) | 표지 가운데 |

### Department signatures (응용형) — `UOU_CI/svg/applied/`

All **343** department signatures from 시그니처 응용형 1–5 are split into one SVG each. They cover colleges, schools, administrative offices, institutes and project groups, with separate sets for 융합학부 개편 후 and 개편 전. Use them for banners, posters and signs made for a department.

| Folder | Form | Count |
|---|---|---|
| `kirin-horizontal/` | 기린 심볼 + 울산대학교 \| 부서명 (가로) | 69 |
| `kirin-horizontal-address/` | 기린 + 국·영문 교명 \| 부서명 + 주소·전화·팩스 줄 (서식 머리용) | 69 |
| `kirin-vertical/` | 기린 위, 교명·영문, 아래 부서명 (세로) | 68 |
| `uou-horizontal-address/` | UOU + 국·영문 교명 \| 부서명 + 주소·전화·팩스 줄 | 69 |
| `uou-vertical/` | UOU 위, 교명·영문, 아래 부서명 (세로) | 68 |

- File name: `<개편후|개편전>_<sheet order>_<부서명>.svg`, for example `uou-vertical/개편전_68_총동문회.svg`.
- `applied/index.json` lists every file with its type, section (개편 후/전), department name and size in pt. Apps should read this file rather than parse file names.
- `applied/index.html` is a browsing page with search by department name and filters for type and 개편 전/후. Clicking a signature downloads it.
- Department names were read from the artwork and cross-checked across the five sheets. Sheets 1, 2 and 4 have identical 69-name lists, and sheets 3 and 5 have identical 68-name lists. The one difference, `공학교육혁신센터`, appears only in the horizontal sheets, and that matches the originals.
- The address-line variants carry the placeholder `(052) 000-0000` exactly as in the original. Treat them as letterhead templates, not finished signatures.
- Prefer the **개편 후** set for current organizations. The 개편 전 set is kept for old units that still exist and for reproducing past materials.

`UOU_CI/svg/sheets/` keeps the whole-sheet conversions (local only, not committed): 장식문양, 전용문양, 전용서체 견본, the five applied sheets, and the original logomark, logotype and signature sheets.

The `-white` files are derived from the originals by setting every fill to white. 학교 UI 페이지에 Negative 로고마크가 공식 형태로 실려 있다. 시그니처·로고타입의 흰색판은 같은 규칙으로 만든 파생본이다.

### Green: screen vs. print

UOU Green has **one print color and two screen values**, each with its own job.

| What | Value | Used for |
|---|---|---|
| Print spot color (official) | **DIC 643** · CMYK C100 + Y100 · 3M Bright Green | Anything printed: the signature, and the ink name on print orders |
| DIC 643 on screen | `{colors.logo-green}` #00A663 | Inside the logo SVGs only |
| Screen UI green | `{colors.primary}` #006B3C | UI fills, text, links, theme backgrounds — chosen **deeper than DIC 643** |

The other two institutional colors, from the same UI page: **UOU Gray** DIC 654 · CMYK K80 · 3M Dark Grey (screen UI `#58595B`, logo `#5C5B5C`), and **UOU Yellow** DIC 207 · CMYK C20 + M40 + Y100 · 3M Yellow (screen `#F2A900`). Source: 학교 UI 페이지, checked 2026-11-16.

- **Logos keep their own colors** (`logo-green`, `logo-gray`). Never recolor a logo to `{colors.primary}`.
- **UI fills and text use `{colors.primary}` #006B3C.** On white, #00A663 has about 3:1 contrast and is too light for text or small controls; #006B3C passes WCAG AA (white text on it 6.63:1). The live ulsan.ac.kr site also uses a deep green (≈ #055A23) for its UI chrome.
- **Print orders** name the official values above, not hex. Write the color line as: *"시그니처는 DIC 643, 바탕·글자 면 색은 시안 화면색 #006B3C의 색감 유지."* If a printer matches a #006B3C surface to DIC 643, the piece comes out lighter than the proof and white text drops from 6.63:1 to about 3.17:1.
- The CMYK values stored inside the AI originals (Green 100/0/86/0, Gray 75/69/67/5) are **reference only**; the UI-page values above win.

### Placement rules for apps

- App header: `uou-signature-uou-horizontal.svg` at 28–32px height, left-aligned, followed by the app's own title. Do not add the ulsan.ac.kr global navigation.
- Favicon / tiny mark: `uou-logomark-solid.svg`.
- Keep clear space around any logo of at least the width of one "U" stroke. Minimum heights are signature 24px and logomark 16px. These are this app's defaults, not CIS rules: the CIS PDF manual's clear-space and minimum-size rules were not available on the UI page. Replace these values when the manual is obtained.

## Color Palette & Roles

### Source colors (institutional)

The University of Ulsan publishes its color spec as **DIC numbers** (the Dainippon Ink standard widely used in Korea/Japan for spot-color printing), not as web hex. The values below are the **screen values** used by this system. Gray and Yellow are close renderings of their spot colors; Green is deliberately deeper than DIC 643 for contrast (see **Green: screen vs. print**).

- **UOU Green** (`#006B3C`) — screen UI green; the print spot color is DIC 643 (see **Green: screen vs. print**). The primary brand surface. Used for primary CTA fills, link color on light surfaces, navigation active states, and category tags. The logos themselves keep `{colors.logo-green}`.
- **UOU Gray** (`#58595B`) — screen rendering of DIC 654. Secondary brand color. Used for body-secondary text, supporting metadata, hairlines, and quiet utility surfaces.
- **UOU Yellow** (`#F2A900`) — screen rendering of DIC 207. Tertiary accent. **Reserved** for emphasis-only — "NEW" badges, event highlights, focus rings. Never a general-purpose accent.

### Extended UI palette

- **Primary Deep** (`#004D2B`) — Active/pressed state for primary CTA; also the dark feature-band surface (`{colors.surface-section-dark}`).
- **Primary Light** (`#2E8B57`) — Used sparingly for hover tints and decorative accents on light surfaces.
- **Yellow Soft** (`#FFD966`) — Background washes for legacy event sections; gentler than full UOU Yellow.

### Neutrals & text

- **Ink** (`#1A1A1A`) — Primary heading color on light surfaces. Not pure black.
- **Body** (`#222222`) — Body copy on light surfaces.
- **Ink Muted 80 / 60 / 40** (`#333333` / `#666666` / `#999999`) — Three-step muted ladder for secondary text, captions, and disabled states.
- **Hairline** (`#E5E5E5`) — The 1px tile borders and table dividers. The most-used neutral after white. **Not for form-input borders** — at 1.26:1 on white it fails WCAG 1.4.11 (see Inputs & Forms).
- **Divider Soft** (`#F0F0F0`) — Section dividers and form-row separators.

### Surfaces

- **Canvas** (`#FFFFFF`) — Primary page surface.
- **Canvas Warm** (`#F7F7F5`) — Section bands that need to break two consecutive white zones (supporting zones, stats bands, alternate content sections).
- **Surface Pearl** (`#FAFAFA`) — Dropdown menus, search-suggestion containers, table-row alternates.
- **Surface Section Dark** (`#004D2B`) — The deep-green feature band. Always paired with `{colors.on-dark}` text.
- **Surface Footer** (`#1A1A1A`) — Reserved for the official site shell only. Do NOT apply this surface to content-page bottoms; let the page end on a content section instead.
- **Surface Footer Deep** (`#0D0D0D`) — Reserved for the official site shell only.

### Semantic & status

- **Status New** (`#E63946`) — The red "NEW" badge color. Reserved for this badge only — not used as a general error color. (On white it is only 4.17:1, below AA 4.5:1 for 13–15px text.)
- **Status Error** (`#B3261E`) — Error text, error notices, invalid-input messages, "기한 지남" badges. 6.54:1 on white, 5.9:1 on its tint; white text on it is also 6.54:1. Tint `status-error-bg` #FDF0EF, border `status-error-line` #E8B4B0.
- **Status Caution** (`#8A4F00`) — Warnings ("외부 공급자", "저장 전", unsaved changes). 6.56:1 on white, 6.16:1 on its tint `status-caution-bg` #FFF7E6; border `status-caution-line` #E6C48A. Caution is a dark brown text on a pale tint — **not yellow**, because yellow is reserved for badges/focus/events.
- Never rely on color alone: error and caution states always carry words ("오류:", "기한 지남", "외부").
- **Status Info** (`#0066B2`) — External-link or download-link indicator.
- **Focus Ring** (`#F2A900`) — Re-uses UOU Yellow for keyboard focus outlines (2px solid, 2px offset).

### Color usage discipline

- One brand green only (`{colors.primary}`). Don't introduce blue, teal, or alternative green tints.
- Yellow appears in three contexts only: NEW badges, focus rings, and rare event highlights.
- Gray is structural, never decorative — it builds hierarchy in text and dividers, but doesn't appear as a fill.
- Pure black is rare; everywhere else uses `{colors.ink}` (#1A1A1A) for warmer rendering.

## Typography Rules

### Font Family

- **Primary stack:** `YoonGothic, Pretendard, "Noto Sans KR", "Malgun Gothic", -apple-system, sans-serif`

**윤고딕 (YoonGothic / YDYGO)** is the institutional brand typeface, kept locally under `UOU_CI_font/` (10 weight files, `YDYGO115`–`YDYGO165` and `YDYGO520`–`YDYGO550`). It is the primary face for all UOU-flavored surfaces. Because 윤고딕 is a **commercial Yoon Design font** (not an open web font), the stack falls back to **Pretendard → Noto Sans KR → Malgun Gothic** so text stays on-brand-adjacent and fully legible wherever 윤고딕 can't be embedded or installed.

The logical CSS family name `YoonGothic` must be wired up with `@font-face`, mapping each design weight to the matching `.ttf` file (see the weight-mapping table below). Each 윤고딕 weight ships as its own family reporting `usWeightClass: 400`, so you **cannot** rely on the browser to synthesize 600/700 — declare each weight explicitly.

#### `@font-face` weight mapping

The design system uses three weights (400 / 600 / 700). Map them to the **윤고딕 100 series** as follows:

| Design weight | 윤고딕 file | Role |
|---|---|---|
| 400 (Regular / body) | `YDYGO135.ttf` | Body copy, lead, captions |
| 600 (Semibold / medium) | `YDYGO155.ttf` | Card titles, nav primary, headings |
| 700 (Bold / display) | `YDYGO165.ttf` | Hero, display, section titles |

```css
@font-face { font-family: "YoonGothic"; font-weight: 400; src: url("UOU_CI_font/YDYGO135.ttf"); }
@font-face { font-family: "YoonGothic"; font-weight: 600; src: url("UOU_CI_font/YDYGO155.ttf"); }
@font-face { font-family: "YoonGothic"; font-weight: 700; src: url("UOU_CI_font/YDYGO165.ttf"); }
```

> **Weight mapping is confirmed** (visually verified against rendered samples). All files report `usWeightClass: 400`, so the ladder follows the 윤고딕 naming convention (`x15`→`x65` = light→heavy within the 100 series); the 135 / 155 / 165 steps give clean, well-separated 400 / 600 / 700 contrast. The 500 series (`YDYGO520`–`YDYGO550`) remains available as an alternate optical set for heavier display moments if ever needed.

For research/academic surfaces (graduate-school pages, research-center sub-sites), the same stack applies.

### Hierarchy

| Role | Size | Weight | Line Height | Letter Spacing | Notes |
|------|------|--------|-------------|----------------|-------|
| Hero Display | 52px | 700 | 1.2 | -1.04px (-0.02em) | Photographic hero h1 |
| Display Large | 40px | 700 | 1.25 | -0.8px | Section opening h2 |
| Display Medium | 32px | 700 | 1.3 | -0.64px | Sub-section h2 |
| Section Title | 28px | 700 | 1.35 | -0.56px | Tile-grid section heading |
| Heading Large | 22px | 600 | 1.4 | -0.44px | Card titles, sidebar heads |
| Heading Medium | 18px | 600 | 1.45 | -0.36px | Notice/news titles, tabs |
| Lead | 20px | 400 | 1.55 | -0.4px | Hero sub-copy, intro paragraphs |
| Body Large | 17px | 400 | 1.65 | -0.34px | Long-form content body |
| Body | 15px | 400 | 1.7 | -0.3px | Default UI body, list items |
| Caption | 13px | 400 | 1.5 | -0.26px | Metadata, dates, source labels |
| Fine Print | 12px | 400 | 1.5 | -0.24px | Source lines, legal text |

### Principles

- **Tight negative tracking** (`-0.02em` to `-0.04em` on display sizes) is universal — this is what makes Korean Hangul read with modern confidence rather than typewriter-flat.
- **1.7 body line-height** is the Korean web standard, not 1.5 — Hangul characters are visually denser per line than Latin characters and need the extra leading. **Don't tighten body line-height below 1.65.**
- **Font weights used:** 400 (body), 600 (medium emphasis, card titles, nav primary), 700 (display, section titles). Weight 500 is deliberately skipped — the contrast between 400 and 600 is the primary hierarchy signal.
- **No italics in Korean.** Hangul has no italic form — emphasis comes through weight (600 → 700) or color (UOU Green link).
- **Bilingual surfaces** — when Korean and English appear together (program names, faculty bios), 윤고딕 (and the Pretendard fallback) handles both at the same x-height. Don't mix typefaces.

### Notes on font availability

윤고딕 (YoonGothic / YDYGO) is a **commercial typeface from Yoon Design (윤디자인)**. The user has confirmed a license for UOU work (2026-11-17), so it may be self-hosted via `@font-face` on UOU surfaces and embedded in UOU documents.

- **The font files are not in this repository.** Each PC keeps its own copy in `UOU_CI_font/` (see `UOU_CI_font/README.md`). Never commit them, and never send them outside UOU work.
- For a single HTML file sent to other people, embed only the glyphs used (`tools/uou_fonts.py`, about 120KB) instead of linking the 3MB files.
- **Fallback chain:** Pretendard (open source, OFL) → Noto Sans KR → Malgun Gothic. Use it when 윤고딕 is missing on a PC, fails to load, or cannot be embedded (email, third-party embeds). Apps that ship to other PCs should bundle Pretendard as the stand-in.
- 학교 UI 페이지 names the school typeface **"윤서체 우리고딕"**, while the files here are 윤고딕 (YDYGO). How the two relate is **not confirmed**; in practice 윤고딕 has been used.

## Component Stylings

### Buttons

**`button-primary`** — The dominant CTA. Background `{colors.primary}` (UOU Green #006B3C), text `{colors.on-primary}` in `{typography.button-label}` (15px / 600 / -0.3px), rounded `{rounded.sm}` (4px — note: Korean institutional buttons typically use a small radius rather than full-pill, signaling formality), padding 12px × 24px. Active state shifts background to `{colors.primary-deep}` (#004D2B). Used for "지원하기 (Apply)", "입학 안내 (Admissions)", "자세히 보기 (View More)" primary actions.

**`button-outline`** — Secondary action. Transparent background, text `{colors.primary}`, 1px solid `{colors.primary}` border. Same radius/padding/typography as primary. Used for "더보기 (More)" links into the news/notice archives, alternative actions paired with a primary.

**`button-outline-on-dark`** — On the deep-green feature band (`{colors.surface-section-dark}`). Transparent background, white text, white border. Same proportions as `{components.button-outline}`.

**`button-ghost`** — Tertiary, inline action. No background, no border, text `{colors.ink-muted-80}` in `{typography.button-label}`. Used in tables, list rows, dense utility surfaces.

**`button-icon-square`** — 44 × 44px square button for utility actions (search toggle, language toggle, accessibility menu). Background `{colors.canvas}`, 1px solid `{colors.hairline}`, rounded `{rounded.sm}`.

**`text-link`** — Inline body links in `{colors.link-on-light}` (UOU Green). Underlined on hover, not at rest. On dark surfaces, switch to `{components.text-link-on-dark}` which uses `{colors.on-dark}` (white) — UOU Green disappears against `{colors.surface-section-dark}`.

### Site Shell — INTENTIONALLY EXCLUDED

> The official ulsan.ac.kr global navigation, language toggle, sitemap link, header signature bar, breadcrumb, and footer are **deliberately not documented as components** in this design grammar. They belong to the operational university website and should not be auto-generated when applying this system to a content page, research-group landing page, slide deck, or internal tool.
>
> If you are building a UOU-branded artifact and need a header, build a **minimal page header that fits the artifact's actual purpose** — for example: a small wordmark + page-title + back-link, or a simple page-title bar in `{typography.section-title}`. Do not reproduce the full corporate top bar from the official homepage unless you are working on the official site itself.

### Hero & Section Bands

**`hero-photographic`** — Full-bleed campus photography hero. Background image (campus aerial, research lab, students) with a 40% black overlay layer for text legibility. Text `{colors.on-dark}` in `{typography.hero-display}` (52px / 700). Optional sub-line in `{typography.lead}` (20px / 400). Optional `{components.button-primary}` CTA. Padding 120px × 64px (vertical × horizontal). The hero may include a subtle photo carousel with dot indicators bottom-center.

**`hero-band`** — Non-photographic hero used on interior pages. Background `{colors.surface-section-dark}` (deep green), white text. Same proportions as photographic hero but no image overlay. Used on policy/about pages where photography isn't appropriate. **Note:** this is a CONTENT hero (a band that holds the page's title and intro). It does NOT include a global navigation row above it; if you need a header, build a minimal one specific to your page.

**`section-band-light`** — Standard content section. Background `{colors.canvas}`, padding 96px × 64px. Centered content max-width 1200px. Used for content body, tile grids, program intros.

**`section-band-warm`** — Contrast section. Background `{colors.canvas-warm}` (#F7F7F5). Used to break two consecutive white sections — typically a supporting zone or a stats band.

**`section-band-dark`** — The deep-green feature band. Background `{colors.surface-section-dark}` (#004D2B), white text, padding 96px × 64px. Used **once per page**, mid-rhythm, to host a CTA, vision statement, or featured highlight.

### Cards & Containers

**`notice-card`** — The primary content tile (notices, news, announcements, items in a list). Background `{colors.canvas}`, 1px solid `{colors.hairline}` border, rounded `{rounded.md}` (8px), padding 24px. Vertical stack: optional `{components.badge-category}` → title in `{typography.heading-md}` (clamped to 2 lines with ellipsis) → date + author in `{typography.caption}` with `{colors.ink-muted-60}`. No shadow at rest; on hover, transitions to `{components.notice-card-hover}` with `{shadows.card-hover}` and a 1px upward translate.

**`notice-card-featured`** — The "main notice" tile, typically the first card in a notice grid. Background `{colors.primary}` (UOU Green), text `{colors.on-dark}`. Same dimensions as `{components.notice-card}`. Used to elevate the most important item in a list.

**`news-tile`** — Image-led tile. 1px hairline border, rounded `{rounded.md}`. Top: 16:9 image crop. Below: padding 20px, category badge, title in `{typography.heading-md}`, date in `{typography.caption}`. Hover behavior identical to `{components.notice-card}`.

**`quick-link-card`** — Dense link tile for navigating between related resources. Square or near-square card, 1px hairline border, rounded `{rounded.md}`, padding 24px. Centered icon (24px–32px) above a label in `{typography.body-strong}`. On hover, fills with `{colors.primary}` and text inverts to white (`{components.quick-link-card-active}`).

### Badges

**`badge-new`** — Red "NEW" pill on recent items. Background `{colors.status-new}` (#E63946), white text in `{typography.badge-label}` (11px / 700), rounded `{rounded.xs}` (2px), padding 3px × 6px. Inline-positioned to the right of a title.

**`badge-yellow`** — Yellow event/highlight badge. Background `{colors.accent-yellow}`, dark text. Same dimensions as `{components.badge-new}`. Used for "EVENT", "공지(Notice)" emphasis.

**`badge-category`** — Outline category tag (학사, 입학, 채용, 행사, or any custom category). Transparent background, `{colors.primary}` text and 1px border. Used to categorize items in a grid.

### Inputs & Forms

**`search-input`** — A search field for content within a page. Background `{colors.canvas}`, text `{colors.ink}` in `{typography.body}`, 1px solid `{colors.hairline}` border, rounded `{rounded.sm}`, padding 12px × 16px, height 44px. Leading icon: search glyph in `{colors.ink-muted-60}`. Focus state: border swaps to `{colors.primary}`, 2px outer focus ring in `{colors.focus-ring}` (UOU Yellow) at 2px offset.

**Input border** — Text inputs, selects and textareas use a 1px `{colors.ink-muted-60}` (#666666) border. The border is the only visual cue for where a field is, so it must meet WCAG 1.4.11 non-text contrast (3:1): `hairline` #E5E5E5 is 1.26:1 and `ink-muted-40` #999999 is 2.85:1, both too light; #666666 is 5.74:1. Height 44px, rounded `{rounded.sm}`, text `{typography.body}`.

**Labels** — Field labels sit above the field in `{typography.body-strong}` (15px / 600, `{colors.ink-muted-80}`). Hint text under a field (e.g. a date preview) uses `{typography.caption}` in `{colors.ink-muted-60}` — never `{colors.primary}`, which would read as a link.

Validation and error states use `{colors.status-error}` for invalid input and `{colors.primary}` for valid — `{colors.status-new}` stays reserved for the NEW badge.

### Tabs

**`tab-active`** — Selected tab in a tab group. Text `{colors.primary}`, 2px solid `{colors.primary}` bottom border, padding 12px × 16px.

**`tab-inactive`** — Unselected tab. Text `{colors.ink-muted-60}`, no border, same padding.

App header menus (a minimal app header, not the site shell) use the `tab-active` / `tab-inactive` colors and underline with `{typography.nav-primary}` (16px / 600). A detail screen under a menu item (e.g. one event under "행사 목록") keeps that menu item active (`aria-current="page"`).

### Tables on small screens

At ≤ 640px, data tables do not scroll sideways inside their box (hidden columns give no cue). List tables stack each row as a card with a small `{typography.caption-strong}` label before each value; input tables (program, budget rows) fold each row into a vertical form, with the row's remove button labelled by row ("예산 2행(다과) 빼기").

### Charts

**One focus value in UOU Green; everything else gray.** A chart answers one question, so only the value that answers it gets the brand color.

| Element | Token |
|---|---|
| The value the chart is about (our department, this year, the target item) | `{components.chart-series-focus}` (`{colors.primary}`) |
| Comparison values | `{components.chart-series-rest}` (`{colors.secondary-gray-light}`) |
| Average / benchmark / target line | `{components.chart-reference-line}` (dashed) |
| Axes and grid | `{colors.hairline}` lines, labels in `{typography.caption}` / `{colors.ink-muted-60}` |

- **Title states the conclusion**: 「취업률이 3년 연속 올랐다」, not 「연도별 취업률 추이」. The source goes under the chart in `{typography.caption}` (「출처: 대학알리미 2026」).
- **Label values directly** on bars or line ends instead of a legend. Because comparison bars are light gray, the numbers carry the meaning — never color alone.
- Bar or line charts first. No pie or donut charts beyond 3 slices, no 3D, no gradients, no shadows.
- Yellow is not a series color. At most one small `{colors.accent-yellow}` marker for "target reached".
- On the Green or Deep green theme (**Print Rules**), the focus series is `{colors.on-dark}` and comparisons are `{colors.primary-light}`.

## Do's and Don'ts

### Do
- Use `{colors.primary}` (UOU Green #006B3C) as the dominant brand surface — symbol mark, primary CTA, link color, navigation active states, category tags, the deep-green feature band's lighter sibling.
- Set hero headlines in `{typography.hero-display}` or `{typography.display-lg}` with negative letter-spacing (`-0.02em` to `-0.04em`) for the modern Hangul cadence.
- Run body copy at 1.7 line-height — Korean text needs the leading; tightening makes Hangul stacks hard to scan.
- Use `{components.section-band-dark}` once per page to anchor the rhythm — the page should have one deep-green moment, not several.
- Reserve `{colors.accent-yellow}` for "NEW" badges, focus rings, and rare event highlights only.
- Use `{rounded.sm}` (4px) on buttons — the institutional formality requires a small, controlled radius.
- Apply `{shadows.card-hover}` only on hover, not at rest — at-rest tiles use a 1px hairline border. Only tiles that can actually be clicked get the hover lift; a non-interactive card stays flat.
- Use 윤고딕 (YoonGothic) as the primary face, with Pretendard / Noto Sans KR as fallback — all handle Hangul + Latin at the same baseline.

### Don't
- **Don't auto-render the official ulsan.ac.kr site shell.** Specifically: do NOT add a top utility row (로그인 / ENG / 中文 / Sitemap / Family Sites), do NOT add the 7-item primary nav (대학소개 / 대학·대학원 / 입학 / 학사 / 산학협력 / 연구 / 캠퍼스 라이프), do NOT rebuild the website's Girin-signature header bar, do NOT add a breadcrumb trail, and do NOT append the corporate footer with university address and copyright. Those belong to the operational university website, not to artifacts that merely *use* this design grammar. (This is about the web shell only: a small app-header signature is fine, and promotional/print pieces should carry a signature — see **Print Rules**.)
- Don't redraw the Girin symbol mark from this document. If the official mark is genuinely required for a piece of work, use the SVG files in `UOU_CI/svg/` (or the AI originals in `UOU_CI/ai/` for print).
- Don't introduce a second brand color (no blues, teals, or alternative greens). UOU Green is the single brand fill.
- Don't use yellow as a general accent — it's reserved for badge/focus/event use. In apps, don't paint yellow side stripes on cards or rows; one "오늘"-type yellow badge per item is enough.
- Don't use full-pill (`{rounded.pill}`) buttons on institutional surfaces; the small-radius `{rounded.sm}` is the system grammar.
- Don't tighten body line-height below 1.65 — it breaks Hangul readability.
- Don't use weight 500 — the system uses 400, 600, 700; the 400→600 contrast is the primary hierarchy.
- Don't add decorative gradients or shadow chrome to cards — the system is flat-with-hover, not elevated-by-default.
- Don't italicize Hangul — italics don't exist in Korean type. Use weight or color for emphasis.
- Don't run lines longer than ~80 characters on body copy — Korean web typography norms favor shorter measure than Latin.

## Responsive Behavior

### Breakpoints

| Name | Width | Key Changes |
|---|---|---|
| Small phone | ≤ 375px | Single-column tile stack; app-header tabs fold into one menu button; hero h1 drops to 32px |
| Phone | 376–640px | Single-column; news tiles maintain image-on-top layout; quick-link grid 2-col |
| Tablet portrait | 641–834px | Notice grid becomes 2-col; quick-link grid 3-col |
| Tablet landscape | 835–1024px | Notice grid 3-col; quick-link grid 4-col |
| Small desktop | 1025–1280px | Full layout; notice/news grids 3-col; content max-width 1200px |
| Desktop | 1281–1600px | Standard desktop; quick-link grid 5–6 col |
| Wide desktop | ≥ 1601px | Content locks at 1400–1440px max; outer margins absorb extra width |

### Touch Targets
- Minimum 44 × 44px for all interactive elements (button, icon button, search input, tab). This includes small in-row buttons in tables and task lists: keep the 44px height and shrink only the horizontal padding (e.g. `0 12px`); tighten dense lists by reducing row padding, not control height.
- `{components.button-primary}` lands at ~44 × 100px+ depending on label.
- App-header menu items and the folded menu button: 48 × 48px on small phones for safety.

### Collapsing Strategy
- **App header** (the minimal header from **Placement rules for apps** — there is no site navigation in this grammar): signature + app title + tabs on wide screens; below 640px the tabs fold into one menu button and the signature may drop to the logomark.
- **Hero**: full-bleed photo at all breakpoints; text overlay reflows; hero h1 ramps 52 → 40 → 32px.
- **Notice/news grids**: 3-col → 2-col (834px) → 1-col (640px); image-led tiles maintain 16:9 crop across breakpoints.
- **Quick-link grid**: 6-col → 4-col (1024px) → 3-col (834px) → 2-col (640px).

### Image Behavior
- Hero photography uses responsive `srcset` with breakpoint-matched crops; mobile may use a tighter portrait crop.
- News/event thumbnails stay 16:9 across breakpoints; only scale changes.
- Lazy-loading default for below-fold imagery; hero loads eagerly.
- Decorative graphics (icons in quick-link cards) use SVG so they scale crisply at all densities.

## Print Rules

The rest of this document is a screen grammar. This chapter adds what printed and displayed pieces need: posters, banners (현수막·X배너), signs (안내 표시판) and event slides. Values marked *(est.)* are working defaults that have not been checked against a CIS manual or a printer; treat them as settings, not rules. Taken from the 행사 도우미 (UOU_Event_Helper) stage-4 design, 2026-11-17.

### Formats and units

| Piece | Typical size | Safe margin | Smallest text *(est.)* |
|---|---|---|---|
| Poster | A4 210×297mm, A3 297×420mm | per format | A4 8pt, A3 10pt |
| X배너 | 600×1800mm | 30mm; keep the four eyelet corners (about 60×60mm *(est.)*) empty | 36pt |
| 현수막 | e.g. 5000×900mm | 70mm (covers the 1–7cm cutting error printers quote) | 120pt |
| 안내 표시판 | A4 / A3 | per format | keyword A4 60pt, A3 85pt |
| Slides / screens | 16:9 1920×1080, 9:16 | per format | 24px |

- Size everything **relative to the piece**, not in absolute mm or pt: `u` = 1% of the short side. Type steps are `k × u` with k: hero 11, display 7, title 4.5, lead 3.2, body 2.4, caption 1.8, min 1.6 — and **the format's smallest text is the floor for every step**. This keeps a design intact when it is converted between formats (A4 ↔ A3 ↔ banner).
- Body line height 1.7 (never below 1.65), large type −0.03em tracking, weights 400/600/700 only, corner radius about 0.5u (no pills) — the screen rules carry over.
- **No gradients** in print either (same rule as screen).

### Color themes

Pick the background/text pair from these three only. Free combinations of the tokens fail contrast too often (e.g. #F2A900 on white 2.01:1, #004D2B on #58595B 1.43:1).

| Theme | Background | Text | Accent | Contrast |
|---|---|---|---|---|
| Light | `canvas` or `canvas-warm` | `ink` or `primary` | `primary` | ink 17.4 / 16.2, primary 6.63 / 6.18 |
| Green | `primary` | `on-dark` | `accent-yellow` (large type and decoration only) | white 6.63, yellow 3.30 |
| Deep green | `primary-deep` | `on-dark` | `accent-yellow` (large type and decoration only) | white 10.02, yellow 4.98 |

- Gray is never a background; yellow is never body text; `primary-light` is never a background for white text (4.25:1).
- Text needs 4.5:1 (large type 3:1).
- **Outdoor pieces** (posted outside campus): no red or black background — 울산광역시 옥외광고물 조례 제12조①3호. On-campus pieces are not bound by this.
- Print orders name DIC/CMYK colors, not hex (see **Green: screen vs. print**).

### Signatures on print

- Every promotional piece carries **one** signature, and **one form per piece** (학교 UI 페이지: "같은 매체에서는 같은 형태"). Wide pieces (현수막, 16:9, poster footer) use a horizontal form; tall pieces (X배너 top, 9:16, vertical signs) use a vertical form.
- Department pieces use the department signature from `UOU_CI/svg/applied/index.json`. Match the department name **exactly** after removing spaces and middle dots. Prefer 개편 후, then 개편 전; administrative offices exist only in 개편 전. If there is no match, use the school signature `uou-signature-uou-horizontal` / `-vertical` and flag it. Never auto-pick a partial match — a wrong department logo cannot be undone once printed.
- Do not use the `*-address` variants (they carry the `(052) 000-0000` placeholder).
- **Dark backgrounds:** only four files have official-style white versions (logomark-solid, logotype-ko, signature-uou-horizontal, signature-uou-vertical). Other signatures (기린형, 응용형) go on a **white box or strip** in their original colors. Do not make white versions by recoloring them yourself; the CIS manual's 1-color rules are unknown.
- Logo height at least 5% of the short side *(est.)*. Scale by height or width only, never both.

### QR codes

- Smallest side: A4 30mm, A3 35mm, X배너 100mm, 현수막 300mm, screens 30% of the short side and each module ≥ 6px.
- Keep a white quiet zone of at least 2 modules. A zero margin failed to scan in tests.
- Use http(s) links only, and shorten links over about 100 characters.

### Files for printers

- Hand over vector PDF (logos and text stay vector). PNG is for preview, not for print.
- Do **not** draw bleed, crop marks or eyelet holes in the file unless the printer asks; printers set these themselves. Print shops that need CMYK or outlined text convert at their end.

## Iteration Guide

1. Focus on ONE component at a time. Reference its YAML key directly (`{components.notice-card}`, `{components.section-band-dark}`, `{components.button-primary}`).
2. Variants of an existing component (`-active`, `-on-dark`, `-featured`, `-on-scroll`) live as separate entries in `components:`.
3. Use `{token.refs}` everywhere — never inline hex.
4. Document default and active/pressed/hover states only; transient micro-states (focus-visible, disabled with reduced opacity) follow standard a11y patterns.
5. Hero/section type stays 윤고딕 (YoonGothic) 700 with negative letter-spacing. Body stays 윤고딕 400 at 15px / 1.7. The boundary is unbreakable.
6. The single brand fill is UOU Green. UOU Yellow is reserved for badges/focus/events. UOU Gray is structural neutral. Don't introduce additional brand colors.
7. The page rhythm is **one deep-green band per page**. Two deep-green bands signal the spec is wrong.
8. When in doubt about emphasis, alternate **surface** (white → warm-cream → deep-green) before adding chrome. The color block IS the divider.

## Tools (`tools/`)

Python 3. Install once: `pip install fonttools brotli markdown`.

- **`tools/uou_fonts.py`** — writes `@font-face` CSS for 윤고딕 from `UOU_CI_font/`.
  - `python3 tools/uou_fonts.py page.html > fonts.css` embeds only the glyphs used (woff2, base64, usually about 120KB). Use this for files you send to others.
  - `python3 tools/uou_fonts.py --link <output folder> > fonts.css` links the local files instead, for viewing on the same PC.
- **`tools/uou_md2html.py`** — turns a Markdown document into one UOU-styled HTML page with a cover and table of contents.
  - `python3 tools/uou_md2html.py doc.md doc.html fonts.css "small heading" "tab title" [figs.py]`
  - `figs.py` (optional) replaces ASCII box drawings with HTML diagrams; see the docstring.

## Known Gaps

- **Spot color vs. screen hex.** UOU Green (DIC 643), UOU Gray (DIC 654), and UOU Yellow (DIC 207) are spot-color specifications. `#58595B` and `#F2A900` are screen renderings; `#006B3C` is a deliberately deeper screen green, not the DIC 643 rendering (`#00A663`). Print work names the DIC/CMYK values (**Green: screen vs. print**).
- **Site shell is intentionally not part of this grammar.** The official ulsan.ac.kr global navigation, signature lockup, language toggle, breadcrumb, and footer are operational website features governed by the university's CIS PDF manual and web team. If you need them for an official sub-site, source them from the UOU UI page; do not generate them from this document.
- **Symbol-mark construction** (Girin proportions, clear-space rules, minimum size, color variants in 1-color reverse) is governed by the official UOU CIS PDF manual. SVG assets live at `UOU_CI/svg/` for screen and print; the AI originals (`UOU_CI/ai/`, kept locally, not in this repository) remain the reference for production. The CIS PDF manual is not linked from the UI page and has not been obtained, so clear-space, minimum-size and 1-color rules here are app defaults.
- **윤고딕 (YoonGothic / YDYGO).** A commercial Yoon Design font. The license for UOU work was confirmed by the user (2026-11-17); the files stay on each PC in `UOU_CI_font/` and are not in this repository. The relation to "윤서체 우리고딕" named on the UI page is unconfirmed.
- **Form validation states** (error tints, success ticks, disabled inputs) are not surfaced on the public homepage; only the neutral search input is documented here. Sub-sites (admissions application, course registration via UWINS portal) likely have their own validated form library.
- **Sub-site systems** (의과대학, 산학협력단, 도서관, 입학처) inherit the colors and typography but each has its own information architecture and may layer additional components — those sub-systems are out of scope for this document.
- **Bilingual page variants** (English / Chinese / Vietnamese mirror sites) reuse the same color and typography tokens but may adjust line-height tokens for Latin-only text — not separately documented here.
- **Photographic hero art direction** — the rotation of campus photography (aerials, lab shots, student portraits, athletics) is a content asset stream managed editorially, not a design token. The component spec describes the surface; the imagery is editorial.
- **Animation/motion tokens** — page-load fades, scroll-reveal timings, and the hero-carousel auto-advance are platform-conventional Korean university web behaviors but aren't formalized as named motion tokens in this doc.
