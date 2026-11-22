// 새 행사·기본정보 수정 화면의 입력(Draft) 모양. 화면(EventFormPage)과 가져오기 계산(importLogic)이 같이 쓴다.
import type { BudgetItem, EventKind, ProgramItem, VenueKind } from '../../api'

// 표 입력칸은 비워 둘 수 있게 문자열로 들고 있다가 저장할 때 숫자로 바꾼다.
// base는 불러온 원래 항목이다. 이 화면이 모르는 필드(더 새 앱이 넣은 필드 등)도 저장할 때 그대로 넘겨
// PUT으로 통째 덮어써도 사라지지 않게 한다(docs/stage2-design.md 7-1). 화면에 칸이 있는 필드는 칸 값이 이긴다.
export interface ProgramRow {
  start: string
  end: string
  title: string
  owner: string
  section: string // 구획(1부/2부·휴식)
  note: string // 비고·큐(준비물·음향·화면)
  affiliation: string // 발표 행의 소속
  topic: string // 발표 행의 주제
  base: Partial<ProgramItem>
}
export interface BudgetRow {
  category: string // 비목 — 있으면 예산표에 비목별 소계
  name: string
  unit_price: string
  quantity: string
  unit: string
  basis: string // 산출근거 보충
  note: string
  base: Partial<BudgetItem>
}

export const EMPTY_PROGRAM_ROW: Omit<ProgramRow, 'start'> = {
  end: '',
  title: '',
  owner: '',
  section: '',
  note: '',
  affiliation: '',
  topic: '',
  base: {},
}

export function programHasExtra(r: ProgramRow): boolean {
  return Boolean(r.section || r.note || r.affiliation || r.topic)
}
export interface Draft {
  title: string
  kind: EventKind
  purpose: string
  summary: string
  date: string
  startTime: string
  endDate: string
  endTime: string
  venueName: string
  venueKind: VenueKind
  mapUrl: string
  audienceDesc: string
  capacity: string
  external: boolean
  department: string
  coHosts: string
  program: ProgramRow[]
  budgetSource: string
  budget: BudgetRow[]
  templateBundle: string
  modules: string[]
  notes: string
}

export const EMPTY: Draft = {
  title: '',
  kind: '세미나',
  purpose: '',
  summary: '',
  date: '',
  startTime: '14:00',
  endDate: '',
  endTime: '',
  venueName: '',
  venueKind: '강의실',
  mapUrl: '',
  audienceDesc: '',
  capacity: '',
  external: false,
  department: '',
  coHosts: '',
  program: [],
  budgetSource: '',
  budget: [],
  templateBundle: '', // 비우면 서버가 설정의 기본 묶음(default_bundle)을 쓴다
  modules: ['schedule'],
  notes: '',
}
