"""문서 내보내기 작업(docs/stage2-design.md 5-1, 7-2) — 현재본 → HWPX·PDF·전자결재 본문 평문·붙임 1.

파일은 F 단위(export_document, 동기)가 만들고, 여기서는 묶음(G)의 견본·official·options를 넘기고
meta.exports에 기록한다(ds.record_export). 상태는 queued → exporting → done.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

from app.contracts import ExportRecord, ExportRequest
from app.docs import store as ds
from app.exporter import ExportOptions, export_document, leftover_markers, to_export_records
from app.jobs import JobContext
from app.pipeline.context import DocContext
from app.pipeline.generate import PipelineError

# 시험이 바꿔 끼울 수 있게 모듈 속성으로 둔다(Node·Chromium 없이 작업 흐름만 시험)
EXPORT_FN: Callable = export_document


@dataclass
class ExportPrepared:
    ctx: DocContext
    request: ExportRequest


def version_no(meta: ds.DocMeta | None) -> int:
    """파일 이름의 판 번호 = 생성본 수(AI 생성본 + 코드가 만든 예산표 생성본, 없으면 1)."""
    if meta is None:
        return 1
    return max(1, sum(1 for g in meta.generations if g.kind in ("ai", "code")))


# 1장 요약 PDF 쪽수 경고(7단계 3-1-8). 생성 단계에서는 잴 수 없어 내보낸 뒤 kordoc 쪽별 SVG 장수로 잰다
SUMMARY_PAGE_LIMIT = 1


def export_parts(ctx: DocContext) -> list[str]:
    """내보낼 원고 part(있는 것만, 차례대로). 1~6단계 문서는 main. 7단계 결과보고는 main·summary 가운데 원고가 있는 것."""
    mid = ctx.module_id
    if mid not in ds.AI_PARTS:
        return [ds.MAIN]
    return [p for p in ds.ai_parts(mid) if ds.current_sha(ctx.folder, mid, p) is not None]


def _image_dir(ctx: DocContext):
    """원고 그림을 찾을 폴더. 결과보고만(행사 폴더 최상위 photos/, 있을 때)."""
    if ctx.module_id != "report":
        return None
    from app.privacy import photos_dir
    d = photos_dir(ctx.folder)
    return d if d.is_dir() else None


def prepare_export(ctx: DocContext, request: ExportRequest) -> ExportPrepared:
    parts = export_parts(ctx)
    texts = [ds.read_part(ctx.folder, ctx.module_id, p) for p in parts]
    if not texts or any(d.sha256 is None for d in texts):
        raise PipelineError("내보낼 원고가 없습니다 — 먼저 문서를 만들거나 저장하세요", code="exporter")
    left = list(dict.fromkeys(m for d in texts for m in leftover_markers(d.text)))
    if left:
        raise PipelineError("채워지지 않은 고정 블록 표식이 남아 있어 내보낼 수 없습니다: " + ", ".join(left)
                            + " — [표 다시 채우기]를 하거나 원고에서 지우세요", code="exporter", detail=left)
    if ctx.module_id == "report":
        _report_gate(ctx, request, parts, texts)
    return ExportPrepared(ctx=ctx, request=request)


def _report_gate(ctx: DocContext, request: ExportRequest, parts: list[str], texts) -> None:
    """결과보고 내보내기 문(7단계 S2·S5): 이름 사전 일치 '오류'가 있으면 막고, 얼굴이 식별되는 사진이 들어가면
    사람이 확인 창에서 확인(request.confirmed에 'identifiable_photos')해야 낸다."""
    from app.report.checks import report_findings
    checked = list(zip(parts, texts))
    # 같은 내보내기가 기안 본문 평문(approval_body)도 함께 낸다 — 사람이 고쳐 저장한 기안 본문도 같은 문으로 본다
    if ctx.module_id in ds.PART_MODULES.get("approval_body", set()) and "approval_body" not in parts:
        ab = ds.read_part(ctx.folder, ctx.module_id, "approval_body")
        if ab.sha256 is not None:
            checked.append(("approval_body", ab))
    for part, d in checked:
        if any(f.kind == "이름" for f in report_findings(ctx.event, ctx.folder, part, d.text, ctx.inputs)):
            raise PipelineError("결과보고에 명단·이름 사전의 사람 이름이 있어 내보낼 수 없습니다 — 직위·역할로 고친 뒤 "
                                "내보내세요(이름이 남으면 개인정보 삭제 때 내보낸 파일이 지워집니다)", code="exporter")
    photos = [p for p in getattr(ctx.inputs, "photos", []) if p.use_in_report and p.identifiable]
    if photos and "identifiable_photos" not in request.confirmed:
        raise PipelineError(f"얼굴이 식별되는 사진 {len(photos)}장이 제출본에 들어갑니다 — 확인한 뒤 다시 내보내세요",
                            code="confirm", status=409, detail={"identifiable_photos": len(photos)})


def _export_sync(prep: ExportPrepared) -> list[ExportRecord]:
    ctx = prep.ctx
    mid = ctx.module_id
    parts = export_parts(ctx)
    if not parts:
        raise PipelineError("내보낼 원고가 없습니다", code="exporter")
    approval = None
    approval_sha = None
    if mid in ds.PART_MODULES.get("approval_body", set()):
        ab = ds.read_part(ctx.folder, mid, "approval_body")
        if ab.sha256 is not None:
            approval, approval_sha = ab.text, ab.sha256
    meta = ds.read_meta(ctx.folder, mid)
    out_dir = ds.exports_dir(ctx.folder, mid)
    fixed: list[ExportRecord] = []
    for i, part in enumerate(parts):
        disk = ds.read_part(ctx.folder, mid, part)
        if disk.sha256 is None:
            raise PipelineError("내보낼 원고가 없습니다", code="exporter")
        stem = f"{mid}_{version_no(meta)}" + ("" if part == ds.MAIN else f"_{part}")
        title = f"{ctx.event.title} {ctx.module.name}" + ("(요약)" if part == "summary" else "")
        opts = ExportOptions(
            module_id=mid, stem=stem, doc_kind=ctx.module.doc_kind,
            formats=list(prep.request.formats), template=ctx.bundle.template_path(mid),
            official=ctx.bundle.official(), total_row=ctx.options.total_row, font=ctx.options.font_fallback,
            approval_body=approval if i == 0 else None,   # 기안 본문 평문은 한 번만
            title=title,   # PDF 문서 제목(미리보기 탭 제목)
            # 7단계 결과보고 현장 사진: 원고의 ![…](ph_….jpg)를 행사 폴더 photos/에서 찾는다(P-1)
            image_dir=_image_dir(ctx),
        )
        result = EXPORT_FN(disk.text, out_dir, opts, node_path=ctx.settings.exporter.node_path)
        records = to_export_records(result, from_sha256=disk.sha256, bundle_id=ctx.bundle.id,
                                    bundle_sha256=ctx.bundle.sha256, relative_to=out_dir)
        for r in records:
            if r.role == "approval_body" and approval_sha is not None:
                r = r.model_copy(update={"from_sha256": approval_sha})
            if part != ds.MAIN:
                if r.role != "main":
                    if r.role != "approval_body":
                        continue          # 요약 원고의 붙임은 따로 기록하지 않는다(main 붙임과 겹침)
                else:
                    r = r.model_copy(update={"role": part})
                    if part == "summary" and r.pages is not None and r.pages > SUMMARY_PAGE_LIMIT:
                        r = r.model_copy(update={"warnings": [
                            *r.warnings, f"1장 요약이 {r.pages}쪽입니다 — 1쪽이 되게 줄이세요(요약 쪽수)"]})
            if ctx.bundle.fallback_message:
                r = r.model_copy(update={"warnings": [*r.warnings, ctx.bundle.fallback_message]})
            ds.record_export(ctx.event, ctx.folder, mid, r)
            fixed.append(r)
    return fixed


async def run_export(prep: ExportPrepared, job: JobContext) -> list[ExportRecord]:
    job.set_state("exporting", "HWPX·PDF 만드는 중")
    return await asyncio.to_thread(_export_sync, prep)
