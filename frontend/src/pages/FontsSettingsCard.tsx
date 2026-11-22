// 설정 > 글꼴 칸(피드백 1.6): 경로를 치는 대신 글꼴 파일·폴더를 끌어다 놓거나 [파일 선택]으로 넣는다.
// 서버가 앱 설정 폴더(fonts/)에 복사한다. 학교 서체(윤고딕 YDYGO135·155·165)는 파일 이름으로 알아본다.
// 넣은 글꼴은 명패·서명부·홍보물 인쇄와 한글 문서(HWPX)로 만든 PDF에 쓰인다(글꼴 안의 이름이 문서의 글꼴 이름과 같을 때).
// 예전에 경로로 지정한 폴더(brand_font_dir·exporter.font_dirs)는 지우지 않고 계속 쓰며 한 줄로만 알린다.
import { useCallback, useEffect, useState } from 'react'
import { errorMessage, fontsApi, type UserFontList } from '../api'
import { Badge, ErrorBox } from '../components'
import { DropZone, type DropItem } from '../components/DropZone'
import { formatBytes } from '../components/dropLogic'
import { josa } from '../josa'
import { FONT_ACCEPT, fontNote, fontTitle, fontUploadSummary, missingBrand, type FontSaveStatus } from '../settingsSaveLogic'

interface Props {
  /** 예전에 지정한 학교 서체 폴더가 있는지(설정 brand_font_dir). */
  legacyBrand: boolean
  /** 예전에 지정한 글꼴 폴더 수(설정 exporter.font_dirs). */
  legacyDirs: number
  onStopLegacyBrand: () => void
  onStopLegacyDirs: () => void
}

