import { useEffect, useState } from 'react'
import QRCode from 'qrcode'
import { call, when } from './backend'
import type { Doc } from './backend'
import { UPDATE_TEXT, callTime, updateView } from './UpdateCall'
import { Err, LIVE, Loading, clock, hhmm, patientName, stamp, useAction, useApp, useCollection, useDoc, useNow } from './ui'

export const CALL_TEXT: Record<string, string> = {
  scheduled: 'Scheduled', ringing: 'Ringing', in_progress: 'In progress', completed: 'Completed',
  no_answer: 'No answer', failed: 'Failed', escalated: 'Escalated', cancelled: 'Cancelled',
}
const ENDED = ['completed', 'escalated', 'failed', 'no_answer']
const LANG: Record<string, string> = { 'en-hi': 'English/Hindi', ta: 'Tamil', ml: 'Malayalam' }

function Qr({ url }: { url: string }) {
  const [src, setSrc] = useState('')
  useEffect(() => { QRCode.toDataURL(url, { margin: 2, width: 240, color: { dark: '#1B1F24', light: '#FFFFFF' } }).then(setSrc, () => setSrc('')) }, [url])
  return src ? <img className="qr" src={src} width={240} height={240} alt="QR code for the join link" /> : null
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
    <div className="transcript">
      {!turns && (
        <button className="secondary" disabled={busy} onClick={() => run(async () => setTurns(turnsOf(await (await call(backend, `/api/calls/${id}/transcript`)).json())), 'Transcript loaded.')}>
          Show transcript
        </button>
      )}
      <Err>{error}</Err>
      {turns && (turns.length
        ? <><h3 className="k">Transcript</h3><ol>{turns.map((t, i) => <li key={i} className={t.role === 'user' ? 'pt' : undefined}><b>{String(t.role)}</b> {String(t.text)}</li>)}</ol></>
        : <p>The transcript is empty.</p>)}
    </div>
  )
}

/** Scheduled → Ringing → In progress → how it ended. */
function Track({ c, now }: { c: Doc; now: Date }) {
  const at = ENDED.includes(c.status) ? 3 : ['scheduled', 'ringing', 'in_progress'].indexOf(c.status)
  const missed = ['no_answer', 'failed'].includes(c.status)
  const steps = [
    { name: 'Scheduled', time: hhmm(c.scheduledAt) },
    { name: 'Ringing', time: at === 1 ? `for ${clock(c.updatedAt, now)}` : '' },
    { name: 'In progress', time: at === 2 ? `for ${clock(c.startedAt ?? c.updatedAt, now)}` : hhmm(c.startedAt) },
    { name: at === 3 ? CALL_TEXT[c.status] : 'Completed, escalated or no answer', time: hhmm(c.endedAt) },
  ]
  return (
    <ol aria-label="Call status" className="track">
      {steps.map((s, i) => {
        const cls = i === at ? 'cur' : i < at && !(missed && i === 2) ? 'done' : 'todo'
        return (
          <li key={i} className={`${cls}${i === 3 && c.status === 'escalated' ? ' esc' : ''}`} aria-current={i === at ? 'step' : undefined}>
            <b>{s.name}</b>
            <span className="m">{s.time}{cls === 'done' && <><span aria-hidden="true"> ✓</span><span className="sr"> done</span></>}{missed && i === 2 && ' not reached'}</span>
          </li>
        )
      })}
    </ol>
  )
}

