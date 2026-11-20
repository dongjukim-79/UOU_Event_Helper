"""4단계 렌더 엔진 — 브라우저를 따로 띄우는 시험(빈 PNG 재현·글꼴별 렌더·취소·스레드).

test_promo_render.py는 모듈 하나에 브라우저 하나를 띄워 둔다. 동기 Playwright가 살아 있는 스레드에서는 다른
동기 Playwright·asyncio 시험을 돌릴 수 없어서, 렌더러를 시험마다 새로 띄우는 것은 이 파일에 모았다.
"""
from __future__ import annotations

import asyncio
import threading
import time

import pytest

from app.contracts import PROMO_FORMATS, Settings
from app.promo import render as R
from tests.test_promo_render import (  # noqa: F401 — 같은 표본·글꼴 준비를 쓴다
    BANNER, FX, _bands_painted, fill, logo_files, normal_doc,
)
from tests.test_promo_render import font as font  # noqa: E402,F401 — 글꼴 준비 fixture


def _banner_blank_doc() -> R.PromoDoc:
    return R.PromoDoc(content=fill((FX / "banner_blank.html").read_text(encoding="utf-8")), module="banner",
                      files=logo_files())


class _FlakyRenderer(R.Renderer):
    """Chrome 157이 3,620만 화소에서 아래 절반을 비우는 결과(4-4 실측)를 재현: 큰 dsf에서는 아래 49%를 흰색으로."""
    mode = "blank"

    def screenshot(self, doc, fmt, font, dsf, **kw):
        if dsf >= 0.7:
            if self.mode == "error":
                raise RuntimeError("Page.screenshot: Protocol error (Page.captureScreenshot): Unable to capture screenshot")
            doc = R.PromoDoc(content=doc.content + '<style>main::after{content:"";position:absolute;left:0;right:0;'
                                                   'bottom:0;height:49%;background:#fff}</style>',
                             module=doc.module, files=doc.files)
        return super().screenshot(doc, fmt, font, dsf, **kw)


@pytest.mark.parametrize("mode", ["blank", "error"])
def test_png_blank_detect_and_retry(font, tmp_path, mode):
    with _FlakyRenderer(settings=Settings()) as r:
        r.mode = mode
        res = r.png(_banner_blank_doc(), BANNER, font, tmp_path / "b.png", dsf=0.75, max_pixels=10 ** 9)
        assert res.retries == 1 and not res.blank and res.dsf == pytest.approx(0.525, abs=1e-3)
        _bands_painted(r, res.path.read_bytes())


def test_png_blank_to_the_end_falls_back_to_sample(font, tmp_path):
    class Always(_FlakyRenderer):
        def screenshot(self, doc, fmt, font, dsf, **kw):
            if dsf > 0.06:
                doc = R.PromoDoc(content=doc.content + '<style>main::after{content:"";position:absolute;left:0;'
                                                       'right:0;bottom:0;height:49%;background:#fff}</style>',
                                 module=doc.module, files=doc.files)
            return R.Renderer.screenshot(self, doc, fmt, font, dsf, **kw)
    with Always(settings=Settings()) as r:
        res = r.png(_banner_blank_doc(), BANNER, font, tmp_path / "b.png", dsf=0.75, max_pixels=10 ** 9)
        assert res.blank and res.retries == 2 and res.width <= 1000


def test_per_font_results_are_separate(font, tmp_path):
    from app.printing import fonts as pf
    try:
        other = R.RenderFont.of(pf.resolve(Settings(), include_brand=False))
    except Exception as e:   # noqa: BLE001
        pytest.skip(f"두 번째 글꼴 없음: {e}")
    if other.sha256 == font.sha256:
        pytest.skip("윤고딕이 없어 글꼴이 하나뿐")
    jobs = [R.RenderJob(doc=normal_doc(), fmt=PROMO_FORMATS["a4_p"], font=f, outputs=()) for f in (font, other)]
    res = R.render_formats(jobs, tmp_path, settings=Settings())
    assert [r.result.font_sha256 for r in res] == [font.sha256, other.sha256]
    assert set(res[0].result.fonts) != set(res[1].result.fonts)


# ---- 취소 -------------------------------------------------------------------------------------------

def test_cancel_flag_stops_between_formats(font, tmp_path):
    cancel = threading.Event()
    done = []
    jobs = [R.RenderJob(doc=normal_doc(), fmt=PROMO_FORMATS[k], font=font, outputs=()) for k in ("a4_p", "a3_p", "a4_l")]

    def on_done(job, fr):
        done.append(job.fmt.id)
        cancel.set()
    with pytest.raises(R.RenderCancelled):
        R.render_formats(jobs, tmp_path, cancel=cancel, settings=Settings(), on_done=on_done)
    assert done == ["a4_p"]


async def test_run_cancellable_waits_for_thread_before_reraising(font, tmp_path):
    cancel = threading.Event()
    state = {"thread_done": False, "stopped_at": None}
    jobs = [R.RenderJob(doc=normal_doc(), fmt=PROMO_FORMATS[k], font=font, outputs=("pdf",))
            for k in ("a4_p", "a3_p", "a4_l", "a3_l", "w16x9", "t9x16")]

    def work():
        try:
            return R.render_formats(jobs, tmp_path, cancel=cancel, settings=Settings())
        finally:
            state["thread_done"] = True
            state["stopped_at"] = time.perf_counter()

    task = asyncio.create_task(R.run_cancellable(work, cancel=cancel))
    await asyncio.sleep(1.5)
    assert not task.done()
    t0 = time.perf_counter()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done() or state["thread_done"]          # 스레드보다 먼저 끝나지 않는다
    with pytest.raises(asyncio.CancelledError):
        await task
    assert state["thread_done"] and cancel.is_set()
    assert state["stopped_at"] - t0 < 5                     # 판형 하나 렌더 시간 안에 멈춤


async def test_run_cancellable_plain_result():
    cancel = threading.Event()
    assert await R.run_cancellable(lambda x: x * 2, 21, cancel=cancel) == 42
    assert not cancel.is_set()
