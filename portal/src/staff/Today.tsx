import { useEffect, useRef, useState } from 'react'
import { when } from './backend'
import type { Doc } from './backend'
import { CALL_TEXT } from './Calls'
import { Bars, LIVE, REACHED, ago, clock, hhmm, patientName, pct, reach, reportCalls, sameDay, useApp, useNow } from './ui'

const still = () => typeof matchMedia !== 'function' || typeof requestAnimationFrame !== 'function' || matchMedia('(prefers-reduced-motion: reduce)').matches

/** A figure that counts up when it changes; screen readers get only the final value. */
function Num({ n, suffix = '' }: { n: number; suffix?: string }) {
  const [shown, setShown] = useState(() => (still() ? n : 0))
  const from = useRef(shown)
  useEffect(() => {
    if (still()) { setShown(n); from.current = n; return }
    const a = from.current, t0 = performance.now()
    let id = 0
    const step = (t: number) => {
      const k = Math.min(1, (t - t0) / 700)
      setShown(Math.round(a + (n - a) * (1 - (1 - k) ** 3)))
      if (k < 1) id = requestAnimationFrame(step); else from.current = n
    }
    id = requestAnimationFrame(step)
    return () => cancelAnimationFrame(id)
  }, [n])
  return <><span aria-hidden="true">{shown}{suffix}</span><span className="sr">{n}{suffix}</span></>
}

const dayOf = (c: Doc) => when(c.scheduledAt) ?? when(c.startedAt) ?? when(c.updatedAt)

/** Reach rate per day as a line; days with nothing finished leave a gap. */
function ReachWeek({ calls, now }: { calls: Doc[]; now: Date }) {
  const [table, setTable] = useState(false)
  const days = [6, 5, 4, 3, 2, 1, 0].map((back) => {
    const d = new Date(now); d.setDate(d.getDate() - back)
    const r = reach(calls.filter((c) => sameDay(dayOf(c), d)))
    return { label: back ? d.toLocaleDateString(undefined, { weekday: 'short' }) : 'Today', ...r }
  })
  const rates = days.map((d) => d.rate).filter((r): r is number => r !== null)
  const lo = Math.min(60, Math.floor(Math.min(100, ...rates.map((r) => r * 100)) / 10) * 10)
  const x = (i: number) => ((i + 0.5) / 7) * 100
  const y = (r: number) => (1 - (r * 100 - lo) / (100 - lo)) * 100
  const runs: { i: number; r: number }[][] = [[]]
  days.forEach((d, i) => (d.rate === null ? runs.push([]) : runs[runs.length - 1].push({ i, r: d.rate })))
  const pc = (r: number | null) => (r === null ? 'none finished' : `${Math.round(r * 100)}%`)
  return (
    <section aria-labelledby="rr" className="chart">
      <div className="chead"><h2 id="rr" className="k">Reach rate, last 7 days</h2>
        <button className="link" aria-pressed={table} onClick={() => setTable(!table)}>{table ? 'Show as chart' : 'Show as table'}</button></div>
      <div className="rule">
        {table ? (
          <table className="t small">
            <thead><tr><th scope="col">Day</th><th scope="col">Reached</th><th scope="col">Finished</th><th scope="col">Rate</th></tr></thead>
            <tbody>{days.map((d) => <tr key={d.label}><th scope="row">{d.label}</th><td className="m">{d.reached}</td><td className="m">{d.finished}</td><td className="m">{pc(d.rate)}</td></tr>)}</tbody>
          </table>
        ) : (
          <>
            <div className="plot line" aria-hidden="true">
              <svg viewBox="0 0 100 100" preserveAspectRatio="none">
                {runs.filter((r) => r.length > 1).map((r, k) => <polyline key={k} points={r.map((p) => `${x(p.i)},${y(p.r)}`).join(' ')} />)}
              </svg>
              {days.map((d, i) => d.rate !== null && (
                <span key={d.label} className={i === 6 ? 'dot now' : 'dot'} style={{ left: `${x(i)}%`, top: `${y(d.rate)}%` }} title={`${d.label}: ${pc(d.rate)}`}>
                  {i === 6 && <b className="m">{pc(d.rate)}</b>}
                </span>
              ))}
            </div>
            <div className="axis m" aria-hidden="true" style={{ gridTemplateColumns: 'repeat(7, minmax(0, 1fr))' }}>
              {days.map((d, i) => <span key={d.label} className={i === 6 ? 'cur' : undefined}>{d.label}</span>)}
            </div>
            <p className="sr">{days.map((d) => `${d.label} ${pc(d.rate)}`).join(', ')}</p>
          </>
        )}
        <p className="note">Scale {lo}% to 100%. Reached ÷ finished; calls still pending are not misses.</p>
      </div>
    </section>
  )
}

