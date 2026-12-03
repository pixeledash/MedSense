import { useEffect, useState } from 'react'
import QRCode from 'qrcode'
import { call, fmt, when } from './backend'
import type { Doc } from './backend'
import { Err, Loading, patientName, useAction, useApp, useCollection, useDoc } from './ui'

export const CALL_TEXT: Record<string, string> = {
  scheduled: 'Scheduled', ringing: 'Ringing', in_progress: 'In progress', completed: 'Completed',
  no_answer: 'No answer', failed: 'Failed', escalated: 'Escalated',
}

function Qr({ url }: { url: string }) {
  const [src, setSrc] = useState('')
  useEffect(() => { QRCode.toDataURL(url, { margin: 2, width: 220 }).then(setSrc, () => setSrc('')) }, [url])
  return src ? <img src={src} width={220} height={220} alt="QR code for the join link" /> : null
}

/** Accepts only a list of {role, text} strings; anything else is an error, not a blank page. */
function turnsOf(x: unknown): Doc[] {
  if (!Array.isArray(x) || !x.every((t) => t && typeof t.role === 'string' && typeof t.text === 'string')) throw new Error('The server sent an unexpected response.')
  return x as Doc[]
}

/** https only; plain http only for localhost during development. */
export function joinUrlOk(u: unknown): u is string {
  if (typeof u !== 'string') return false
  try {
    const x = new URL(u)
    return x.protocol === 'https:' || (import.meta.env.DEV && x.protocol === 'http:' && x.hostname === 'localhost')
  } catch { return false }
}

function Transcript({ id }: { id: string }) {
  const { backend } = useApp()
  const [turns, setTurns] = useState<Doc[] | null>(null)
  const { run, busy, error } = useAction()
  return (
    <div>
      <button disabled={busy} onClick={() => run(async () => setTurns(turnsOf(await (await call(backend, `/api/calls/${id}/transcript`)).json())), 'Transcript loaded.')}>
        Show transcript
      </button>
      <Err>{error}</Err>
      {turns && (turns.length ? <ol>{turns.map((t, i) => <li key={i}><strong>{String(t.role)}:</strong> {String(t.text)}</li>)}</ol> : <p>The transcript is empty.</p>)}
    </div>
  )
}

function Detail({ c }: { c: Doc }) {
  const { patients } = useApp()
  const live = c.status === 'ringing'
  const link = useDoc(live ? ['calls', c.id, 'private', 'link'] : null)
  const ended = ['completed', 'escalated', 'failed', 'no_answer'].includes(c.status)
  const out = useDoc(ended ? ['calls', c.id, 'outcome', 'final'] : null)
  const url = joinUrlOk(link?.joinUrl) ? link!.joinUrl : ''
  return (
    <li className="card">
      <h3>{patientName(patients, c.patientId)}: {CALL_TEXT[c.status] ?? c.status}</h3>
      <p>Scheduled {fmt(c.scheduledAt)}, attempt {c.attempt ?? 1}</p>
      {c.needsFollowUp && <p className="flag-critical"><strong>Needs follow-up</strong> {c.needsFollowUpReason ? String(c.needsFollowUpReason) : ''}</p>}
      {live && link === undefined && <p>Loading the join link</p>}
      {live && link !== undefined && !url && <p className="err">Join link unavailable, check the call</p>}
      {live && url && (
        <div>
          <p>Send this join link to the patient:</p>
          <p><a href={url} rel="noreferrer noopener">{url}</a></p>
          <Qr url={url} />
        </div>
      )}
      {out && (
        <dl>
          <dt>Summary</dt><dd>{String(out.summary ?? '')}</dd>
          <dt>Sentiment</dt><dd>{String(out.sentiment ?? '')}{out.feedbackScore != null && `, score ${out.feedbackScore} of 5`}</dd>
          <dt>Requests</dt><dd>{(out.requests ?? []).length ? <ul>{(out.requests as unknown[]).map((r, i) => <li key={i}>{String(r)}</li>)}</ul> : 'None'}</dd>
          <dt>Safety flags</dt>
          <dd>{(out.safetyFlags ?? []).length ? <ul>{(out.safetyFlags as unknown[]).map((r, i) => <li key={i} className="flag-critical"><strong>Flag:</strong> {String(r)}</li>)}</ul> : 'None'}</dd>
        </dl>
      )}
      {ended && c.consentGiven === true && <Transcript id={c.id} />}
    </li>
  )
}

export function Calls() {
  const { focus, goto } = useApp()
  const list = useCollection('calls')
  const only = focus?.tab === 'Calls' ? focus.id : null
  const docs = [...(list.docs ?? [])].filter((c) => !only || c.id === only)
    .sort((a, b) => +(when(b.scheduledAt) ?? 0) - +(when(a.scheduledAt) ?? 0))
  return (
    <section aria-labelledby="ch">
      <h2 id="ch">Calls</h2>
      {only && <button className="secondary" onClick={() => goto('Calls', '')}>Show all calls</button>}
      <Loading list={list} />
      <ul className="cards">{docs.map((c) => <Detail key={c.id} c={c} />)}</ul>
      {list.docs?.length === 0 && <p>No calls yet.</p>}
    </section>
  )
}
