import { Component, createContext, useContext, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { when } from './backend'
import type { Backend, Doc, Session } from './backend'

export type Live = { docs: Doc[] | null; failed: boolean }
export type Tab = 'Today' | 'Reports' | 'Calls' | 'Approvals' | 'Calendar' | 'Escalations'
type Ctx = {
  backend: Backend; session: Session; announce: (m: string) => void; patients: Record<string, Doc>
  data: Record<string, Live>; focus: { tab: Tab; id: string } | null; goto: (tab: Tab, id: string) => void
}
export const AppCtx = createContext<Ctx>(null as never)
export const useApp = () => useContext(AppCtx)

export const COLLECTIONS = ['patients', 'reports', 'calls', 'actions', 'escalations', 'slots']

/** One live listener per collection for the whole app, always filtered by labId. `docs` is null until the first snapshot. */
export function useLive(backend: Backend, labId: string) {
  const [data, setData] = useState<Record<string, Live>>({})
  useEffect(() => {
    const offs = COLLECTIONS.map((c) => backend.subscribe(c, labId,
      (docs) => setData((d) => ({ ...d, [c]: { docs, failed: false } })),
      () => setData((d) => ({ ...d, [c]: { docs: d[c]?.docs ?? null, failed: true } }))))
    return () => offs.forEach((f) => f())
  }, [backend, labId])
  return data
}

export const useCollection = (col: string): Live => useApp().data[col] ?? { docs: null, failed: false }

/** undefined while loading, null when missing or unreadable. */
export function useDoc(path: string[] | null) {
  const { backend } = useApp()
  const [d, setD] = useState<Doc | null | undefined>(undefined)
  const key = path?.join('/')
  useEffect(() => { setD(undefined); return path ? backend.subscribeDoc(path, setD) : undefined }, [backend, key])
  return d
}

export const patientName = (p: Record<string, Doc>, id: string) => p[id]?.name ?? 'Unknown patient'

/** The current time, refreshed every `ms`, so ages and timers stay live. */
export function useNow(ms = 30000) {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => { const t = setInterval(() => setNow(new Date()), ms); return () => clearInterval(t) }, [ms])
  return now
}

