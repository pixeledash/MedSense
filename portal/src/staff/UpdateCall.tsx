import { useState } from 'react'
import { call, when } from './backend'
import type { Doc } from './backend'
import { slotWhen } from './Approvals'
import { Err, hhmm, patientName, sameDay, useAction, useApp, useCollection } from './ui'

export type UpdateState = 'none' | 'scheduled' | 'told' | 'not_reached' | 'not_told' | 'cant_make_it' | 'not_called'

export const UPDATE_TEXT: Record<UpdateState, string> = {
  none: 'Patient not told', scheduled: 'Update call at {time}', told: 'Told about this time', not_reached: 'Not reached',
  not_told: 'Call ended before they were told', cant_make_it: "Can't make this time", not_called: 'Not called',
}

/** What the patient knows about this booking: a scheduled call counts always, any other result only for the slot it was about. */
export function updateState(a: Record<string, any>): UpdateState {
  const u = a.update
  if (u?.status === 'scheduled') return 'scheduled'
  return u?.status in UPDATE_TEXT && u.slotId === a.slotId ? u.status : 'none'
}

/** A call about this booking is possible only while its seat is held and its slot is ahead. */
export const callable = (a: Doc, slot: Doc | undefined, now: Date) => a.seatHeld !== false && (when(slot?.start)?.getTime() ?? 0) > +now

const WAITING = ['scheduled', 'ringing', 'in_progress']
const HOUR = 3600000

/** updateState, and the time to show, judged against the update call's own doc and the booked slot: a "scheduled" update whose call
 *  is over, long overdue, or set for less than 2 hours before the slot (the API's own too-soon rule) is really "Patient not told".
 *  Display only: the stored update is unchanged. */
export function updateView(a: Doc, calls: Doc[] | null, slots: Doc[] | null, now: Date): { state: UpdateState; at: unknown } {
  const state = updateState(a)
  if (state !== 'scheduled') return { state, at: a.update?.callAt }
  const c = calls?.find((x) => x.id === a.update.callId)
  const at = c?.scheduledAt ?? a.update.callAt
  const t = +(when(at) ?? 0)
  const live = c && ['ringing', 'in_progress'].includes(c.status)
  const start = +(when(slots?.find((x) => x.id === a.slotId)?.start) ?? Infinity)
  const stale = (c && !WAITING.includes(c.status)) || (t && t + 15 * 60000 < +now && !live) || (t && t > start - 2 * HOUR)
  return { state: stale ? 'none' : 'scheduled', at }
}

/** Changes whenever the API writes a new `update`: an answer stays on screen until the update it made arrives. */
export const updateKey = (a: Doc) => `${a.update?.status}|${+(when(a.update?.at) ?? 0)}`

/** "09:00 AM" today, "09:00 AM, Mon 14 Dec" on another day. */
export const callTime = (v: unknown, now = new Date()) =>
  sameDay(when(v), now) ? hhmm(v) : `${hhmm(v)}, ${when(v)?.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' }) ?? ''}`

const SAID: Record<string, (who: string, time: string) => string> = {
  scheduled: (who, t) => `The assistant will call ${who} at ${t}.`,
  too_soon: (who) => `Too soon for the assistant. Phone ${who} yourself.`,
  not_called: (who) => `Not called. Tell ${who} yourself.`,
  in_call: (who) => `The assistant is already on the call with ${who}.`,
}

/** "Call {who} ...?" with Call / Don't call. Stays put on an error so staff can retry. */
export function CallAsk({ a, kind, slot, onDone }: { a: Doc; kind: 'moved' | 'approved' | 'again'; slot?: Doc; onDone: () => void }) {
  const { backend, patients } = useApp()
  const { run, busy, error } = useAction()
  const [said, setSaid] = useState('')
  const who = patientName(patients, a.patientId)
  const q = kind === 'moved' ? `Call ${who} about the new time?` : `Call ${who} to confirm${slot ? ` ${slotWhen(slot.start)}` : ''}?`
  const text = (r: { update: string; callAt?: unknown }) => SAID[r.update]?.(who, callTime(r.callAt)) ?? ''
  const answer = (yes: boolean) => run(async () => {
    const r = await (await call(backend, `/api/actions/${a.id}/update-call`, { method: 'POST', json: { call: yes } })).json()
    setSaid(text(r))
    return r
  }, text).then((ok) => { if (ok) onDone() })
  if (said) return <span className="note">{said}</span>
  return (
    <>
      <span role="group" aria-label={q} className="confirm">
        <span className="ask">{q}</span>
        <span className="row">
          <button autoFocus disabled={busy} onClick={() => answer(true)}>Call</button>
          <button className="secondary" disabled={busy} onClick={() => answer(false)}>Don't call</button>
        </span>
      </span>
      <Err>{error}</Err>
    </>
  )
}

/** What the patient knows, plus a Call patient button while the slot is still ahead and no call is booked or done. */
export function UpdateLine({ a, now }: { a: Doc; now: Date }) {
  const slots = useCollection('slots')
  const calls = useCollection('calls')
  // null: not asking; '': asking; otherwise the update answered from, so the answer stays and no second call is offered until a new one lands.
  const [ask, setAsk] = useState<string | null>(null)
  const { state: s, at } = updateView(a, calls.docs, slots.docs, now)
  const slot = slots.docs?.find((x) => x.id === a.slotId)
  const ahead = ['approved', 'executed'].includes(a.status) && (when(slot?.start)?.getTime() ?? 0) > +now
  return (
    <div className="note">
      {UPDATE_TEXT[s].replace('{time}', callTime(at, now))}
      {ahead && s !== 'scheduled' && s !== 'told' && (ask === '' || ask === updateKey(a)
        ? <CallAsk a={a} kind="again" slot={slot} onDone={() => setAsk(updateKey(a))} />
        : <> <button className="link" onClick={() => setAsk('')}>Call patient</button></>)}
    </div>
  )
}