export function Today() {
  const { data, patients, goto } = useApp()
  const now = useNow(1000)
  const docs = (c: string) => data[c]?.docs ?? []
  const loaded = ['reports', 'calls', 'escalations', 'actions'].every((c) => data[c]?.docs)
  const failed = ['reports', 'calls', 'escalations', 'actions'].some((c) => data[c]?.failed)
  const calls = docs('calls'), reports = docs('reports')
  const critical = reports.filter((r) => r.hasCritical && r.status !== 'closed'
    && !reportCalls(calls).some((c) => c.reportId === r.id && REACHED.includes(c.status)))
  const open = docs('escalations').filter((e) => e.status === 'open')
  const openCrit = open.filter((e) => e.reason === 'critical_value').length
  const waiting = docs('actions').filter((a) => a.status === 'proposed')
    .sort((a, b) => +(when(a.createdAt) ?? 0) - +(when(b.createdAt) ?? 0))
  const review = reports.filter((r) => r.status === 'needs_review')
  const live = calls.filter((c) => LIVE.includes(c.status))
  const today = calls.filter((c) => sameDay(dayOf(c), now))
  const r = reach(reportCalls(today))
  const scheduled = today.filter((c) => c.status === 'scheduled').length

  const hours = today.map((c) => dayOf(c)!.getHours())
  const first = Math.min(8, ...hours), last = Math.max(18, ...hours)
  const cols = Array.from({ length: last - first + 1 }, (_, i) => {
    const h = first + i
    const at = reportCalls(today).filter((c) => dayOf(c)!.getHours() === h)
    const n = (s: string[]) => at.filter((c) => s.includes(c.status)).length
    return { label: String(h).padStart(2, '0'), current: h === now.getHours(), values: [n(REACHED), n(['no_answer', 'failed']), n(LIVE), n(['scheduled'])] }
  })

  const samples = today.flatMap((c) => (Array.isArray(c.latencyMs) ? c.latencyMs : [])).filter((v): v is number => typeof v === 'number')
  const timed = today.filter((c) => Array.isArray(c.latencyMs) && c.latencyMs.length).length
  const sec = (v: number | null) => (v === null ? '–' : `${(v / 1000).toFixed(2)} s`)
  const langs = [['en-hi', 'English/Hindi', 'a'], ['ta', 'Tamil', 'b'], ['ml', 'Malayalam', 'c']].map(([k, name, cls]) => ({ name, cls, n: Object.values(patients).filter((p) => p.preferredLanguage === k).length }))
  const people = langs.reduce((s, l) => s + l.n, 0)

  const tiles = [
    { n: critical.length, label: 'Critical, not yet reached', sub: critical.length ? critical.slice(0, 2).map((x) => patientName(patients, x.patientId)).join(', ') : 'None right now', to: 'Escalations' as const, red: critical.length > 0 },
    { n: open.length, label: 'Open escalations', sub: open.length ? `${openCrit} critical, ${open.length - openCrit} other` : 'Nothing open', to: 'Escalations' as const },
    { n: waiting.length, label: 'Approvals waiting', sub: waiting.length ? `Oldest ${ago(waiting[0].createdAt, now) || 'unknown'}` : 'Nothing to decide', to: 'Approvals' as const },
    { n: review.length, label: 'Reports to review', sub: review.length ? 'Values to check' : 'All read cleanly', to: 'Reports' as const },
  ]

  return (
    <div className="today">
      <header className="ph">
        <h1>Today</h1>
        <p className="meta">{now.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}, {hhmm(now)}<br />Live</p>
      </header>
      {failed && <p className="err">Error: some figures could not be loaded. <button className="secondary" onClick={() => location.reload()}>Try again</button></p>}
      <section aria-labelledby="ww">
        <h2 id="ww" className="k">Work waiting</h2>
        <div className="tiles">
          {tiles.map((t) => (
            <button key={t.label} className={t.red ? 'tile red' : 'tile'} onClick={() => goto(t.to, '')} aria-busy={!loaded}>
              <span className="fig m">{loaded ? <Num n={t.n} /> : '–'}</span>{' '}
              <span className="lab">{t.label}</span>{' '}
              <span className="sub">{loaded ? t.sub : 'Loading'}</span>
            </button>
          ))}
        </div>
      </section>
      <div className="two">
        <section aria-labelledby="lc">
          <h2 id="lc" className="k">Live calls</h2>
          <div className="rule">
            {live.map((c) => (
              <button key={c.id} className="lrow" onClick={() => goto('Calls', c.id)}>
                <span className="who">{patientName(patients, c.patientId)}</span>{' '}
                <span className={c.status === 'ringing' ? 'st ring' : 'st'}><span aria-hidden="true">● </span>{CALL_TEXT[c.status]}</span>{' '}
                <span className="m">{clock(c.status === 'ringing' ? c.updatedAt : c.startedAt ?? c.updatedAt, now)}</span>
              </button>
            ))}
            {loaded && !live.length && <p className="empty">No call is live right now. {scheduled ? `${scheduled} more scheduled today.` : ''}</p>}
          </div>
          <div className="reach">
            <span className="fig m">{r.rate === null ? '–' : <Num n={Math.round(r.rate * 100)} suffix="%" />}</span>
            <span><b>reached today</b><br /><span className="muted">{r.reached} of {r.finished} finished · {live.length} live · {scheduled} scheduled</span></span>
          </div>
        </section>
        <Bars title="Calls by hour" cols={cols} max={Math.max(1, ...cols.map((c) => c.values.reduce((a, b) => a + b, 0)))}
          series={[{ name: 'Reached', cls: 's-reach' }, { name: 'No answer', cls: 's-miss' }, { name: 'Live', cls: 's-live' }, { name: 'Scheduled', cls: 's-sched' }]} />
      </div>
      <div className="two">
        <ReachWeek calls={reportCalls(calls)} now={now} />
        <section aria-labelledby="aq">
          <h2 id="aq" className="k">Call quality today</h2>
          <div className="rule quality">
            <div><div className="big m">{sec(pct(samples, 50))}</div><b>median reply</b></div>
            <div><div className="big m">{sec(pct(samples, 95))}</div><b>95th percentile</b></div>
            <div className="wide">
              {people > 0 && (
                <div className="mix">{langs.filter((l) => l.n).map((l) => <div key={l.name} className={l.cls} style={{ width: `${(l.n / people) * 100}%` }}>{l.name} {l.n}</div>)}</div>
              )}
              <p className="note">Patients by preferred language · {samples.length ? `${samples.length} replies timed across ${timed} calls` : 'no replies timed yet today'}</p>
            </div>
          </div>
        </section>
      </div>
    </div>
  )
}
