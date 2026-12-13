import { useEffect, useRef, useState } from 'react'
import type { Dispatch, FormEvent, ReactNode, RefObject, SetStateAction } from 'react'
import { call, when } from './backend'
import type { Doc } from './backend'
import { BOOKING, Decide, TYPE_TEXT, words } from './Approvals'
import { ConfirmButton, Err, Loading, hhmm, patientName, sameDay, useAction, useApp, useCollection, useNow } from './ui'
import { CallAsk, UpdateLine, callable, updateKey, updateState } from './UpdateCall'

export type State = 'waiting' | 'todo' | 'done' | 'rejected'
export type Entry = { a: Doc; slot?: Doc; at: Date; timed: boolean; state: State }
type View = 'day' | 'week' | 'month'
type Sel = { k: 'slot'; id: string } | { k: 'any'; day: Date } | { k: 'add'; day: Date; time: string } | null
/** The call question after a move or an approval; `from` is the update it was answered from, so the answer stays until a new one lands. */
type Asking = { id: string; kind: 'moved' | 'approved'; from?: string } | null
type Ask = { asking: Asking; setAsking: Dispatch<SetStateAction<Asking>>; onMoved: (e: Entry, s: Doc) => void }
const NEEDS_STAFF = ['not_reached', 'not_told', 'cant_make_it']
const STATE_TEXT: Record<State, string> = { waiting: 'Waiting approval', todo: 'Approved, to do', done: 'Done', rejected: 'Rejected' }
const COUNT_TEXT: Record<State, string> = { waiting: 'waiting approval', todo: 'to do', done: 'done', rejected: 'rejected' }
const DOTS: State[] = ['waiting', 'todo', 'done'] // rejected shows on its day, not as a dot: it is not work
const SLOT_TEXT: Record<string, string> = { book_retest: 'Re-test', home_collection: 'Home collection' }
const SHORT: Record<string, string> = { book_retest: 'Re-test', home_collection: 'Home' }
const HOUR = 60 // px per hour; matches --hour in styles.css

const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate())
const addDays = (d: Date, n: number) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n)
const weekStart = (d: Date) => addDays(startOfDay(d), -((d.getDay() + 6) % 7)) // weeks start on Monday
const dayName = (d: Date) => d.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
const shortDay = (d: Date) => d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })
const startOf = (s: Doc) => +(when(s.start) ?? 0)
const free = (s: Doc) => Math.max(0, Number(s.capacity ?? 0) - Number(s.booked ?? 0))
const seats = (n: number) => `${n} ${n === 1 ? 'seat' : 'seats'}`
const slotLabel = (s: Doc) => when(s.start)?.toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) ?? ''
const pad = (n: number) => String(n).padStart(2, '0')
const isoDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
const canManage = (role: string) => role === 'supervisor' || role === 'manager' // the API refuses anyone else
const narrow = () => typeof matchMedia === 'function' && matchMedia('(max-width: 760px)').matches

/** Where an action sits: a booking at its slot time, anything else on the day it came in.
 *  Done means approved and its time has passed: nothing records whether the work itself happened. */
export function entryOf(a: Doc, slot: Doc | undefined, now: Date): Entry | null {
  const start = BOOKING.includes(a.type) ? when(slot?.start) : null
  const at = start ?? when(a.createdAt)
  if (!at) return null
  const past = start ? +at < +now : +at < +startOfDay(now) // untimed: done once its day is over
  const state: State = a.status === 'proposed' ? 'waiting' : a.status === 'rejected' ? 'rejected' : past ? 'done' : 'todo'
  return { a, slot: start ? slot : undefined, at, timed: !!start, state }
}

/** The free slots the call assistant offers next: future, a seat free, this type, earliest first, at most 5 (call_tools list_slots). */
export const offered = (slots: Doc[], type: string, now: Date) =>
  slots.filter((s) => s.type === type && startOf(s) > +now && free(s) > 0).sort((x, y) => startOf(x) - startOf(y)).slice(0, 5)

// The portal shows no API message text, so impossible choices are stopped here; a 409 then means the data changed meanwhile.
const canMove = (e: Entry, now: Date) => e.timed && (e.state === 'waiting' || e.state === 'todo') && +e.at > +now && e.a.seatHeld !== false
const canMoveTo = (e: Entry, s: Doc, now: Date) => s.type === e.a.type && s.id !== e.a.slotId && free(s) > 0 && startOf(s) > +now

