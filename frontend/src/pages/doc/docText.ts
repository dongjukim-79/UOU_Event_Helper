// 문서 화면의 표시 문구 계산(React·api 값 import 없음 — node 시험이 바로 읽는다: frontend/tests/doctext.test.mjs).
import type { ExportRecord, Finding } from '../../api'

/** 행사 기본정보 칸의 화면 이름(backend app/events/artifacts.py FIELD_LABELS와 같은 값). */
const FIELD_LABELS: Record<string, string> = {
  title: '행사명',
  kind: '행사 종류',
  purpose: '목적',
  summary: '개요',
  starts_at: '일시',
  ends_at: '종료 시각',
  venue: '장소',
  'venue.name': '장소',
  'venue.kind': '장소 종류',
  'venue.map_url': '약도',
  audience: '참석 대상',
  'audience.description': '참석 대상',
  'audience.capacity': '인원',
  'audience.external': '대외 행사 여부',
  organizer: '주관',
  'organizer.department': '주관 부서',
  'organizer.co_hosts': '공동 주관',
  program: '프로그램',
  budget: '예산',
  'budget.source': '재원',
  'budget.items': '예산 항목',
  notes: '메모',
}

/** 'venue.name' 같은 내부 칸 이름 → '장소'. 모르는 이름은 '기타 기본정보'. 같은 이름은 한 번만. */
export function fieldLabels(paths: string[]): string[] {
  const out = paths.map((p) => FIELD_LABELS[p] ?? FIELD_LABELS[p.split('.')[0]] ?? '기타 기본정보')
  return [...new Set(out)]
}

/** 서버가 실패 글 뒤에 붙인 원문(' — 자세히: …')을 떼어 낸다. backend app/llm/cli.py DETAIL_SEP와 같은 글자. */
export const DETAIL_SEP = ' — 자세히: '
export function splitErrorDetail(error: string | null | undefined): { head: string; detail: string | null } {
  const text = (error ?? '').trim()
  const i = text.indexOf(DETAIL_SEP)
  if (i < 0) return { head: text, detail: null }
  return { head: text.slice(0, i).trim(), detail: text.slice(i + DETAIL_SEP.length).trim() || null }
}

/** 이 실패가 설정 화면(연결 시험·공급자)을 보면 풀리는 종류인가 — 안내 글에 설정 화면을 가리키는지로 본다. */
export function pointsToSettings(head: string): boolean {
  return head.includes('설정 화면') || head.includes('설정에서') || head.includes('[연결 시험]')
}

// 내려받기 파일 이름 — backend app/docs/api.py download_name과 같은 규칙('<행사명>_<문서 이름>[_<부분>].<확장자>')
const ROLE_NAMES: Record<string, string> = { attachment: '붙임1', approval_body: '내부결재 기안 본문', summary: '1장 요약' }

function safeName(text: string | undefined | null): string {
  return (text ?? '')
    .replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/[. ]+$/, '')
    .slice(0, 120)
    .replace(/[. ]+$/, '')
}

export function exportFileName(eventTitle: string | undefined, docLabel: string, rec: Pick<ExportRecord, 'role' | 'format' | 'file'>): string {
  const ext = (/\.[^./]+$/.exec(rec.file)?.[0] ?? `.${rec.format}`).toLowerCase()
  let part = ROLE_NAMES[rec.role] ?? ''
  if (rec.role === 'main' && ext === '.txt') part = '전자결재 본문'
  const name = [eventTitle, docLabel, part].map(safeName).filter(Boolean).join('_')
  return name ? `${name}${ext}` : rec.file.split('/').pop() || `document${ext}`
}

/** 원고에 남은 '[확인 필요]' 자리: 개수와 줄 번호(검사 결과 '확인 필요' 주의 기준). */
export function confirmSpots(findings: Finding[]): { count: number; lines: number[] } {
  const hits = findings.filter((f) => f.kind === '확인 필요')
  const lines = [...new Set(hits.map((f) => f.line).filter((n): n is number => typeof n === 'number'))].sort((a, b) => a - b)
  return { count: hits.length, lines }
}

/** 검사 종류의 화면 이름(개발 용어를 쉬운 말로). */
const KIND_LABELS: Record<string, string> = { '고정 블록': '자동 채움 표', '남은 기호': '채우지 않은 자리' }
export function findingKindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind
}
