// 문서 화면 도우미: 문서별 입력의 기본값 채우기, 내보내기 기록 고르기, 표시 문구.
import {
  DOC_MODULES,
  type ApplicantRole,
  type Attachment,
  type Award,
  type BudgetInputs,
  type CoopLetterInputs,
  type CoopRequest,
  type DocInputsMap,
  type DocModuleId,
  type ExportRecord,
  type GenerationRecord,
  type Guest,
  type PlanExtraSection,
  type PlanInputs,
  type PressInputs,
  type ScenarioInputs,
  type VenueInputs,
} from '../../api'

export function isDocModule(m: string): m is DocModuleId {
  return (DOC_MODULES as readonly string[]).includes(m)
}

// ---- 서버가 준 inputs(Record)를 화면이 쓰는 모양으로 — 빠진 키는 서버 기본값과 같게 ----

type Obj = Record<string, unknown>

const str = (v: unknown, d = ''): string => (typeof v === 'string' ? v : d)
const strOrNull = (v: unknown): string | null => (typeof v === 'string' && v !== '' ? v : null)
const num = (v: unknown, d = 0): number => (typeof v === 'number' && Number.isFinite(v) ? v : d)
const numOrNull = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const arr = (v: unknown): Obj[] => (Array.isArray(v) ? v.filter((x): x is Obj => !!x && typeof x === 'object') : [])

const attachments = (v: unknown): Attachment[] => arr(v).map((a) => ({ name: str(a.name), count: num(a.count, 1) }))
const coopRequests = (v: unknown): CoopRequest[] =>
  arr(v).map((r) => ({
    department: str(r.department),
    request: str(r.request),
    due: strOrNull(r.due),
    reply_method: str(r.reply_method),
  }))

const PLAN_SECTIONS: PlanExtraSection[] = ['배경·목적', '고려사항', '기대효과']
const ROLES: ApplicantRole[] = ['전임교원', '비전임교원', '직원', '학생']

export function normalizeInputs<M extends DocModuleId>(module: M, raw: Obj | null | undefined): DocInputsMap[M] {
  const o: Obj = raw ?? {}
  const out = ((): DocInputsMap[DocModuleId] => {
    switch (module as DocModuleId) {
      case 'plan':
        return {
          attachments: attachments(o.attachments),
          extra_sections: (Array.isArray(o.extra_sections) ? o.extra_sections : []).filter((s): s is PlanExtraSection =>
            PLAN_SECTIONS.includes(s as PlanExtraSection),
          ),
          awards: arr(o.awards).map((a): Award => ({ name: str(a.name), teams: num(a.teams, 1), prize: num(a.prize) })),
          operation_period: str(o.operation_period),
          main_content: str(o.main_content),
        } satisfies PlanInputs
      case 'budget_table':
        return { funding_detail: str(o.funding_detail) } satisfies BudgetInputs
      case 'coop_letter':
        return {
          approval_ref: str(o.approval_ref),
          recipients: (Array.isArray(o.recipients) ? o.recipients : []).filter((s): s is string => typeof s === 'string'),
          requests: coopRequests(o.requests),
          reply_due: strOrNull(o.reply_due),
          reply_method: str(o.reply_method),
          attachments: attachments(o.attachments),
        } satisfies CoopLetterInputs
      case 'venue':
        return {
          facility: strOrNull(o.facility),
          applicant_role: ROLES.includes(o.applicant_role as ApplicantRole) ? (o.applicant_role as ApplicantRole) : '직원',
          external_org_user: o.external_org_user === true,
          setup_from: strOrNull(o.setup_from),
          teardown_to: strOrNull(o.teardown_to),
          equipment: coopRequests(o.equipment),
        } satisfies VenueInputs
      case 'scenario': {
        const mc = (o.mc && typeof o.mc === 'object' ? o.mc : {}) as Obj
        const nc = o.national_ceremony
        return {
          national_ceremony: nc === '약식' || nc === '정식' ? nc : '없음',
          mc: { affiliation: str(mc.affiliation), position: str(mc.position) },
          guests: arr(o.guests).map(
            (g): Guest => ({
              no: num(g.no, 1),
              affiliation: str(g.affiliation),
              position: str(g.position),
              group: str(g.group),
              rank: num(g.rank),
              role: g.role === '인사말씀' || g.role === '축사' ? g.role : '없음',
            }),
          ),
        } satisfies ScenarioInputs
      }
      case 'press':
        return {
          mode: o.mode === '사후' ? '사후' : '사전',
          release_date: strOrNull(o.release_date),
          actual_attendance: numOrNull(o.actual_attendance),
          results: arr(o.results).map((r) => ({ text: str(r.text) })),
        } satisfies PressInputs
    }
  })()
  return out as DocInputsMap[M]
}