/** Lays out one day's slot blocks; blocks that would overlap share the width. */
export function lanes(slots: Doc[]) {
  const sorted = [...slots].sort((x, y) => startOf(x) - startOf(y))
  const out: { s: Doc; lane: number; of: number }[] = []
  let group: typeof out = []
  let groupEnd = 0
  const close = () => { const n = Math.max(...group.map((g) => g.lane)) + 1; group.forEach((g) => { g.of = n }) }
  for (const s of sorted) {
    if (group.length && startOf(s) >= groupEnd) { close(); group = [] }
    const used = group.filter((g) => startOf(g.s) + 3600e3 > startOf(s)).map((g) => g.lane)
    let lane = 0
    while (used.includes(lane)) lane++
    const g = { s, lane, of: 1 }
    group.push(g); out.push(g)
    groupEnd = Math.max(groupEnd, startOf(s) + 3600e3) // a slot stores only its start: each block is drawn an hour long
  }
  if (group.length) close()
  return out
}

function PanelHead({ title, sub, headRef, close }: { title: string; sub?: ReactNode; headRef: RefObject<HTMLHeadingElement | null>; close?: () => void }) {
  return (
    <div className="pn-h">
      <div>
        <h2 id="cal-panel-h" ref={headRef} tabIndex={-1}>{title}</h2>
        {sub && <p className="muted">{sub}</p>}
      </div>
      {close && <button className="link" onClick={close}>Close</button>}
    </div>
  )
}

function Offered({ slots, now, open, headRef }: { slots: Doc[]; now: Date; open: (s: Doc, el: HTMLElement) => void; headRef: RefObject<HTMLHeadingElement | null> }) {
  return (
    <section className="offer" aria-labelledby="cal-panel-h">
      <PanelHead title="Offered to patients next" sub="The free slots the call assistant offers first." headRef={headRef} />
      {Object.keys(SLOT_TEXT).map((t) => {
        const list = offered(slots, t, now)
        return (
          <div key={t} className="offer-row">
            <span className="offer-t">{SLOT_TEXT[t]}</span>
            {list.length ? (
              <ul className="offer-list">{list.map((s) => (
                <li key={s.id}><button className="secondary" aria-label={`${SLOT_TEXT[t]}, ${slotLabel(s)}, ${seats(free(s))} free. Open this slot.`}
                  onClick={(ev) => open(s, ev.currentTarget)}>{slotLabel(s)}</button></li>
              ))}</ul>
            ) : <p className="warn"><b>None free.</b> Patients will be offered a doctor callback instead.</p>}
          </div>
        )
      })}
    </section>
  )
}

/** Move a waiting or upcoming booking to another free slot of the same service. */
function Move({ e, slots, now, onMoved }: { e: Entry; slots: Doc[]; now: Date; onMoved: Ask['onMoved'] }) {
  const { backend, patients } = useApp()
  const { run, busy, error } = useAction()
  const [open, setOpen] = useState(false)
  const [to, setTo] = useState('')
  const btn = useRef<HTMLButtonElement>(null)
  const was = useRef(false)
  useEffect(() => { if (was.current && !open) btn.current?.focus(); was.current = open }, [open])
  const who = patientName(patients, e.a.patientId)
  const options = slots.filter((s) => canMoveTo(e, s, now)).sort((x, y) => startOf(x) - startOf(y))
  const target = options.find((s) => s.id === to)
  const close = () => { setOpen(false); setTo('') }
  if (!open) return <button ref={btn} className="secondary" aria-label={`Move ${words(e.a.type)} for ${who}`} onClick={() => setOpen(true)}>Move</button>
  return (
    <span role="group" aria-label={`Move ${who}'s booking`} className="confirm">
      {options.length ? (
        <>
          <label className="field">New time
            <select autoFocus value={to} onChange={(ev) => setTo(ev.target.value)}>
              <option value="">Choose a free slot</option>
              {options.map((s) => <option key={s.id} value={s.id}>{slotLabel(s)}, {seats(free(s))} free</option>)}
            </select>
          </label>
          <span className="row">
            <button disabled={!target || busy} onClick={() => target && run(
              () => call(backend, `/api/actions/${e.a.id}/move`, { method: 'POST', json: { slotId: target.id } }),
              `Moved ${who} to ${slotLabel(target)}.`).then((ok) => { if (ok) { close(); onMoved(e, target) } })}>Move booking</button>
            <button className="secondary" onClick={close}>Cancel</button>
          </span>
        </>
      ) : (
        <>
          <span>No other {SLOT_TEXT[e.a.type]?.toLowerCase()} slot has a seat free.</span>
          <span className="row"><button autoFocus className="secondary" onClick={close}>Close</button></span>
        </>
      )}
      <Err>{error}</Err>
    </span>
  )
}

