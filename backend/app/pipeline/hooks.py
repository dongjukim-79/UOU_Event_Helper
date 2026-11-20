"""단위 사이 훅 연결(통합 단계). create_app이 부른다.

| 훅 | 무엇 |
|---|---|
| ds.BUNDLE_OPTIONS | 행사 → 그 행사 양식 묶음 options (사용자 저장 검사도 생성과 같은 규칙) |
| ds.EXTRA_DATES | (행사, 폴더, 모듈) → 일정표에서 사용자가 옮긴 날짜(근거 날짜). 7단계 모듈 전용 날짜(만족도 마감 등)는 ds가 pipeline.ext.EXTRA_DATES에서 더한다 |
| ds.EXTRA_PEOPLE·EXTRA_AMOUNTS | 등록하지 않는다(None) — ds가 pipeline.ext 표(모듈 전용 패키지 등록)를 직접 본다. 앱 없이 부르는 시험·견본도 같은 값 |
| changes.doc.BUNDLE_HASHER, app.state.bundle_sha | 묶음 id → 지금 묶음 해시(없는 묶음은 내장 묶음, 생성 때와 같은 규칙) |
| changes.doc.BLOCK_HASHERS[모듈] | (행사, 폴더) → 고정 블록 표식별 지금 원천 값 해시('고정 블록 바뀜') |
| changes.promo.SETTINGS | () → 지금 설정(현수막 품목 원고 'text' 판정 — 글꼴 등) |
| changes.pages.PAGE_SETTINGS | () → 지금 참석자 페이지 설정(올린 본문의 google_contact·rate_per_min) |
| stale.VENUE_DEADLINE | (행사, 폴더) → 장소 신청 기한(설정의 추가 공휴일·묶음 장소 규칙까지 생성 때와 같은 계산) |
| app.state.doc_job_lookup | (행사 id, 모듈 id) → 진행 중 작업(DocView.running_job) |

모듈 수준 훅(ds·stale·changes.doc)은 프로세스에 하나라 마지막으로 만든 앱의 설정 폴더를 쓴다(앱은 하나만 뜬다).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI

from app import settings as settings_mod
from app.blocks.fill import safe_content, sha256
from app.bundles import BundleStore
from app.changes import doc as changes_doc
from app.changes import pages as changes_pages
from app.changes import promo as changes_promo
from app.docs import stale as doc_stale
from app.docs import store as ds
from app.events.schema import Event
from app.jobs.api import manager_for
from app.pipeline.context import build_context, manual_dates, read_schedule_file
from app.pipeline.generate import venue_lines

DOC_MODULES = ("plan", "budget_table", "coop_letter", "venue", "scenario", "press",
               "notice",   # 3단계 안내 문안 — 사실 줄·문의처·보내는 사람 블록(app.notice.blocks)
               "report")   # 7단계 결과보고(P-10) — 상세·1장 요약의 블록을 함께(사실 묶음 report_facts로 다시 만든다)


def _settings(cfg: Path):
    try:
        return settings_mod.load(cfg)
    except settings_mod.SettingsError:
        from app.contracts import Settings
        return Settings()


def bundle_resolver(cfg: Path):
    def resolve(bundle_id: str | None):
        s = _settings(cfg)
        return BundleStore(cfg, node_path=s.exporter.node_path).resolve(bundle_id)
    return resolve


def block_hasher(cfg: Path, module_id: str):
    """지금 원천 값으로 블록을 다시 만들어 끼울 때와 같은 방식으로 해시한다(fill.sha256(safe_content))."""
    def hasher(event: Event, folder: Path) -> dict[str, str]:
        ctx = build_context(event, folder, _settings(cfg), cfg, module_id, strict_inputs=False)
        kw = {}
        if module_id == "venue":
            purpose, content = venue_lines(ds.read_part(folder, "venue").text)
            kw = {"venue_purpose": purpose, "venue_content": content}
        built = ctx.blocks(**kw)
        return {k: sha256(safe_content(v)) for k, v in built.blocks.items()}
    return hasher


def venue_deadline(cfg: Path):
    """장소 확보 화면 기한 주의용 기한 — 생성 때(venue_extra)와 같은 venue_rule 계산."""
    from app.blocks.venue_rules import venue_rule

    def deadline(event: Event, folder: Path):
        ctx = build_context(event, folder, _settings(cfg), cfg, "venue", strict_inputs=False)
        return venue_rule(event, ctx.inputs, ctx.options.venue_rules_extra, ctx.holiday_set).deadline  # type: ignore[arg-type]
    return deadline


def extra_dates(event: Event, folder: Path, module_id: str):
    return manual_dates(read_schedule_file(folder))


def install(app: FastAPI) -> None:
    cfg = Path(app.state.config_dir)
    resolve = bundle_resolver(cfg)
    ds.BUNDLE_OPTIONS = lambda event: resolve(event.template_bundle).options
    ds.EXTRA_DATES = extra_dates

    def bundle_sha(bundle_id: str | None) -> str | None:
        try:
            return resolve(bundle_id).sha256
        except Exception:   # noqa: BLE001 — 묶음을 못 읽으면 '바뀜' 판정을 건너뛴다
            return None

    changes_doc.BUNDLE_HASHER = bundle_sha
    app.state.bundle_sha = bundle_sha
    for mid in DOC_MODULES:
        changes_doc.BLOCK_HASHERS[mid] = block_hasher(cfg, mid)
    doc_stale.VENUE_DEADLINE = venue_deadline(cfg)
    changes_promo.SETTINGS = lambda: _settings(cfg)
    changes_pages.PAGE_SETTINGS = lambda: _settings(cfg).attendee_pages
    app.state.doc_job_lookup = lambda event_id, module_id: manager_for(app).running(event_id, module_id)