// ---- 내보내기 기록 ----

export const EXPORT_FORMAT_LABELS: Record<string, string> = { hwpx: 'HWPX', pdf: 'PDF', txt: '평문' }
export const EXPORT_ROLE_LABELS: Record<string, string> = {
  main: '본문',
  attachment: '붙임 1',
  approval_body: '내부결재 기안 본문',
}

/** (형식, 역할)마다 가장 최근 기록 하나. 표시 순서: 본문 → 붙임 → 기안 본문, HWPX → PDF → 평문. */
export function latestExports(exports: ExportRecord[]): ExportRecord[] {
  const best = new Map<string, ExportRecord>()
  for (const r of exports) {
    const k = `${r.role}|${r.format}`
    const cur = best.get(k)
    if (!cur || r.at > cur.at) best.set(k, r)
  }
  const roleOrder = ['main', 'attachment', 'approval_body']
  const fmtOrder = ['hwpx', 'pdf', 'txt']
  return [...best.values()].sort(
    (a, b) => roleOrder.indexOf(a.role) - roleOrder.indexOf(b.role) || fmtOrder.indexOf(a.format) - fmtOrder.indexOf(b.format),
  )
}

// 새 생성본 고르기·버린 재작성본 판정은 node 시험을 위해 generations.ts에 둔다(값 import 없는 순수 모듈).
export { externalSourceLabel, isDiscardedRewrite, latestAiGeneration } from './generations'

/** 생성 기록 종류의 화면 이름. userLabel은 사용자 수정본을 부르는 말(이력 '내 수정본', 비교 '보존한 수정본'). */
export function generationLabel(kind: GenerationRecord['kind'], userLabel = '내 수정본'): string {
  if (kind === 'ai') return 'AI 생성본'
  if (kind === 'code') return '자동 생성본'
  if (kind === 'external') return '바깥 Claude 초안' // 출처 배지(externalSourceLabel)를 옆에 함께 단다
  return userLabel
}

/** 다시 채우기 확인 목록의 key → 화면 이름('approval_body'는 블록이 아니라 내부결재 기안 본문). */
export function refillKeyLabel(key: string): string {
  return key === 'approval_body' ? '내부결재 기안 본문' : key
}

/** ISO 일시 → '11. 16. 14:05' (이 PC 시간대로). 내보내기 기록은 UTC('…Z'), 생성 기록은 '+09:00'으로
 *  오므로 글자를 그대로 자르면 내보내기 시각이 9시간 이르게 보인다 — Date로 읽어 현지 시각으로 쓴다. */
export function shortStamp(iso: string): string {
  const d = new Date(iso)
  if (!Number.isNaN(d.getTime()) && /^\d{4}-\d{2}-\d{2}T/.test(iso)) {
    const p = (n: number) => String(n).padStart(2, '0')
    return `${d.getMonth() + 1}. ${d.getDate()}. ${p(d.getHours())}:${p(d.getMinutes())}`
  }
  const m = /^\d{4}-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso)
  if (!m) return iso
  return `${Number(m[1])}. ${Number(m[2])}. ${m[3]}:${m[4]}`
}

export function seconds(s: number): string {
  return s >= 60 ? `${Math.floor(s / 60)}분 ${Math.round(s % 60)}초` : `${Math.round(s)}초`
}