function Item({ e, slots, now, onDrag, ask: { asking, setAsking, onMoved } }: { e: Entry; slots: Doc[]; now: Date; onDrag?: (e: Entry | null) => void; ask: Ask }) {
  const { patients, goto } = useApp()
  const who = patientName(patients, e.a.patientId)
  const movable = canMove(e, now)
  const drag = movable && onDrag
  const q = asking?.id === e.a.id && (asking.from === undefined || asking.from === updateKey(e.a)) ? asking : null
  return (
    <li className={`ent st-${e.state}`} draggable={drag ? true : undefined}
      onDragStart={drag ? (ev) => { ev.dataTransfer?.setData('text/plain', e.a.id); if (ev.dataTransfer) ev.dataTransfer.effectAllowed = 'move'; onDrag(e) } : undefined}
      onDragEnd={drag ? () => onDrag(null) : undefined}>
      <span className="who">
        {drag && <span className="grip" aria-hidden="true">⠿</span>}
        <b>{who}</b>{' '}<span className="muted">{TYPE_TEXT[e.a.type] ?? words(e.a.type)}</span>
        {/* The name includes the patient's, since a day can list several of these links; it starts with the visible words. */}
        {e.a.callId && <>{' '}<button className="link" aria-label={`View call with ${who}`} onClick={() => goto('Calls', e.a.callId)}>View call</button></>}
      </span>
      <span className="row">
        <span className={`chip st-${e.state}`}>{STATE_TEXT[e.state]}</span>
        {e.state === 'waiting' && <Decide a={e.a} onDone={(d) => { if (d === 'approved' && BOOKING.includes(e.a.type) && callable(e.a, e.slot, now)) setAsking({ id: e.a.id, kind: 'approved' }) }} />}
        {movable && <Move e={e} slots={slots} now={now} onMoved={onMoved} />}
      </span>
      {q ? <div className="ent-call"><CallAsk a={e.a} kind={q.kind} slot={e.slot} onDone={() => { const from = updateKey(e.a); setAsking((x) => (x?.id === q.id ? { ...x, from } : x)) }} /></div>
        : e.timed && e.state === 'todo' && <div className="ent-call"><UpdateLine a={e.a} now={now} /></div>}
    </li>
  )
}

/** Change seats, or remove an empty slot: supervisors and managers only. */
function SlotTools({ s, onRemoved }: { s: Doc; onRemoved: () => void }) {
  const { backend } = useApp()
  const { run, busy, error } = useAction()
  const [editing, setEditing] = useState(false)
  const [cap, setCap] = useState(String(s.capacity ?? 1))
  const booked = Number(s.booked ?? 0)
  const what = `${SLOT_TEXT[s.type] ?? words(s.type)} slot at ${hhmm(s.start)}`
  const n = Number(cap)
  const bad = n < booked ? `${seats(booked)} booked; seats can't go below that.` : !Number.isInteger(n) || n < 1 || n > 20 ? 'Seats must be 1 to 20.' : ''
  const save = (ev: FormEvent) => {
    ev.preventDefault()
    if (!bad) run(() => call(backend, `/api/slots/${s.id}`, { method: 'PATCH', json: { capacity: n } }), `The ${what} now has ${seats(n)}.`)
      .then((ok) => ok && setEditing(false))
  }
  return (
    <div className="slot-tools">
      {editing ? (
        <form className="row" onSubmit={save}>
          <label className="field inline">Seats
            <input className="num" type="number" aria-label={`Seats for the ${what}`} min={Math.max(1, booked)} max={20} value={cap} autoFocus onChange={(ev) => setCap(ev.target.value)} />
          </label>
          <button disabled={!!bad || busy}>Save seats</button>
          <button type="button" className="secondary" onClick={() => { setEditing(false); setCap(String(s.capacity ?? 1)) }}>Cancel</button>
          {bad && <span className="note">{bad}</span>}
        </form>
      ) : (
        <>
          <button className="link" aria-label={`Change seats for the ${what}`} onClick={() => setEditing(true)}>Change seats</button>
          {booked === 0 && <ConfirmButton link label="Remove" name={`Remove the ${what}`} ask={`Remove the ${what}?`} disabled={busy}
            onConfirm={() => run(() => call(backend, `/api/slots/${s.id}`, { method: 'DELETE' }), `Removed the ${what}.`).then((ok) => ok && onRemoved())} />}
        </>
      )}
      <Err>{error}</Err>
    </div>
  )
}

