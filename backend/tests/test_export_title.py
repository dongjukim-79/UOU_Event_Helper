"""내보내기 작업이 PDF 문서 제목(행사명 + 문서 종류)을 넘기는지(PDF 미리보기 탭 제목이 'pages.html'로 뜨던 문제).

파일은 만들지 않는다 — EXPORT_FN을 가짜로 바꿔 넘어온 ExportOptions.title만 본다. 값은 지어낸 것이다.
"""
from __future__ import annotations

from app.exporter import ExportedFile, ExportResult
from app.pipeline import export as export_mod

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING


async def test_export_job_passes_doc_title(env, monkeypatch):
    calls = []

    def fake(markdown, out_dir, opts, **kw):
        calls.append(opts)
        out_dir.mkdir(parents=True, exist_ok=True)
        p = out_dir / f"{opts.stem}.hwpx"
        p.write_text("가짜", encoding="utf-8")
        return ExportResult(files=[ExportedFile("hwpx", "main", p)], kordoc_version="0-test")

    monkeypatch.setattr(export_mod, "EXPORT_FN", fake)
    eid = await env.create_event(SHARING)
    await env.run(eid, "plan")
    r = await env.client.post(f"/api/events/{eid}/docs/plan/export", json={"formats": ["hwpx"]})
    done = await env.wait(r.json()["id"])
    assert done["state"] == "done", done
    assert calls and calls[0].title == "2026 가상 연구성과 공유회 계획서(안)"
