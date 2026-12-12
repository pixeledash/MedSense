import { useEffect, useRef, useState } from 'react'
import { call, when } from './backend'
import type { Doc } from './backend'
import { Bars, Err, Loading, hhmm, patientName, sameDay, stamp, useAction, useApp, useCollection, useNow } from './ui'

export const FLAG_TEXT: Record<string, string> = {
  normal: 'Normal', low: 'Low', high: 'High', critical: 'CRITICAL', unknown: 'Needs a check',
}
const GLYPH: Record<string, string> = { low: '▼', high: '▲', unknown: '?' }
const STATUS_TEXT: Record<string, string> = {
  uploaded: 'Reading…', parsed: 'Ready to call', needs_review: 'Needs review', parse_failed: 'Could not be read',
  call_scheduled: 'Call scheduled', called: 'Called', closed: 'Closed',
}
const LANG: Record<string, string> = { 'en-hi': 'English/Hindi', ta: 'Tamil', ml: 'Malayalam' }

const num = (v: unknown) => (v === null || v === undefined || v === '' || isNaN(Number(v)) ? null : Number(v))

/** Where a value sits against its printed range, in % of the strip: the band is the range, the dot the value. Null when it cannot be drawn. */
export function stripPos(t: Record<string, unknown>) {
  const v = num(t.value), lo = num(t.refLow), hi = num(t.refHigh)
  if (v === null || (lo === null && hi === null)) return null
  let band: [number, number], raw: number
  if (lo !== null && hi !== null && hi > lo) { band = [25, 50]; raw = 25 + ((v - lo) / (hi - lo)) * 50 }
  else if (hi !== null && lo === null && hi > 0) { band = [0, 75]; raw = (v / hi) * 75 }
  else if (lo !== null && hi === null && lo > 0) { band = [25, 75]; raw = (v / lo) * 25 }
  else return null
  return { band, pos: Math.min(97, Math.max(3, raw)), arrow: raw > 97 ? '→' : raw < 3 ? '←' : '' }
}

const range = (t: Doc) => {
  const lo = num(t.refLow), hi = num(t.refHigh)
  return lo !== null && hi !== null ? `${lo}–${hi}` : hi !== null ? `< ${hi}` : lo !== null ? `> ${lo}` : 'none printed'
}

export function Flag({ flag }: { flag: string }) {
  if (flag === 'normal') return <span className="muted">Normal</span>
  return (
    <span className={`chip f-${flag}`}>
      {GLYPH[flag] && <span aria-hidden="true">{GLYPH[flag]} </span>}{FLAG_TEXT[flag] ?? String(flag)}
    </span>
  )
}

function Chips({ r }: { r: Doc }) {
  if (r.status === 'uploaded') return <span className="sk-chips" aria-label="Still reading"><i /><i /></span>
  if (r.status === 'parse_failed') return <span className="muted">Not read</span>
  const tests: Doc[] = r.tests ?? []
  const n = (f: string) => tests.filter((t) => t.flag === f).length
  const chips = [
    n('critical') && <span key="c" className="chip f-critical">CRITICAL {n('critical')}</span>,
    n('high') && <span key="h" className="chip f-high"><span aria-hidden="true">▲ </span>{n('high')} high</span>,
    n('low') && <span key="l" className="chip f-low"><span aria-hidden="true">▼ </span>{n('low')} low</span>,
    n('unknown') && <span key="u" className="chip f-unknown"><span aria-hidden="true">? </span>{n('unknown')} to check</span>,
  ].filter(Boolean)
  return chips.length ? <>{chips}</> : <span className="muted">All within range</span>
}

function Upload({ onDone }: { onDone: () => void }) {
  const { backend, patients } = useApp()
  const [patient, setPatient] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [over, setOver] = useState(false)
  const { run, busy, error } = useAction()
  return (
    <form className="upload rule" onSubmit={(e) => {
      e.preventDefault()
      if (!file || !patient) return
      const body = new FormData(); body.append('patientId', patient); body.append('file', file)
      run(() => call(backend, '/api/reports', { method: 'POST', body }), 'Report uploaded. It will be read shortly.').then((ok) => ok && onDone())
    }}>
      <label className="field">Patient
        <select required value={patient} onChange={(e) => setPatient(e.target.value)}>
          <option value="">Choose a patient</option>
          {Object.values(patients).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      <label className={over ? 'drop over' : 'drop'}
        onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) setFile(f) }}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4M6 10l6-6 6 6M4 20h16" /></svg>
        <b>{file ? file.name : 'Drop a PDF here'}</b>
        <span className="pick">{file ? 'or choose another file' : 'or choose a file'}</span>
        <input type="file" accept="application/pdf" aria-label="PDF file" required={!file} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        <span className="note">PDF only, up to 10 MB.</span>
      </label>
      <button type="submit" disabled={busy}>{busy ? 'Uploading…' : 'Upload'}</button>
      <Err>{error}</Err>
    </form>
  )
}