function SlotPanel({ s, entries, slots, now, admin, onDrag, ask, headRef, close, onRemoved }: {
  s: Doc; entries: Entry[]; slots: Doc[]; now: Date; admin: boolean; onDrag: (e: Entry | null) => void; ask: Ask
  headRef: RefObject<HTMLHeadingElement | null>; close: () => void; onRemoved: () => void
}) {
  const start = when(s.start)!
  const past = +start <= +now
  const cap = Number(s.capacity ?? 0)
  const booked = entries.filter((e) => e.slot?.id === s.id)
  const sub = past ? `${hhmm(s.start)}, past, ${Number(s.booked ?? 0)} of ${cap} booked`
    : free(s) ? `${hhmm(s.start)}, ${free(s)} of ${seats(cap)} free` : `${hhmm(s.start)}, full, ${seats(cap)}`
  return (
    <>
      <PanelHead title={`${SLOT_TEXT[s.type] ?? words(s.type)}, ${shortDay(start)}`} sub={sub} headRef={headRef} close={close} />
      {admin && !past && <SlotTools key={`${s.id}-${s.capacity}`} s={s} onRemoved={onRemoved} /> /* its block is going: focus the panel instead */}
      {booked.length ? <ul className="ents">{booked.map((e) => <Item key={e.a.id} e={e} slots={slots} now={now} onDrag={onDrag} ask={ask} />)}</ul>
        : <p className="empty">No bookings in this slot.</p>}
      {booked.some((e) => canMove(e, now)) && <p className="note">To move a patient, drag them onto another slot, or use Move.</p>}
    </>
  )
}

function AddSlot({ day, time: t0, slots, now, headRef, close }: {
  day: Date; time: string; slots: Doc[]; now: Date; headRef: RefObject<HTMLHeadingElement | null>; close: () => void
}) {
  const { backend } = useApp()
  const { run, busy, error } = useAction()
  const [date, setDate] = useState(isoDate(day))
  const [time, setTime] = useState(t0)
  const [type, setType] = useState('book_retest')
  const [cap, setCap] = useState('2')
  const [problem, setProblem] = useState('')
  const submit = (ev: FormEvent) => {
    ev.preventDefault()
    const [y, mo, d] = date.split('-').map(Number)
    const [h, m] = time.split(':').map(Number)
    const start = new Date(y, mo - 1, d, h, m)
    const n = Number(cap)
    const p = isNaN(+start) ? 'Pick a day and time.' : +start <= +now ? 'Pick a time in the future.'
      : !Number.isInteger(n) || n < 1 || n > 20 ? 'Seats must be 1 to 20.'
      : slots.some((s) => s.type === type && startOf(s) === +start) ? 'A slot of that type already starts then.' : ''
    setProblem(p)
    if (!p) run(() => call(backend, '/api/slots', { method: 'POST', json: { start: start.toISOString(), type, capacity: n } }),
      `Added a ${SLOT_TEXT[type].toLowerCase()} slot on ${shortDay(start)} at ${hhmm(start)} with ${seats(n)}.`).then((ok) => ok && close())
  }
  return (
    <form className="add-slot" onSubmit={submit} aria-labelledby="cal-panel-h">
      <PanelHead title="Add a slot" headRef={headRef} close={close} />
      <label className="field">Day<input type="date" required value={date} onChange={(ev) => setDate(ev.target.value)} /></label>
      <label className="field">Time<input type="time" required value={time} onChange={(ev) => setTime(ev.target.value)} /></label>
      <label className="field">Service
        <select value={type} onChange={(ev) => setType(ev.target.value)}>
          {Object.entries(SLOT_TEXT).map(([v, t]) => <option key={v} value={v}>{t}</option>)}
        </select>
      </label>
      <label className="field">Seats<input className="num" type="number" required min={1} max={20} value={cap} onChange={(ev) => setCap(ev.target.value)} /></label>
      <span className="row"><button disabled={busy}>Add slot</button><button type="button" className="secondary" onClick={close}>Cancel</button></span>
      <Err>{problem || error}</Err>
    </form>
  )
}

