"""생성·다시 채우기·내보내기가 함께 쓰는 입력 묶음(docs/stage2-design.md 2-1).

한 번 읽어 두는 것: 행사(event.json), 문서별 입력(inputs.json), 읽는 다른 문서의 입력(reads_inputs),
이름(private/names.json — AI에게 보내지 않는다), 양식 묶음, 일정(D-day 업무), 공휴일, 사용자가 옮긴 날짜.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.blocks import BlockContext, build_blocks
from app.blocks.generators import BuiltBlocks, doc_task_title, pick_milestones
from app.bundles import BundleStore, ResolvedBundle
from app.contracts import (OfficialHead, PlannedTask, PrivateNames, RosterFile, ScheduleFile, Settings,
                           VenueInputs)
from app.docs import store as ds
from app.events.schema import Event
from app.events.store import SCHEDULE_FILE, EventStore
from app.importer.references import ReferenceText, for_prompt as references_for_prompt
from app.modules import registry
from app.modules.manifest import ModuleManifest
from app.pipeline import ext
from app.prompting import select_sections
from app.prompting.skeleton import SKELETON_MODULES, default_skeleton
from app.prompting.template import select_sections as pick_sections
from app.prompting.values import STYLE_KEYS
from app.roster.store import read_optional as read_roster
from app.schedule.holidays import holidays
from app.schedule.planner import plan as plan_schedule


def prompt_key(module_id: str, part: str = ds.MAIN) -> str:
    """지침·골격 열쇠(7단계 P-10). main은 모듈 id, main 밖 AI part는 '<모듈>_<part>'(결과보고 요약 'report_summary').

    지침 파일 prompts/<열쇠>/{writer,review,revise,skeleton}.md, prompting.STAGES[열쇠], STYLE_KEYS[열쇠],
    양식 묶음 골격 덮어쓰기 skeleton/<열쇠>.md, blocks.fill.REQUIRED_BLOCKS[열쇠]가 이 열쇠를 쓴다.
    지침 값·구획 키·검사는 모듈 id + part로 고른다(build_values(part=)·select_sections(part=)·sub_checks[part])."""
    return module_id if part == ds.MAIN else f"{module_id}_{part}"


@dataclass
class DocContext:
    event: Event
    folder: Path
    module: ModuleManifest
    settings: Settings
    bundle: ResolvedBundle
    inputs: BaseModel | None
    related: dict[str, dict]
    names: PrivateNames
    tasks: list[PlannedTask]
    holiday_set: set[date]
    manual_dates: list[date] = field(default_factory=list)
    today: date | None = None
    # 검사만 읽는 다른 문서 inputs(ds.CHECK_READS_INPUTS, 보도자료 ← 계획서 시상 내역). 지침·이름 후보에는 안 쓴다
    check_related: dict[str, dict] = field(default_factory=dict)
    # 3단계 참석자 명단(private/roster/roster.json). 이름 사전(names.mask_names)에 이름을 넣는다. 없으면 None
    roster: RosterFile | None = None
    # 7단계(P-10, 질문 16): 결과보고 사실 묶음(contracts.ReportFacts — app.report가 pipeline.ext.FACTS에 등록한
    # 함수가 앞 단계 산출물 메타만 읽어 만든다). 지침 값(build_values)과 블록(BlockContext)이 같은 값을 쓴다
    report_facts: object | None = None
    # 새 행사 가져오기(docs/event-import-design.md 4-2): 행사 폴더 references/의 참고 글(초안·재작성 요청에만 붙인다)
    references: list[ReferenceText] = field(default_factory=list)

    @property
    def module_id(self) -> str:
        return self.module.id

    @property
    def options(self):
        return self.bundle.options

    # ---- 지침 쪽 ----------------------------------------------------------------

    def sections(self, part: str = ds.MAIN) -> set[str]:
        """골격·지침 조건부 구획 키(문체 키 포함). 7단계: part별(결과보고 요약은 prompt_key 'report_summary')."""
        key = prompt_key(self.module_id, part)
        if (key not in SKELETON_MODULES and self.module_id != "budget_table"
                and ext.lookup(ext.SECTIONS, self.module_id) is None):
            return set()
        keys = select_sections(self.module_id, self.event, self.inputs, options=self.options,
                               related_inputs=self.related, part=part, facts=self.report_facts)
        return keys | set(STYLE_KEYS.get(key, ()))

    def skeleton_override(self, part: str = ds.MAIN) -> str | None:
        key = prompt_key(self.module_id, part)
        return self.bundle.skeleton(key) if key in SKELETON_MODULES else None

    def chosen_skeleton(self, part: str = ds.MAIN) -> str:
        """구획을 고른 골격(묶음 덮어쓰기가 있으면 그것). 빠진 표식을 끼울 자리를 여기서 찾는다."""
        raw = self.skeleton_override(part) or default_skeleton(prompt_key(self.module_id, part))
        return pick_sections(raw, self.sections(part))

    def milestones(self) -> list[tuple[date, str, str]]:
        """계획서 행정사항(추진 일정)에 넣을 D-day 마일스톤 3~5개 — (날짜, 할 일, 업무 상태).

        상태가 '완료'면 지침 값에 ' (완료)'가 붙고, 지난 날짜의 미완료 일정은 build_values(today=)가 뺀다.
        """
        return [(t.due, doc_task_title(t), t.status)
                for t in pick_milestones(self.tasks, self.event.start_date)]

    # ---- 고정 블록 쪽 -------------------------------------------------------------

    def venue_inputs(self) -> VenueInputs | None:
        if "venue" not in self.module.reads_inputs:
            return None
        raw = self.related.get("venue")
        return VenueInputs.model_validate(raw or {})

    def official(self) -> OfficialHead:
        return self.bundle.official() or OfficialHead()

    def block_context(self, *, venue_purpose: str = "", venue_content: str = "") -> BlockContext:
        venue_done = False
        if self.module_id == "coop_letter":
            try:
                venue_done = ds.current_sha(self.folder, "venue") is not None
            except ds.DocNotFound:
                venue_done = False
        return BlockContext(
            event=self.event, module_id=self.module_id, inputs=self.inputs, options=self.options,
            profile=self.settings.profile, guest_names=dict(self.names.guests), mc_name=self.names.mc,
            venue_inputs=self.venue_inputs(), venue_letter_done=venue_done, tasks=list(self.tasks),
            holiday_set=self.holiday_set, venue_purpose=venue_purpose, venue_content=venue_content,
            official_to_default=self.official().to_default, report_facts=self.report_facts,
        )

    def blocks(self, **kw) -> BuiltBlocks:
        return build_blocks(self.block_context(**kw))


def manual_dates(sf) -> list[date]:
    return sorted({st.manual_date for st in sf.tasks.values() if st.manual_date is not None})


def read_schedule_file(folder: Path) -> ScheduleFile:
    """행사 폴더의 schedule.json(없으면 빈 것). 깨졌으면 ValueError."""
    path = Path(folder) / SCHEDULE_FILE
    if not path.is_file():
        return ScheduleFile()
    try:
        return ScheduleFile.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, UnicodeDecodeError) as e:
        raise ValueError("schedule.json을 읽을 수 없습니다. 파일이 손상되었는지 확인해 주세요") from e


def build_context(event: Event, folder: Path, settings: Settings, config_dir: Path, module_id: str, *,
                  sf: ScheduleFile | None = None, today: date | None = None,
                  bundle_id: str | None = None, strict_inputs: bool = True) -> DocContext:
    module = ds.doc_module(module_id)
    folder = Path(folder)
    bundle = BundleStore(config_dir, node_path=settings.exporter.node_path).resolve(
        bundle_id or event.template_bundle)
    inputs = ds.read_inputs(folder, module_id, strict=strict_inputs)
    related = {mid: ds.inputs_dict(folder, mid) for mid in module.reads_inputs if registry.get(mid)}
    names = ds.read_names(folder)
    roster = read_roster(folder)   # 깨졌으면 ValueError — 명단을 고친 뒤 만든다(명단 연결 값·검사 문구 지우기에 쓴다)
    hs = holidays(settings.holidays_extra)
    sf = sf if sf is not None else read_schedule_file(folder)
    view = plan_schedule(event, sf, today or event.start_date, hs)
    facts_fn = ext.lookup(ext.FACTS, module_id)
    facts = facts_fn(event, folder, inputs) if facts_fn is not None else None
    return DocContext(event=event, folder=folder, module=module, settings=settings, bundle=bundle,
                      inputs=inputs, related=related, names=names, tasks=list(view.tasks), holiday_set=hs,
                      manual_dates=manual_dates(sf), today=today,
                      check_related=ds.check_related_inputs(folder, module_id), roster=roster,
                      report_facts=facts, references=references_for_prompt(folder, module_id))


def load_context(store: EventStore, settings: Settings, config_dir: Path, event_id: str, module_id: str,
                 *, today: date | None = None, bundle_id: str | None = None) -> DocContext:
    """행사 하나·문서 하나의 입력을 읽는다. 문서별 입력이 깨졌으면 ValueError(화면에 그대로 보인다)."""
    ds.doc_module(module_id)
    event, name = store.get(event_id)
    sf = store.read_schedule(event_id, name)
    return build_context(event, store.root / name, settings, config_dir, module_id, sf=sf, today=today,
                         bundle_id=bundle_id)
