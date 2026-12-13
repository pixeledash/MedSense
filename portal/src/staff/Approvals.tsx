import { useState } from 'react'
import { CallAsk, callable } from './UpdateCall'
import type { ReactNode } from 'react'
import { call, when } from './backend'
import type { Doc } from './backend'
import { ConfirmButton, Err, Loading, ago, patientName, useAction, useApp, useCollection, useNow } from './ui'

export const BOOKING = ['book_retest', 'home_collection']
export const words = (s: unknown) => String(s).replace(/_/g, ' ')
export const TYPE_TEXT: Record<string, string> = {
  book_retest: 'Book re-test', home_collection: 'Home collection', doctor_callback: 'Doctor callback',
  complaint_ticket: 'Complaint', update_language: 'Update language', mark_acknowledged: 'Mark acknowledged',
}
const cal = <><rect x="3" y="5" width="18" height="16" /><path d="M3 10h18M8 3v4M16 3v4" /></>
const ICON: Record<string, ReactNode> = {
  book_retest: cal, home_collection: cal,
  doctor_callback: <path d="M5 4h4l2 5-3 2a11 11 0 0 0 5 5l2-3 5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z" />,
  complaint_ticket: <><path d="M4 4h16v12H8l-4 4z" /><path d="M12 7v4M12 13v.5" /></>,
  update_language: <><path d="M4 5h8M8 3v2M6 5c0 4 3 7 6 8M10 5c0 3-3 7-6 8" /><path d="M13 21l4-10 4 10M14.5 17h5" /></>,
  mark_acknowledged: <path d="M4 12l5 5L20 6" />,
}
export const slotWhen = (v: unknown) => when(v)?.toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) ?? ''

/** Approve and Reject, each behind its confirm step, then the decision. Used by Approvals and Calendar. */
export function Decide({ a, onDone }: { a: Doc; onDone?: (decision: 'approved' | 'rejected') => void }) {
  const { backend, patients } = useApp()
  const { run, busy, error } = useAction()
  const [done, setDone] = useState('')
  const what = `${words(a.type)} for ${patientName(patients, a.patientId)}`
  const decide = (decision: 'approved' | 'rejected') => run(
    () => call(backend, `/api/actions/${a.id}/decision`, { method: 'POST', json: { decision } }),
    `${decision === 'approved' ? 'Approved' : 'Rejected'}: ${what}.`).then((ok) => { if (ok) { setDone(decision === 'approved' ? 'Approved' : 'Rejected'); onDone?.(decision) } })
  const ask = (verb: string) => (a.type === 'mark_acknowledged' ? undefined : `${verb} ${what}?`)
  return (
    <>
      {done ? <b className="decided">{done}<span aria-hidden="true"> ✓</span></b> : (
        <span className="row">
          <ConfirmButton label="Approve" name={`Approve ${what}`} ask={ask('Approve')} disabled={busy} onConfirm={() => decide('approved')} />
          <ConfirmButton label="Reject" name={`Reject ${what}`} ask={ask('Reject')} disabled={busy} secondary onConfirm={() => decide('rejected')} />
        </span>
      )}
      <Err>{error}</Err>
    </>
  )
}

type Kept = { a: Doc; answered: boolean }

function Item({ a, slot, now, kept, keep, answered }: { a: Doc; slot?: Doc; now: Date; kept?: Kept; keep: (a: Doc) => void; answered: (id: string) => void }) {
  const { patients, goto } = useApp()
  const [done, setDone] = useState(false)
  const who = patientName(patients, a.patientId)
  return (
    <tr role="row" className={done || kept?.answered ? 'leaving' : undefined}>
      <th scope="row" role="rowheader"><span className="act"><svg viewBox="0 0 24 24" aria-hidden="true">{ICON[a.type]}</svg>{TYPE_TEXT[a.type] ?? words(a.type)}</span></th>
      <td role="cell" className="pat">{who}{a.callId && <div><button className="link" onClick={() => goto('Calls', a.callId)}>View call</button></div>}</td>
      <td role="cell">
        {BOOKING.includes(a.type) && <b className={slot ? undefined : 'warn'}>{slot ? `Slot: ${words(slot.type)}, ${slotWhen(slot.start)}` : 'Slot: not found, check before approving'}</b>}
        {a.reason && <q className="q">{String(a.reason)}</q>}
        {a.type === 'mark_acknowledged' && <div className="note">No confirm step for this one.</div>}
      </td>
      <td role="cell" className="m muted">{ago(a.createdAt, now)}</td>
      <td role="cell" className="decide">{kept ? (
          <>
            <b className="decided">Approved<span aria-hidden="true"> ✓</span></b>
            <CallAsk a={a} kind="approved" slot={slot} onDone={() => answered(a.id)} />
          </>
        ) : <Decide a={a} onDone={(d) => { if (d === 'approved' && BOOKING.includes(a.type) && callable(a, slot, now)) keep(a); else setDone(true) }} />}
      </td>
    </tr>
  )
}

export function Approvals() {
  const list = useCollection('actions')
  const slots = useCollection('slots')
  const now = useNow()
  // The live list drops an approved booking at once; keep its row until the call question is answered.
  // The state lives here, not in the row, so it survives the row remounting if the snapshot beats the approve response.
  const [kept, setKept] = useState<Record<string, Kept>>({})
  const keep = (a: Doc) => setKept((k) => ({ ...k, [a.id]: { a, answered: false } }))
  const answered = (id: string) => {
    setKept((k) => ({ ...k, [id]: { ...k[id], answered: true } }))
    setTimeout(() => setKept(({ [id]: _, ...k }) => k), 4000)
  }
  const live = (list.docs ?? []).filter((a) => a.status === 'proposed')
  const proposed = [...live, ...Object.values(kept).map((k) => k.a).filter((k) => !live.some((a) => a.id === k.id))]
    .sort((a, b) => +(when(a.createdAt) ?? 0) - +(when(b.createdAt) ?? 0))
  return (
    <div className="approvals">
      <header className="ph">
        <h1>Approvals</h1>
        <p className="meta">{proposed.length ? `${proposed.length} waiting, oldest first` : ''}<br />Requested during the patient's call. Nothing happens until you approve.</p>
      </header>
      <Loading list={list} what="approvals" />
      {!!proposed.length && (
        <div className="scroll">
          {/* Explicit roles: the phone layout restyles rows as grids, which drops table semantics in some browsers. */}
          <table role="table" className="t queue">
            <thead role="rowgroup"><tr role="row">{['Action', 'Patient', 'Details', 'Proposed', 'Decision'].map((h) => <th key={h} scope="col" role="columnheader">{h}</th>)}</tr></thead>
            <tbody role="rowgroup">{proposed.map((a) => <Item key={a.id} a={a} now={now} kept={kept[a.id]} keep={keep} answered={answered} slot={slots.docs?.find((s) => s.id === a.slotId)} />)}</tbody>
          </table>
        </div>
      )}
      {list.docs && proposed.length === 0 && <p className="empty"><b>Nothing waiting for approval.</b> When a call ends with a request, it appears here for you to decide.</p>}
    </div>
  )
}