function SlotBlock({ s, entries, now, selected, onOpen, drag, onDrop }: {
  s: Doc; entries: Entry[]; now: Date; selected: boolean; onOpen: (s: Doc, el: HTMLElement) => void
  drag: Entry | null; onDrop: (s: Doc) => void
}) {
  const start = when(s.start)!
  const past = +start <= +now
  const cap = Number(s.capacity ?? 0)
  const booked = Number(s.booked ?? 0)
  const f = free(s)
  const waiting = entries.filter((e) => e.slot?.id === s.id && e.state === 'waiting').length
  const att = entries.some((e) => e.slot?.id === s.id && NEEDS_STAFF.includes(updateState(e.a)))
  const ok = !!drag && canMoveTo(drag, s, now)
  const cls = ['blk', `svc-${s.type}`, !past && !f && 'full', past && 'past', att && 'att', selected && 'sel', drag && (ok ? 'drop-ok' : 'drop-no')].filter(Boolean).join(' ')
  const label = [`${SLOT_TEXT[s.type] ?? words(s.type)} slot, ${dayName(start)}, ${hhmm(s.start)}`,
    past ? `past, ${booked} of ${cap} booked` : f ? `${f} of ${seats(cap)} free` : `full, ${seats(cap)}`,
    waiting && `${waiting} waiting approval`, att && 'needs staff'].filter(Boolean).join(', ')
  return (
    <button className={cls} data-slot={s.id} aria-label={label} title={label} aria-expanded={selected} aria-controls="cal-panel"
      onClick={(ev) => onOpen(s, ev.currentTarget)}
      onDragOver={ok ? (ev) => { ev.preventDefault(); if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'move' } : undefined}
      onDrop={ok ? (ev) => { ev.preventDefault(); onDrop(s) } : undefined}>
      <span className="blk-t">{SHORT[s.type] ?? words(s.type)}</span>
      <span className="blk-time m">{hhmm(s.start)}</span>
      <span className="blk-s" aria-hidden="true">
        {cap <= 6 && Array.from({ length: cap }, (_, i) => <i key={i} className={i < booked ? 'on' : undefined} />)}
        <span>{past ? `${booked} booked` : f ? `${f} free` : 'Full'}</span>
      </span>
      {waiting > 0 && <span className="blk-w" aria-hidden="true">{waiting}</span>}
    </button>
  )
}

