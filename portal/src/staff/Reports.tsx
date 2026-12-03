import { useEffect, useRef, useState } from 'react'
import { call, fmt, when } from './backend'
import type { Doc } from './backend'
import { Err, Loading, patientName, useAction, useApp, useCollection } from './ui'

export const FLAG_TEXT: Record<string, string> = {
  normal: 'Normal', low: 'Low', high: 'High', critical: 'CRITICAL', unknown: 'UNKNOWN (needs a check)',
}
const STATUS_TEXT: Record<string, string> = {
  uploaded: 'Uploaded, waiting to be read', parsed: 'Parsed', needs_review: 'Needs review', parse_failed: 'Could not be read',
  call_scheduled: 'Call scheduled', called: 'Called', closed: 'Closed',
}

function Upload({ onDone }: { onDone: () => void }) {
  const { backend, patients } = useApp()
  const [patient, setPatient] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const { run, busy, error } = useAction()
  return (
    <form onSubmit={(e) => {
      e.preventDefault()
      if (!file || !patient) return
      const body = new FormData(); body.append('patientId', patient); body.append('file', file)
      run(() => call(backend, '/api/reports', { method: 'POST', body }), 'Report uploaded. It will be read shortly.').then((ok) => ok && onDone())
    }}>
      <h2>Upload a report</h2>
      <label>Patient
        <select required value={patient} onChange={(e) => setPatient(e.target.value)}>
          <option value="">Choose a patient</option>
          {Object.values(patients).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      <label>PDF file <input type="file" accept="application/pdf" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
      <button type="submit" disabled={busy}>Upload</button>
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
      u = URL.createObjectURL(b); setUrl(u)
    }).catch(() => setFailed(true))
    return () => { dead = true; if (u) URL.revokeObjectURL(u) }
  }, [backend, id])
  if (failed) return <p className="err">Error: the PDF could not be loaded.</p>
  return url ? <iframe className="pdf" src={url} title="Report PDF" /> : <p>Loading the PDF</p>
}

function Detail({ report, onBack }: { report: Doc; onBack: () => void }) {
  const { backend, patients } = useApp()
  const { run, busy, error } = useAction()
  const tests: Doc[] = report.tests ?? []
  const review = report.status === 'needs_review'
  const schedule = (confirm: boolean) => run(
    () => call(backend, `/api/reports/${report.id}/schedule`, { method: 'POST', json: { confirmUnknown: confirm } }),
    'Call scheduled.')
  return (
    <section aria-labelledby="rd">
      <button onClick={onBack}>Back to reports</button>
      <h2 id="rd" tabIndex={-1}>Report for {patientName(patients, report.patientId)}</h2>
      <p>Status: <strong>{STATUS_TEXT[report.status] ?? report.status}</strong></p>
      {report.status === 'parse_failed' && <p>This report could not be read. Reason: {String(report.failReason ?? 'unknown')}</p>}
      {report.reviewReason && <p>Review reason: {String(report.reviewReason)}</p>}
      {report.hasCritical && <p className="flag-critical"><strong>CRITICAL:</strong> this report has a critical value.</p>}
      <div className="split">
        <div>
          <table>
            <caption>Parsed values</caption>
            <thead><tr><th>Test</th><th>Value</th><th>Unit</th><th>Reference range</th><th>Flag</th></tr></thead>
            <tbody>
              {tests.map((t, i) => (
                <tr key={i} className={`flag-${t.flag}`}>
                  <td>{String(t.name)}</td><td>{String(t.value)}</td><td>{String(t.unit ?? '')}</td>
                  <td>{t.refLow ?? '-'} to {t.refHigh ?? '-'}</td><td><strong>{FLAG_TEXT[t.flag] ?? String(t.flag)}</strong></td>
                </tr>
              ))}
            </tbody>
          </table>
          {report.status === 'parsed' && <button disabled={busy} onClick={() => schedule(false)}>Schedule call</button>}
          {review && (
            <>
              <p>Some values are unknown or could not be checked. Look at the table and the PDF before you go on.</p>
              <button disabled={busy} onClick={() => schedule(true)}>Confirm unknown values and schedule</button>
            </>
          )}
          <Err>{error}</Err>
        </div>
        <Pdf id={report.id} />
      </div>
    </section>
  )
}

export function Reports() {
  const { patients, focus } = useApp()
  const list = useCollection('reports')
  const [open, setOpen] = useState<string | null>(focus?.tab === 'Reports' ? focus.id : null)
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
    <section aria-labelledby="rh">
      <h2 id="rh" tabIndex={-1}>Reports</h2>
      <Upload key={form} onDone={() => setForm(form + 1)} />
      <Loading list={list} />
      <ul className="rows">
        {docs.map((r) => (
          <li key={r.id}>
            <button onClick={() => setOpen(r.id)}>{patientName(patients, r.patientId)}, {fmt(r.createdAt)}</button>
            {' '}<span>{STATUS_TEXT[r.status] ?? r.status}</span>
            {r.hasCritical && <strong className="flag-critical"> CRITICAL</strong>}
          </li>
        ))}
      </ul>
      {list.docs?.length === 0 && <p>No reports yet.</p>}
    </section>
  )
}
