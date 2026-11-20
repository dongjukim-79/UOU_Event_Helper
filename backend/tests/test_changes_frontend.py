"""바뀜 항목의 프런트 쪽(docs/changes-design.md 2·5장, 프런트 단계).

프런트에는 시험 도구가 없어 두 가지로 본다.
1. 순수 계산(frontend/src/components/changeLogic.ts — 카드 문구 잇기·띠 단추 고르기)을 node 타입 지우기로 돌린다
   (frontend/tests/changes.test.mjs). node가 없거나 22.6보다 옛 판이면 건너뛴다.
2. 원본 대조: 카드·띠가 항목 문구를 그대로 그리고(다시 감싸지 않음), 옛 바뀜 필드·문구 끝말 판정이 남지 않았는가.
   백엔드 화면 모델에서도 옛 필드가 빠졌는가.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app import contracts as c
from app.notice import models as nm

ROOT = Path(__file__).resolve().parents[2]
FRONT = ROOT / "frontend"
SRC = FRONT / "src"
API_TS = (SRC / "api.ts").read_text(encoding="utf-8")

CARDS = ["pages/EventPage.tsx", "pages/stage3/ModuleCard.tsx", "pages/stage4/PromoModuleCard.tsx",
         "pages/stage5/AttendeeModuleCard.tsx"]
BANDS = ["pages/DocPage.tsx", "pages/stage7/ReportDocTab.tsx", "pages/stage3/NoticePage.tsx",
         "pages/stage3/PrintPage.tsx", "pages/stage3/SeatingPage.tsx",
         "pages/stage4/PosterPage.tsx", "pages/stage4/BannerPage.tsx", "pages/stage4/SignagePage.tsx",
         "pages/stage4/SlidesPage.tsx", "pages/stage5/PageFrame.tsx"]
OLD_NAMES = ["stale_labels", "stale_fields", "stale_artifacts", "export_stale", "bundle_changed",
             "EXPORT_STALE_SUFFIX", "plateMarks", "PromoStale", "PromoStaleBox", "PageStaleBox", "s5-stale"]
OLD_PHRASES = ["바뀜 — 페이지 다시 올리기"]       # 지운 PageStaleBox의 띠 문구(안내 문장에 남으면 띠와 낱말이 어긋난다)


def _slides_view():
    from app.promo.slides import SlidesView
    return SlidesView


def _node() -> str | None:
    node = shutil.which("node")
    if not node:
        return None
    try:
        out = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.match(r"v(\d+)\.(\d+)", out)
    if not m or (int(m[1]), int(m[2])) < (22, 6):
        return None
    return node


def _src(rel: str) -> str:
    return (SRC / rel).read_text(encoding="utf-8")


def test_change_logic_node_tests():
    node = _node()
    if node is None:
        pytest.skip("node 22.6 이상이 없어 프런트 순수 계산 시험을 건너뜁니다")
    proc = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--test", str(FRONT / "tests" / "changes.test.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert re.search(r"^# fail 0$", proc.stdout, re.M), proc.stdout[-2000:]


def test_no_old_change_fields_left_in_frontend():
    hits = []
    for path in SRC.rglob("*.ts*"):
        text = path.read_text(encoding="utf-8")
        hits += [f"{path.relative_to(SRC)}: {name}" for name in OLD_NAMES if re.search(rf"\b{name}\b", text)]
    assert hits == []


def test_no_old_band_phrases_left_in_frontend():
    hits = [f"{p.relative_to(SRC)}: {ph}" for p in SRC.rglob("*.ts*") for ph in OLD_PHRASES
            if ph in p.read_text(encoding="utf-8")]
    assert hits == []
    assert "&lsquo;올린 페이지 바뀜(…)&rsquo;" in _src("pages/stage5/RecruitPage.tsx")   # 안내 문장 = 띠 문구


def test_page_frame_band_blocks_republish_like_promo_screens():
    """참석자 띠 [다시 올리기]도 저장 안 한 고침·공개 관문 오류면 막는다(홍보물 띠와 같은 '막음' 규칙, 11-2)."""
    text = _src("pages/stage5/PageFrame.tsx")
    assert re.search(r"<ChangeBand\b.{0,400}?blocked=\{\{\s*republish:", text, re.S)
    assert "view.publish_gate" in text and "dirty" in text
    for rel, expr in (("pages/stage5/RecruitPage.tsx", "dirty={form.dirty}"),
                      ("pages/stage5/EsignPage.tsx", "dirty={editor.dirty}"),
                      ("pages/stage5/SurveyPage.tsx", "dirty={editor.dirty}")):
        assert expr in _src(rel), rel
    m = re.search(r"export interface AttendeePageView\b[^{]*\{(.*?)\n\}", API_TS, re.S)
    assert m and re.search(r"^\s+publish_gate: string \| null", m.group(1), re.M)
    assert "publish_gate" in c.AttendeePageView.model_fields


def test_poster_format_badge_uses_backend_format_source():
    """판형 카드 '이전 출력' 배지 = 띠 '내보낸 파일 오래됨(판형)'과 같은 값(PromoView.format_sources, 덮어쓰기 포함)."""
    text = _src("pages/stage4/PosterFormats.tsx")
    assert "v.format_sources" in text
    m = re.search(r"export interface PromoView\b[^{]*\{(.*?)\n\}", API_TS, re.S)
    assert m and re.search(r"^\s+format_sources: Record<string, string>", m.group(1), re.M)
    assert "format_sources" in c.PromoView.model_fields


def test_event_page_uses_shown_rule():
    text = _src("pages/EventPage.tsx")
    assert "shownOnEvent(" in text


@pytest.mark.parametrize("rel", CARDS)
def test_cards_draw_item_text_as_is(rel):
    text = _src(rel)
    assert "cardText(" in text, rel
    assert "기본정보 바뀜(" not in text, rel          # 카드가 문구를 다시 감싸지 않는다


def test_stage3_card_does_not_append_screen_stale():
    text = _src("pages/stage3/ModuleCard.tsx")
    assert "sum?.stale" not in text and "p.stale" not in text


@pytest.mark.parametrize("rel", ["pages/stage4/PromoModuleCard.tsx", "pages/stage5/AttendeeModuleCard.tsx"])
def test_promo_attendee_cards_use_only_card_text(rel):
    # 화면 응답 자체 판정을 먼저 쓰던 길이 없다 — 카드는 산출물 목록의 바뀜 항목만 그린다(11장)
    text = _src(rel)
    assert re.search(r"cardText\(artifacts\.map\(\(a\) => a\.changes\)\)", text), rel
    assert not re.search(r"\b(sum|view|v|b)\??\.stale\b", text), rel
    assert not re.search(r"^\s+stale:", text, re.M), rel


@pytest.mark.parametrize("rel", BANDS)
def test_screens_use_one_change_band(rel):
    text = _src(rel)
    assert "<ChangeBand" in text, rel
    assert "바뀐 것:" not in text, rel               # 화면마다 따로 짓던 띠 문장이 없다


def test_change_band_reports_missing_handlers_in_dev():
    text = _src("components/ChangeBand.tsx")
    assert "export function ChangeBand" in text
    assert "console.error" in text and "import.meta.env.DEV" in text
    assert "bandButtons(" in text


def test_api_ts_change_fields_are_required():
    for name in ("ArtifactView", "DocView", "PrintView", "PromoView", "AttendeePageView"):
        m = re.search(rf"export interface {name}\b[^{{]*\{{(.*?)\n\}}", API_TS, re.S)
        assert m, name
        assert re.search(r"^\s+changes: Changes\b", m.group(1), re.M), name
    assert "roster_changed: boolean // changes" not in API_TS
    for name in ("PromoView", "AttendeePageView"):
        m = re.search(rf"export interface {name}\b[^{{]*\{{(.*?)\n\}}", API_TS, re.S)
        assert not re.search(r"^\s+stale:", m.group(1), re.M), name
    assert re.search(r"export type Remedy = [^\n]*'republish'", API_TS)


@pytest.mark.parametrize("model,old", [
    (c.ArtifactView, {"stale_fields", "stale_labels", "export_stale", "stale_artifacts", "bundle_changed"}),
    (c.DocView, {"stale_labels"}),
    (c.PrintView, {"stale"}),
    (nm.NoticeExportSummary, {"roster_changed"}),
    (c.PromoView, {"stale"}),
    (_slides_view(), {"stale"}),
    (c.AttendeePageView, {"stale"}),
])
def test_backend_views_drop_old_change_fields(model, old):
    assert old.isdisjoint(model.model_fields), sorted(old & set(model.model_fields))
    assert "changes" in model.model_fields or "change" in model.model_fields


def test_backend_drops_promo_stale_and_interim():
    assert not hasattr(c, "PromoStale")
    assert not (ROOT / "backend" / "app" / "changes" / "_interim.py").exists()
    from app.docs.stale import StaleInfo
    assert not hasattr(StaleInfo, "labels")