/** Day or week as a time grid: hours down the side, a column per day, slots as blocks at their times. */
function TimeGrid({ days, slots, entries, now, sel, onSlot, onAny, onAdd, onDay, drag, onDrop }: {
  days: Date[]; slots: Doc[]; entries: Entry[]; now: Date; sel: Sel
  onSlot: (s: Doc, el: HTMLElement) => void; onAny: (d: Date, el: HTMLElement) => void
  onAdd?: (d: Date, time: string) => void; onDay: (d: Date) => void; drag: Entry | null; onDrop: (s: Doc) => void
}) {
  const shown = slots.filter((s) => days.some((d) => sameDay(when(s.start), d)))
  const hrs = shown.map((s) => when(s.start)!.getHours())
  const from = Math.min(9, ...hrs)
  const to = Math.max(17, ...hrs.map((h) => h + 1))
  const height = (to - from) * HOUR
  const y = (d: Date) => (d.getHours() - from + d.getMinutes() / 60) * HOUR
  const hourText = (h: number) => new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: 'numeric' })
  const today = new Date()
  return (
    <div className={days.length > 1 ? 'tg week' : 'tg'}>
      <div className="tg-gutter" aria-hidden="true">
        <div className="tg-h" />
        <div className="tg-any"><span>Any time</span></div>
        <div className="tg-body" style={{ height }}>
          {Array.from({ length: to - from }, (_, i) => <span key={i} style={{ top: i * HOUR }}>{hourText(from + i)}</span>)}
        </div>
      </div>
      {days.map((d) => {
        const any = entries.filter((e) => !e.timed && sameDay(e.at, d))
        const waiting = any.filter((e) => e.state === 'waiting').length
        const isToday = sameDay(d, today)
        const nowY = isToday ? y(now) : -1
        const short = d.toLocaleDateString(undefined, { weekday: 'short' })
        return (
          <section key={+d} className="tg-day" aria-label={dayName(d)}>
            <div className="tg-h">
              {days.length > 1
                ? <button className={isToday ? 'tg-date is-today' : 'tg-date'} aria-label={`${dayName(d)}. Open this day.`} onClick={() => onDay(d)}>
                    <span>{short}</span><b className="m">{d.getDate()}</b></button>
                : <span className={isToday ? 'tg-date is-today' : 'tg-date'}><span>{short}</span><b className="m">{d.getDate()}</b></span>}
            </div>
            <div className="tg-any">
              {!!any.length && (
                <button className={sel?.k === 'any' && sameDay(sel.day, d) ? 'anychip sel' : 'anychip'} aria-controls="cal-panel"
                  aria-label={`${any.length} any time${waiting ? `, ${waiting} waiting approval` : ''}`} onClick={(ev) => onAny(d, ev.currentTarget)}>
                  {any.length} any time{waiting > 0 && <span className="blk-w" aria-hidden="true">{waiting}</span>}
                </button>
              )}
            </div>
            <div className={onAdd ? 'tg-body can-add' : 'tg-body'} style={{ height }}
              onClick={onAdd ? (ev) => {
                if (ev.target !== ev.currentTarget) return
                const at = from + Math.floor(((ev.clientY - ev.currentTarget.getBoundingClientRect().top) / HOUR) * 2) / 2 // to the half hour
                onAdd(d, `${pad(Math.floor(at))}:${at % 1 ? '30' : '00'}`)
              } : undefined}>
              {Array.from({ length: to - from - 1 }, (_, i) => <i key={i} className="tg-line" style={{ top: (i + 1) * HOUR }} aria-hidden="true" />)}
              {nowY >= 0 && nowY <= height && <div className="tg-now" style={{ top: nowY }} aria-hidden="true" />}
              <ol className="tg-slots">
                {lanes(shown.filter((s) => sameDay(when(s.start), d))).map(({ s, lane, of }) => (
                  <li key={s.id} style={{ top: y(when(s.start)!), height: HOUR, left: `${(lane / of) * 100}%`, width: `${100 / of}%` }}>
                    <SlotBlock s={s} entries={entries} now={now} selected={sel?.k === 'slot' && sel.id === s.id} onOpen={onSlot} drag={drag} onDrop={onDrop} />
                  </li>
                ))}
              </ol>
            </div>
          </section>
        )
      })}
    </div>
  )
}

function MonthView({ day, entries, open }: { day: Date; entries: Entry[]; open: (d: Date) => void }) {
  const first = new Date(day.getFullYear(), day.getMonth(), 1)
  const lead = (first.getDay() + 6) % 7 // weeks start on Monday
  const weeks = Math.ceil((lead + new Date(day.getFullYear(), day.getMonth() + 1, 0).getDate()) / 7)
  const days = Array.from({ length: weeks * 7 }, (_, i) => addDays(first, i - lead))
  const today = new Date()
  return (
    <>
      <table className="month">
        <thead><tr>{days.slice(0, 7).map((d) => (
          <th key={d.getDay()} scope="col"><abbr title={d.toLocaleDateString(undefined, { weekday: 'long' })}>{d.toLocaleDateString(undefined, { weekday: 'short' })}</abbr></th>
        ))}</tr></thead>
        <tbody>{Array.from({ length: weeks }, (_, w) => (
          <tr key={w}>{days.slice(w * 7, w * 7 + 7).map((d) => {
            const counts = DOTS.map((s) => [s, entries.filter((e) => e.state === s && sameDay(e.at, d)).length] as const).filter(([, n]) => n)
            const isToday = sameDay(d, today)
            return (
              <td key={+d} className={d.getMonth() === first.getMonth() ? undefined : 'out'}>
                <button className={isToday ? 'mday is-today' : 'mday'} aria-current={isToday ? 'date' : undefined} onClick={() => open(d)}
                  aria-label={[dayName(d), ...counts.map(([s, n]) => `${n} ${COUNT_TEXT[s]}`)].join(', ')}>
                  <span className="n m">{d.getDate()}</span>
                  <span className="dots" aria-hidden="true">{counts.map(([s]) => <i key={s} className={`cdot st-${s}`} />)}</span>
                </button>
              </td>
            )
          })}</tr>
        ))}</tbody>
      </table>
      <ul className="cal-legend" aria-label="Key">
        {DOTS.map((s) => <li key={s}><i className={`cdot st-${s}`} aria-hidden="true" />{STATE_TEXT[s]}</li>)}
      </ul>
    </>
  )
}