function Pdf({ id }: { id: string }) {
  const { backend } = useApp()
  const [url, setUrl] = useState('')
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let u = ''
    let dead = false
    call(backend, `/api/reports/${id}/pdf`).then((r) => r.blob()).then((b) => {
      if (dead) return
      u = URL.createObjectURL(new Blob([b], { type: 'application/pdf' })); setUrl(u)  // always shown as a PDF, never as a page
    }).catch(() => setFailed(true))
    return () => { dead = true; if (u) URL.revokeObjectURL(u) }
  }, [backend, id])
  if (failed) return <p className="err">Error: the PDF could not be loaded.</p>
  return url ? <iframe className="pdf" src={url} title="Report PDF" /> : <div className="pdf skeleton" aria-busy="true"><span className="sr">Loading the PDF</span></div>
}

function Detail({ report, onBack }: { report: Doc; onBack: () => void }) {
  const { backend, patients } = useApp()
  const { run, busy, error } = useAction()
  const tests: Doc[] = report.tests ?? []
  const review = report.status === 'needs_review'
  const unknown = tests.filter((t) => t.flag === 'unknown')
  const lang = LANG[patients[report.patientId]?.preferredLanguage]
  const schedule = (confirm: boolean) => run(
    () => call(backend, `/api/reports/${report.id}/schedule`, { method: 'POST', json: { confirmUnknown: confirm } }),
    'Call scheduled.')
  return (
    <section aria-labelledby="rd" className="rdetail">
      <button className="back" onClick={onBack}><span aria-hidden="true">← </span>Back to reports</button>
      <header className="ph sub">
        <div>
          <h1 id="rd" tabIndex={-1}>Report for {patientName(patients, report.patientId)}</h1>
          <p className="muted">{[lang, report.createdAt && `uploaded ${hhmm(report.createdAt)}`, `${tests.length} tests read`].filter(Boolean).join(' · ')}</p>
        </div>
        <span className={`chip st-${report.status}`}>{review && <span aria-hidden="true">? </span>}{STATUS_TEXT[report.status] ?? report.status}</span>
      </header>
      {report.status === 'parse_failed' && <p className="err">This report could not be read. Reason: {String(report.failReason ?? 'unknown')}</p>}
      {report.reviewReason && <p>Review reason: {String(report.reviewReason)}</p>}
      {report.hasCritical && <p className="crit-line"><strong>CRITICAL:</strong> this report has a critical value.</p>}
      <div className="split">
        <section aria-labelledby="pv" className="values">
          <h2 id="pv" className="k">Parsed values</h2>
          <div className="scroll">
            <table className="t">
              <thead><tr><th scope="col">Test</th><th scope="col">Result</th><th scope="col">Range</th><th scope="col">Where it sits</th><th scope="col">Flag</th></tr></thead>
              <tbody>
                {tests.map((t, i) => {
                  const s = stripPos(t)
                  return (
                    <tr key={i} className={`f-${t.flag}`}>
                      <th scope="row">{String(t.name)}</th>
                      <td className="m val">{String(t.value)} <span className="unit">{String(t.unit ?? '')}</span></td>
                      <td className="m muted">{range(t)}</td>
                      <td>{s && (
                        <div className="rs" aria-hidden="true">
                          <i style={{ left: `${s.band[0]}%`, width: `${s.band[1]}%` }} /><b style={{ left: `${s.pos}%` }} />
                          {s.arrow && <span className={s.arrow === '→' ? 'ar r' : 'ar l'}>{s.arrow}</span>}
                        </div>
                      )}</td>
                      <td><Flag flag={t.flag} /></td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          {!tests.length && <p className="empty">No values were read from this report.</p>}
        </section>
        <section aria-labelledby="pdfh" className="pdfpane">
          <h2 id="pdfh" className="k">Report PDF</h2>
          <Pdf id={report.id} />
        </section>
      </div>
      {(report.status === 'parsed' || review || error) && (
        <div className="actionbar">
          {review && <span>{unknown.length ? <>{unknown.length === 1 ? '1 value' : `${unknown.length} values`} could not be checked: <b>{unknown.map((t) => String(t.name)).join(', ')}</b>. </> : 'Some values could not be checked. '}Check against the PDF before you go on.</span>}
          {report.status === 'parsed' && <span>All values were read. The call goes out at the next free slot.</span>}
          {report.status === 'parsed' && <button disabled={busy} onClick={() => schedule(false)}>Schedule call</button>}
          {review && <button disabled={busy} onClick={() => schedule(true)}>Confirm unknown values and schedule</button>}
          <Err>{error}</Err>
        </div>
      )}
    </section>
  )
}

/** Tests outside the range per upload day, last 7 days. */
function FlagsWeek({ reports }: { reports: Doc[] }) {
  const now = useNow()
  const flags = ['critical', 'high', 'low', 'unknown']
  const cols = [6, 5, 4, 3, 2, 1, 0].map((back) => {
    const d = new Date(now); d.setDate(d.getDate() - back)
    const tests = reports.filter((r) => sameDay(when(r.createdAt), d)).flatMap((r) => (r.tests ?? []) as Doc[])
    return { label: back ? d.toLocaleDateString(undefined, { weekday: 'short' }) : 'Today', current: !back, values: flags.map((f) => tests.filter((t) => t.flag === f).length) }
  })
  return (
    <Bars title="Flags this week" cols={cols} totals max={Math.max(1, ...cols.map((c) => c.values.reduce((a, b) => a + b, 0)))}
      series={[{ name: 'Critical', cls: 's-crit' }, { name: 'High', cls: 's-reach' }, { name: 'Low', cls: 's-miss' }, { name: 'Needs a check', cls: 's-unk' }]}
      note="Tests outside the printed range, by upload day. Normal results are not counted." />
  )
}

export function Reports() {
  const { patients, focus } = useApp()
  const list = useCollection('reports')
  const [open, setOpen] = useState<string | null>(focus?.tab === 'Reports' && focus.id ? focus.id : null)
  const [form, setForm] = useState(0)  // a new key clears the upload form
  const first = useRef(true)
  useEffect(() => {  // move focus to the new heading, but not on the first render
    if (first.current) { first.current = false; if (!open) return }
    document.getElementById(open ? 'rd' : 'rh')?.focus()
  }, [open])
  const docs = [...(list.docs ?? [])].sort((a, b) => +(when(b.createdAt) ?? 0) - +(when(a.createdAt) ?? 0))
  const current = docs.find((d) => d.id === open)
  if (current) return <Detail report={current} onBack={() => setOpen(null)} />
  return (
    <div className="reports">
      <header className="ph"><h1 id="rh" tabIndex={-1}>Reports</h1></header>
      <div className="two">
        <section aria-labelledby="up">
          <h2 id="up" className="k">Upload a report</h2>
          <Upload key={form} onDone={() => setForm(form + 1)} />
        </section>
        <FlagsWeek reports={docs} />
      </div>
      <section aria-labelledby="rl">
        <h2 id="rl" className="k">All reports</h2>
        <Loading list={list} what="reports" />
        {!!docs.length && (
          <div className="scroll">
            <table className="t list">
              <thead><tr><th scope="col">Patient</th><th scope="col">Uploaded</th><th scope="col">Status</th><th scope="col">Flags</th></tr></thead>
              <tbody>
                {docs.map((r) => (
                  <tr key={r.id} className={r.hasCritical ? 'f-critical' : undefined}>
                    <th scope="row"><button className="rowbtn" onClick={() => setOpen(r.id)}>{patientName(patients, r.patientId)}</button></th>
                    <td className="m">{stamp(r.createdAt)}</td>
                    <td>{r.status === 'needs_review' ? <span className="chip f-unknown"><span aria-hidden="true">? </span>Needs review</span> : <span className={r.status === 'uploaded' ? 'muted' : undefined}>{STATUS_TEXT[r.status] ?? r.status}</span>}</td>
                    <td><Chips r={r} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {list.docs?.length === 0 && <p className="empty">No reports yet. Upload a PDF above; it is read in under a minute and appears here.</p>}
      </section>
    </div>
  )
}