function Detail({ c, onBack }: { c: Doc; onBack: () => void }) {
  const { patients, goto, announce } = useApp()
  const now = useNow(1000)
  const ringing = c.status === 'ringing'
  const link = useDoc(ringing ? ['calls', c.id, 'private', 'link'] : null)
  const ended = ENDED.includes(c.status)
  const out = useDoc(ended ? ['calls', c.id, 'outcome', 'final'] : null)
  const booking = c.purpose === 'booking'
  const act = useCollection('actions').docs?.find((x) => x.id === c.actionId)
  const calls = useCollection('calls').docs
  const slots = useCollection('slots').docs
  const v = act && updateView(act, calls, slots, now)
  const url = joinUrlOk(link?.joinUrl) ? link!.joinUrl : ''
  const lang = LANG[patients[c.patientId]?.preferredLanguage]
  const copy = () => (navigator.clipboard?.writeText(url) ?? Promise.reject()).then(
    () => announce('Join link copied.'), () => announce('Could not copy. Select the link and copy it.'))
  return (
    <section aria-labelledby="cd" className="cdetail">
      <button className="back phone" onClick={onBack}><span aria-hidden="true">← </span>Back to the list</button>
      <div className="chd">
        <h2 id="cd">{patientName(patients, c.patientId)}</h2>
        <span className="muted">
          {[c.purpose === 'booking' && 'Booking update', lang, `attempt ${c.attempt ?? 1}`, c.scheduledAt && `scheduled ${stamp(c.scheduledAt)}`].filter(Boolean).join(' · ')}
          {c.reportId && <> · <button className="link" onClick={() => goto('Reports', c.reportId)}>Open report</button></>}
        </span>
      </div>
      <Track c={c} now={now} />
      {c.needsFollowUp && <p className="crit-line"><strong>Needs follow-up</strong> {c.needsFollowUpReason ? String(c.needsFollowUpReason) : ''}</p>}
      {ringing && (
        <div className="join rule">
          {link === undefined && <p>Loading the join link</p>}
          {link !== undefined && !url && <p className="err">Join link unavailable, check the call</p>}
          {url && (
            <>
              <Qr url={url} />
              <div className="jtext">
                <p className="lead">The patient joins from this link or by scanning the code.</p>
                <p className="muted">The link works only while the call rings.</p>
                <p className="url"><a className="m" href={url} rel="noreferrer noopener">{url}</a></p>
                <button onClick={copy}>Copy link</button>
              </div>
            </>
          )}
        </div>
      )}
      {c.status === 'in_progress' && <p className="lead rule">The patient is on the call. The summary appears here when it ends.</p>}
      {c.status === 'scheduled' && <p className="lead rule">The call rings at {stamp(c.scheduledAt) || 'the next free slot'}. The join link appears then.</p>}
      {ended && booking && v && (
        <dl className="outcome rule">
          <dt>{act.update?.callId === c.id ? 'Result' : 'Booking now'}</dt><dd>{UPDATE_TEXT[v.state].replace('{time}', callTime(v.at, now))}</dd>
        </dl>
      )}
      {ended && out === undefined && <div className="skeleton" aria-busy="true"><span className="sr">Loading the outcome</span><i /><i /></div>}
      {out && (
        <dl className="outcome rule">
          <dt>Summary</dt><dd className="summary">{String(out.summary ?? '')}</dd>
          <dt>Sentiment</dt><dd>{String(out.sentiment ?? '')}{out.feedbackScore != null && `, score ${out.feedbackScore} of 5`}</dd>
          {!booking && <><dt>Requests</dt><dd>{(out.requests ?? []).length ? <ul>{(out.requests as unknown[]).map((r, i) => <li key={i}>{String(r)}</li>)}</ul> : 'None'}</dd></>}
          <dt>Safety flags</dt>
          <dd>{(out.safetyFlags ?? []).length ? <ul className="flags">{(out.safetyFlags as unknown[]).map((r, i) => <li key={i}><strong>Flag:</strong> {String(r)}</li>)}</ul> : 'None'}</dd>
        </dl>
      )}
      {ended && out === null && <p className="muted rule">No summary was written for this call.</p>}
      {ended && c.consentGiven === true && <Transcript id={c.id} />}
    </section>
  )
}

const GROUPS = [
  { name: 'Live now', has: (c: Doc) => LIVE.includes(c.status) },
  { name: 'Scheduled', has: (c: Doc) => c.status === 'scheduled' },
  { name: 'Ended', has: (c: Doc) => ENDED.includes(c.status) },
]

export function Calls() {
  const { focus, patients } = useApp()
  const now = useNow(1000)
  const list = useCollection('calls')
  const [sel, setSel] = useState<string | null>(focus?.tab === 'Calls' && focus.id ? focus.id : null)
  const [picked, setPicked] = useState(!!sel)
  const docs = [...(list.docs ?? [])].sort((a, b) => +(when(b.scheduledAt) ?? 0) - +(when(a.scheduledAt) ?? 0))
  const grouped = GROUPS.map((g) => ({ ...g, calls: docs.filter(g.has) }))
  const ordered = grouped.flatMap((g) => g.calls)
  const current = ordered.find((c) => c.id === sel) ?? ordered[0]
  return (
    <div className={picked ? 'calls picked' : 'calls'}>
      <header className="ph"><h1>Calls</h1></header>
      <Loading list={list} what="calls" />
      {list.docs?.length === 0 && <p className="empty">No calls yet. A call is scheduled when a report is ready; it shows here.</p>}
      {current && (
        <div className="cgrid">
          <nav aria-label="Calls" className="clist">
            {grouped.filter((g) => g.calls.length).map((g) => (
              <div key={g.name}>
                <h2 className="g">{g.name}</h2>
                {g.calls.map((c) => (
                  <button key={c.id} className={`li s-${c.status}`} aria-current={c.id === current.id ? 'true' : undefined}
                    onClick={() => { setSel(c.id); setPicked(true) }}>
                    <span className="dot" aria-hidden="true" />
                    <span className="who">{patientName(patients, c.patientId)}{c.purpose === 'booking' && <span className="muted"> Booking update</span>}</span>{' '}
                    <span className="st">{c.status === 'scheduled' ? ((c.attempt ?? 1) > 1 ? `retry ${c.attempt}` : '') : CALL_TEXT[c.status] ?? c.status}</span>{' '}
                    <span className="m">{LIVE.includes(c.status) ? clock(c.status === 'ringing' ? c.updatedAt : c.startedAt ?? c.updatedAt, now) : stamp(c.endedAt ?? c.scheduledAt)}</span>
                  </button>
                ))}
              </div>
            ))}
          </nav>
          <Detail key={current.id} c={current} onBack={() => setPicked(false)} />
        </div>
      )}
    </div>
  )
}