export function Calendar() {
  const { backend, patients, session } = useApp()
  const admin = canManage(session.role)
  const actions = useCollection('actions')
  const slots = useCollection('slots')
  const now = useNow()
  const [view, setView] = useState<View>(() => (narrow() ? 'day' : 'week'))
  const [day, setDay] = useState(() => startOfDay(new Date()))
  const [sel, setSel] = useState<Sel>(null)
  const [drag, setDrag] = useState<Entry | null>(null)
  // Here, not in Item: the live snapshot moves a booking to another panel, and an Item can remount before the answer.
  const [asking, setAsking] = useState<Asking>(null)
  const mover = useAction()
  const head = useRef<HTMLHeadingElement>(null)
  const panelHead = useRef<HTMLHeadingElement>(null)
  const opener = useRef<HTMLElement | null>(null)
  const picked = useRef(false)
  useEffect(() => { if (picked.current) { picked.current = false; head.current?.focus() } }, [view, day])
  // A call question that took focus in the panel keeps it.
  useEffect(() => { if (sel && !document.getElementById('cal-panel')?.contains(document.activeElement)) panelHead.current?.focus() }, [sel])
  useEffect(() => {
    if (!sel) return
    const esc = (ev: KeyboardEvent) => { if (ev.key === 'Escape') close() }
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  })

  const list = slots.docs ?? []
  const byId = new Map(list.map((s) => [s.id, s]))
  const entries = (actions.docs ?? [])
    .filter((a) => a.requiresApproval !== false || a.status === 'proposed') // automatic housekeeping is not on the calendar
    .map((a) => entryOf(a, byId.get(a.slotId), now))
    .filter((e): e is Entry => !!e)
  const selSlot = sel?.k === 'slot' ? byId.get(sel.id) : undefined
  const ws = weekStart(day)
  const days = view === 'week' ? Array.from({ length: 7 }, (_, i) => addDays(ws, i)) : [day]
  const step = (n: number) => setDay(view === 'month' ? new Date(day.getFullYear(), day.getMonth() + n, 1) : addDays(day, view === 'week' ? 7 * n : n))
  const openDay = (d: Date) => { picked.current = true; setDay(startOfDay(d)); setView('day') }
  const select = (next: Sel, el: HTMLElement | null) => { opener.current = el; setSel(next) }
  const close = () => {
    const back = opener.current?.isConnected ? opener.current : sel?.k === 'slot' ? document.querySelector<HTMLElement>(`[data-slot="${sel.id}"]`) : null
    setSel(null)
    setTimeout(() => back?.focus())
  }
  const openSlot = (s: Doc, el: HTMLElement | null) => {
    if (view === 'month') setView(narrow() ? 'day' : 'week')
    setDay(startOfDay(when(s.start)!))
    select({ k: 'slot', id: s.id }, el)
  }
  // The booking leaves the open slot: the panel follows it, and a to-do booking asks whether to call the patient.
  const onMoved = (e: Entry, s: Doc) => {
    openSlot(s, null)
    if (e.state === 'todo') setAsking({ id: e.a.id, kind: 'moved' })
  }
  const ask: Ask = { asking, setAsking, onMoved }
  const drop = (s: Doc) => {
    const e = drag
    setDrag(null)
    if (!e || !canMoveTo(e, s, now)) return
    const who = patientName(patients, e.a.patientId)
    mover.run(() => call(backend, `/api/actions/${e.a.id}/move`, { method: 'POST', json: { slotId: s.id } }),
      `Moved ${who} to ${slotLabel(s)}.`).then((ok) => { if (ok) onMoved(e, s) })
  }
  const title = view === 'day' ? dayName(day) : view === 'month' ? day.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
    : `${shortDay(ws)} – ${addDays(ws, 6).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })}`
  const addAt = (d: Date, time: string) => select({ k: 'add', day: d, time }, null)
  return (
    <div className="calendar">
      <header className="ph">
        <h1>Calendar</h1>
        <p className="meta">Lab slots and the approvals in them.<br />Callbacks and complaints sit on the day they came in.</p>
      </header>
      <div className="cal-bar">
        <div className="row">
          <button className="secondary" onClick={() => setDay(startOfDay(new Date()))}>Today</button>
          <button className="secondary icon" aria-label={`Previous ${view}`} onClick={() => step(-1)}>←</button>
          <button className="secondary icon" aria-label={`Next ${view}`} onClick={() => step(1)}>→</button>
          <h2 ref={head} tabIndex={-1} className="cal-h" aria-live="polite">{title}</h2>
        </div>
        <div className="row">
          {admin && view !== 'month' && <button className="secondary" onClick={(ev) => select({ k: 'add', day: view === 'day' ? day : sameDay(ws, weekStart(new Date())) ? startOfDay(new Date()) : ws, time: '10:00' }, ev.currentTarget)}>Add a slot</button>}
          <div className="seg" role="group" aria-label="View">
            {(['day', 'week', 'month'] as View[]).map((v) => (
              <button key={v} aria-pressed={view === v} onClick={() => setView(v)}>{v[0].toUpperCase() + v.slice(1)}</button>
            ))}
          </div>
        </div>
      </div>
      <Loading list={actions} what="approvals" />
      {actions.docs && (view === 'month' ? <MonthView day={day} entries={entries} open={openDay} /> : (
        <div className="cal-main">
          <div>
            <TimeGrid days={days} slots={list} entries={entries} now={now} sel={sel} onDay={openDay} drag={drag} onDrop={drop}
              onSlot={(s, el) => select({ k: 'slot', id: s.id }, el)} onAny={(d, el) => select({ k: 'any', day: d }, el)}
              onAdd={admin ? addAt : undefined} />
            <ul className="cal-legend" aria-label="Key">
              <li><i className="sw svc-book_retest" aria-hidden="true" />Re-test</li>
              <li><i className="sw svc-home_collection" aria-hidden="true" />Home collection</li>
              <li><i className="sw full" aria-hidden="true" />Full</li>
              <li><span className="blk-w" aria-hidden="true">1</span>Waiting approval</li>
              <li><i className="sw att" aria-hidden="true" />Needs staff</li>
              {admin && <li>Click an empty time to add a slot.</li>}
            </ul>
          </div>
          <aside id="cal-panel" className="cal-panel" aria-label="Details">
            <Err>{mover.error}</Err>
            {selSlot ? <SlotPanel s={selSlot} entries={entries} slots={list} now={now} admin={admin} onDrag={setDrag} ask={ask} headRef={panelHead} close={close}
                onRemoved={() => { setSel(null); setTimeout(() => panelHead.current?.focus()) }} />
              : sel?.k === 'any' ? (
                <>
                  <PanelHead title={`Any time, ${shortDay(sel.day)}`} sub="Callbacks and complaints, on the day they came in." headRef={panelHead} close={close} />
                  <ul className="ents">{entries.filter((e) => !e.timed && sameDay(e.at, sel.day)).sort((x, y) => +x.at - +y.at)
                    .map((e) => <Item key={e.a.id} e={e} slots={list} now={now} ask={ask} />)}</ul>
                </>
              )
              : sel?.k === 'add' ? <AddSlot key={`${+sel.day}-${sel.time}`} day={sel.day} time={sel.time} slots={list} now={now} headRef={panelHead} close={close} />
              : <Offered slots={list} now={now} open={openSlot} headRef={panelHead} />}
          </aside>
        </div>
      ))}
    </div>
  )
}