export default function FontsSettingsCard({ legacyBrand, legacyDirs, onStopLegacyBrand, onStopLegacyDirs }: Props) {
  const [state, setState] = useState<UserFontList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null) // '글꼴 넣는 중… (2/5)'
  const [result, setResult] = useState<string | null>(null)
  const [failures, setFailures] = useState<string[]>([])

  const load = useCallback(async () => {
    try {
      setState(await fontsApi.list())
      setError(null)
    } catch (e) {
      setError(errorMessage(e))
    }
  }, [])

  // 예전 폴더를 그만 쓰면(설정 저장 뒤) 어느 학교 서체를 쓰는지 다시 받는다
  useEffect(() => {
    void load()
  }, [load, legacyBrand, legacyDirs])

  const add = async (items: DropItem[]) => {
    if (items.length === 0) return
    setResult(null)
    setFailures([])
    const done: FontSaveStatus[] = []
    const bad: string[] = []
    for (let i = 0; i < items.length; i++) {
      const it = items[i]
      setBusy(`글꼴 넣는 중… (${i + 1}/${items.length})`)
      try {
        const r = await fontsApi.add(it.file, it.file.name)
        done.push(r.status)
        setState(r.state)
      } catch (e) {
        const msg = errorMessage(e)
        bad.push(msg.includes(it.file.name) ? msg : `${it.file.name}: ${msg}`)
      }
    }
    setBusy(null)
    setResult(fontUploadSummary(done, bad.length))
    setFailures(bad)
  }

  const remove = async (name: string, title: string) => {
    setResult(null)
    try {
      await fontsApi.remove(name)
      setResult(`'${title}'${josa(title, '을', '를')} 뺐습니다. 원래 파일은 그대로 있습니다.`)
      await load()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  const fonts = state?.fonts ?? []
  const brandNames = fonts.filter((f) => f.brand_weight != null).map((f) => f.name)
  const brandMissing = missingBrand(brandNames)

  return (
    <section className="card" aria-labelledby="s-fonts-h">
      <h2 id="s-fonts-h">글꼴</h2>
      <p className="small muted">
        글꼴 파일이나 글꼴이 든 폴더를 아래 칸에 끌어다 놓으세요. 앱이 따로 복사해 두고 명패·서명부·홍보물 인쇄와 한글 문서로 만든 PDF에 씁니다.
      </p>
      <DropZone
        className="font-drop"
        accept={FONT_ACCEPT}
        folders
        paste
        maxFileSize={state?.max_bytes}
        disabled={!!busy}
        hint="글꼴 파일(.ttf·.otf·.ttc)이나 폴더를 여기로 끌어다 놓으세요. 폴더를 놓으면 글꼴만 골라 넣습니다."
        onFiles={(items) => void add(items)}
      />
      <p className="small muted">사용권을 가진 글꼴만 넣으세요. 학교 서체(윤고딕)는 학교에서 받은 파일을 그대로 넣으면 이름으로 알아봅니다.</p>
      {busy && (
        <p className="small" role="status">
          {busy}
        </p>
      )}
      {result && (
        <p className="small" role="status">
          {result}
        </p>
      )}
      {failures.length > 0 && (
        <ul className="small error-text">
          {failures.map((f) => (
            <li key={f}>{f}</li>
          ))}
        </ul>
      )}
      {error && <ErrorBox message={error} />}

      {fonts.length > 0 && (
        <ul className="plain-list font-list">
          {fonts.map((f) => (
            <li key={f.name} className="row-gap font-row">
              <span className="font-name">
                <strong>{fontTitle(f)}</strong>
                {f.brand_weight != null && (
                  <>
                    {' '}
                    <Badge tone="info">학교 서체</Badge>
                  </>
                )}
                <span className="small muted">
                  {' '}
                  {[fontNote(f).replace(/^학교 서체 · /, ''), formatBytes(f.size)].filter(Boolean).join(' · ')}
                </span>
              </span>
              <button type="button" className="secondary small-btn" aria-label={`글꼴 ${fontTitle(f)} 빼기`} onClick={() => void remove(f.name, fontTitle(f))}>
                빼기
              </button>
            </li>
          ))}
        </ul>
      )}
      {state && fonts.length === 0 && !legacyBrand && legacyDirs === 0 && (
        <p className="small muted">아직 넣은 글꼴이 없습니다. 넣지 않아도 앱에 든 글꼴(Pretendard)로 만듭니다.</p>
      )}
      {brandNames.length > 0 && brandMissing.length > 0 && (
        <p className="small warn-text">
          학교 서체 중 {brandMissing.map((n) => (n === 'YDYGO155.ttf' ? '조금 굵게' : n === 'YDYGO165.ttf' ? '굵게' : '보통')).join('·')} 파일이 아직
          없습니다{brandMissing.includes('YDYGO135.ttf') ? ' — 보통 굵기가 있어야 학교 서체로 씁니다' : ''}.
        </p>
      )}
      {state?.brand_ready && state.brand_source === 'fonts' && <p className="small muted">학교 서체를 넣었습니다. 화면 글꼴은 새로 고치면 바뀝니다.</p>}

      {legacyBrand && state?.brand_source === 'fonts' && (
        <p className="small row-gap wrap legacy-line">
          <span>예전에 지정한 학교 서체 폴더에 학교 서체가 없어, 여기 넣은 학교 서체를 씁니다.</span>
          <button type="button" className="secondary small-btn" onClick={onStopLegacyBrand}>
            그 폴더 그만 쓰기
          </button>
        </p>
      )}
      {legacyBrand && state?.brand_source !== 'fonts' && (
        <p className="small row-gap wrap legacy-line">
          <span>예전에 지정한 학교 서체 폴더를 계속 씁니다.</span>
          <button type="button" className="secondary small-btn" onClick={onStopLegacyBrand}>
            그 폴더 그만 쓰기
          </button>
        </p>
      )}
      {legacyDirs > 0 && (
        <p className="small row-gap wrap legacy-line">
          <span>예전에 지정한 글꼴 폴더 {legacyDirs}개도 인쇄할 때 찾아봅니다.</span>
          <button type="button" className="secondary small-btn" onClick={onStopLegacyDirs}>
            그 폴더 그만 쓰기
          </button>
        </p>
      )}
      <details className="small muted">
        <summary>자세히</summary>
        <p>
          한글 문서의 글꼴(예: 함초롬바탕·휴먼명조)과 같은 글꼴을 넣으면 PDF가 한글 프로그램에서 본 모양에 더 가까워집니다. 넣지 않은 글꼴은 비슷한 글꼴로
          대신 그립니다. 윤고딕은 상용 서체라 앱에 들어 있지 않고, 넣은 PC에서만 화면과 홍보물에 쓰입니다. 빼기를 눌러도 원래 파일은 지워지지 않습니다.
        </p>
      </details>
    </section>
  )
}
