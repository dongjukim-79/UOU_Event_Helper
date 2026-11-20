// 설정 화면의 '영수증 인식' 칸(Settings.accounting, stage6-design 7-1). 영수증 검사에 쓰는 값만 둔다:
// 기관 사업자번호(공급받는자 혼동 검사)와 영수증 거래일 창(행사일 기준 일). 비밀값 칸은 없다.
// 설정 화면의 draft를 고치고, 저장은 설정 화면의 [설정 저장]이 한다(다른 칸·모르는 칸 보존).
import { useEffect, useState } from 'react'
import type { AccountingSettings } from '../../api'

/** contracts.AccountingSettings 기본값(옛 설정 파일에 accounting이 없을 때 화면에서만 채움). */
export const ACCOUNTING_DEFAULTS: AccountingSettings = {
  org_biz_nos: [],
  receipt_window: [-30, 7],
}

/** 줄·쉼표로 나눈 글 → 숫자만 남긴 사업자번호 목록(중복 없음)과 10자리가 아닌 줄이 있는지. */
export function parseBizNos(text: string): { nos: string[]; bad: boolean } {
  const nos = text
    .split(/[\n,]+/)
    .map((x) => x.replace(/\D/g, ''))
    .filter((x) => x.length > 0)
  return { nos: [...new Set(nos.filter((x) => x.length === 10))], bad: nos.some((x) => x.length !== 10) }
}

export default function ReceiptSettingsCard({
  value,
  onChange,
}: {
  value: AccountingSettings | undefined
  onChange: (next: AccountingSettings) => void
}) {
  const cur: AccountingSettings = { ...ACCOUNTING_DEFAULTS, ...(value ?? {}) }
  const [bizText, setBizText] = useState(cur.org_biz_nos.join('\n'))
  const joined = cur.org_biz_nos.join('\n')
  // 저장·되돌리기로 바깥 값이 바뀌면 글 칸을 다시 맞춘다(고치는 중인 글은 그대로)
  useEffect(() => {
    if (parseBizNos(bizText).nos.join('\n') !== joined) setBizText(joined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [joined])
  const bad = parseBizNos(bizText).bad
  const [lo, hi] = cur.receipt_window
  const setWindow = (i: 0 | 1, raw: string) => {
    const n = Number(raw)
    if (!/^-?\d+$/.test(raw.trim()) || !Number.isFinite(n)) return
    const w: [number, number] = i === 0 ? [n, hi] : [lo, n]
    onChange({ ...cur, receipt_window: w })
  }

  return (
    <section className="card" aria-labelledby="s-receipt-h">
      <h2 id="s-receipt-h">영수증 인식</h2>
      <label htmlFor="s-receipt-biz">
        기관 사업자번호(줄마다 하나, 숫자 10자리)
        <textarea
          id="s-receipt-biz"
          rows={2}
          value={bizText}
          spellCheck={false}
          placeholder="000-00-00000"
          aria-invalid={bad}
          onChange={(e) => {
            setBizText(e.target.value)
            onChange({ ...cur, org_biz_nos: parseBizNos(e.target.value).nos })
          }}
        />
      </label>
      {bad && <p className="small error-text">숫자 10자리가 아닌 줄은 저장하지 않습니다.</p>}
      <p className="small muted">영수증의 공급자 칸에 학교 번호가 읽히면(공급받는자 혼동) 주의를 띄웁니다.</p>
      <fieldset>
        <legend className="small">영수증 거래일 창(행사일 기준 일)</legend>
        <div className="row-gap">
          <label>
            앞
            <input type="number" value={lo} max={hi} onChange={(e) => setWindow(0, e.target.value)} />
          </label>
          <label>
            뒤
            <input type="number" value={hi} min={lo} onChange={(e) => setWindow(1, e.target.value)} />
          </label>
        </div>
      </fieldset>
      <p className="small muted">
        거래일이 행사 시작일 {lo}일부터 종료일 +{hi}일 밖이면 오류로 알립니다. 앞 값은 뒤 값보다 클 수 없습니다.
      </p>
    </section>
  )
}