/** "12 min", "2 h 5 min", "3 d"; empty when the time is unknown. */
export function ago(v: unknown, now: Date) {
  const d = when(v)
  if (!d) return ''
  const m = Math.max(0, Math.floor((+now - +d) / 60000))
  return m < 60 ? `${m} min` : m < 1440 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${Math.floor(m / 1440)} d`
}

/** "02:41" since a time, for live calls. */
export function clock(v: unknown, now: Date) {
  const d = when(v)
  if (!d) return ''
  const s = Math.max(0, Math.floor((+now - +d) / 1000))
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}

export const sameDay = (a: Date | null, b: Date) => !!a && a.toDateString() === b.toDateString()
export const hhmm = (v: unknown) => when(v)?.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }) ?? ''
/** Time for today, day and month before that. */
export const stamp = (v: unknown, now = new Date()) =>
  sameDay(when(v), now) ? hhmm(v) : when(v)?.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) ?? ''
export const REACHED = ['completed', 'escalated']
export const FINISHED = ['completed', 'escalated', 'no_answer', 'failed']
export const LIVE = ['ringing', 'in_progress']

/** "Hemoglobin 6.4 g/dL" for the first critical test of a report, or ''. */
export function criticalTest(report: Doc | undefined) {
  const t = ((report?.tests ?? []) as Doc[]).find((x) => x.flag === 'critical')
  return t ? `${String(t.name)} ${String(t.value)}${t.unit ? ` ${String(t.unit)}` : ''}` : ''
}

/** Nearest-rank percentile; null for no samples. */
export function pct(xs: number[], p: number) {
  if (!xs.length) return null
  const s = [...xs].sort((a, b) => a - b)
  return s[Math.min(s.length - 1, Math.ceil((p / 100) * s.length) - 1)]
}

/** The report calls among these: a booking update call never tells a patient their result, so it never counts as reaching them. */
export const reportCalls = (calls: Doc[]) => calls.filter((c) => c.purpose !== 'booking')

/** Reached ÷ finished, so pending calls are not misses (the compute_metrics rule); null when nothing finished. */
export function reach(calls: Doc[]) {
  const finished = calls.filter((c) => FINISHED.includes(c.status)).length
  const reached = calls.filter((c) => REACHED.includes(c.status)).length
  return { reached, finished, rate: finished ? reached / finished : null }
}

/** Runs an API action, announces the result, shows a short error. */
export function useAction() {
  const { announce } = useApp()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function run<T>(fn: () => Promise<T>, done: string | ((result: T) => string)) {
    setBusy(true); setError('')
    try { const r = await fn(); announce(typeof done === 'string' ? done : done(r)); return true } catch (e) { const m = (e as Error).message; setError(m); announce(m); return false } finally { setBusy(false) }
  }
  return { run, busy, error }
}

/** A button that, when `ask` is set, first shows "<question> Confirm / Cancel". Focus moves to Confirm. */
export function ConfirmButton({ label, name, ask, onConfirm, disabled, secondary, link }: {
  label: string; name?: string; ask?: string; onConfirm: () => void; disabled?: boolean; secondary?: boolean; link?: boolean
}) {
  const [asking, setAsking] = useState(false)
  if (!asking) return (
    <button className={link ? 'link' : secondary ? 'secondary' : undefined} disabled={disabled} aria-label={name}
      onClick={() => (ask ? setAsking(true) : onConfirm())}>{label}</button>
  )
  return (
    <span role="group" aria-label={ask} className="confirm">
      <span className="ask">{ask}</span>
      <span className="row">
        <button autoFocus onClick={() => { setAsking(false); onConfirm() }}>Confirm {label.toLowerCase()}</button>
        <button className="secondary" onClick={() => setAsking(false)}>Cancel</button>
      </span>
    </span>
  )
}

export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    return this.state.failed
      ? <p className="err" role="alert">Error: Something went wrong showing this page. Reload the page to try again.</p>
      : this.props.children
  }
}

export const Err = ({ children }: { children: ReactNode }) => (children ? <p className="err">Error: {children}</p> : null)

/** Placeholder rows shaped like the content while the first snapshot loads; a short error if the listener fails. */
export const Loading = ({ list, what = 'this list' }: { list: Live; what?: string }) =>
  list.failed ? (
    <p className="err">Error: could not load {what}. <button className="secondary" onClick={() => location.reload()}>Try again</button></p>
  ) : list.docs ? null : (
    <div className="skeleton" aria-busy="true"><span className="sr">Loading {what}</span><i /><i /><i /></div>
  )

/** One stacked-bar chart for the dashboard: columns of segments, a legend with totals, and a table view. */
export function Bars({ title, cols, series, max, note, totals }: {
  title: string; cols: { label: string; values: number[]; current?: boolean }[]
  series: { name: string; cls: string }[]; max: number; note?: string; totals?: boolean
}) {
  const [table, setTable] = useState(false)
  const id = title.replace(/\W+/g, '-').toLowerCase()
  const total = (i: number) => cols.reduce((s, c) => s + c.values[i], 0)
  return (
    <section aria-labelledby={id} className="chart">
      <div className="chead"><h2 id={id} className="k">{title}</h2>
        <button className="link" aria-pressed={table} onClick={() => setTable(!table)}>{table ? 'Show as chart' : 'Show as table'}</button></div>
      <div className="rule">
        <div className="legend">{series.map((s, i) => <span key={s.name}><i className={s.cls} /> {s.name} {total(i)}</span>)}</div>
        {table ? (
          <div className="scroll"><table className="t small">
            <thead><tr><th scope="col"><span className="sr">Column</span></th>{series.map((s) => <th scope="col" key={s.name}>{s.name}</th>)}</tr></thead>
            <tbody>{cols.map((c) => <tr key={c.label}><th scope="row">{c.label}</th>{c.values.map((v, i) => <td key={i} className="m">{v}</td>)}</tr>)}</tbody>
          </table></div>
        ) : (
          <>
            <div className="bars" aria-hidden="true" style={{ gridTemplateColumns: `repeat(${cols.length}, minmax(0, 1fr))` }}>
              {cols.map((c) => (
                <div key={c.label} className="col" title={`${c.label}: ${series.map((s, i) => `${c.values[i]} ${s.name.toLowerCase()}`).join(', ')}`}>
                  {c.values.map((v, i) => v ? <i key={i} className={series[i].cls} style={{ height: `${(v / max) * 100}%` }} /> : null)}
                  {totals && c.values.some(Boolean) && <b className="m" style={{ bottom: `calc(${(c.values.reduce((a, b) => a + b, 0) / max) * 100}% + 4px)` }}>{c.values.reduce((a, b) => a + b, 0)}</b>}
                </div>
              ))}
            </div>
            <div className="axis m" aria-hidden="true" style={{ gridTemplateColumns: `repeat(${cols.length}, minmax(0, 1fr))` }}>
              {cols.map((c) => <span key={c.label} className={c.current ? 'cur' : undefined}>{c.label}</span>)}
            </div>
          </>
        )}
        {note && <p className="note">{note}</p>}
      </div>
    </section>
  )
}
