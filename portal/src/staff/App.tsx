import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { when } from './backend'
import type { Backend, Doc, Session } from './backend'
import { Approvals } from './Approvals'
import { Calendar } from './Calendar'
import { Calls, CALL_TEXT } from './Calls'
import { Escalations } from './Escalations'
import { Reports } from './Reports'
import { Today } from './Today'
import { AppCtx, ErrorBoundary, LIVE, REACHED, ago, criticalTest, patientName, reportCalls, useApp, useDoc, useLive, useNow } from './ui'
import type { Tab } from './ui'

const TABS = { Today, Reports, Calls, Approvals, Calendar, Escalations }

const ICON: Record<Tab, ReactNode> = {
  Today: <><rect x="3" y="3" width="7" height="7" /><rect x="14" y="3" width="7" height="7" /><rect x="3" y="14" width="7" height="7" /><rect x="14" y="14" width="7" height="7" /></>,
  Reports: <><path d="M6 2h9l5 5v15H6z" /><path d="M14 2v6h6" /></>,
  Calls: <path d="M5 4h4l2 5-3 2a11 11 0 0 0 5 5l2-3 5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z" />,
  Approvals: <path d="M4 12l5 5L20 6" />,
  Calendar: <><rect x="3" y="5" width="18" height="16" /><path d="M3 10h18M8 3v4M16 3v4" /></>,
  Escalations: <><path d="M12 3l10 18H2z" /><path d="M12 10v5M12 18v.5" /></>,
}

/** The left rail on desktop; on a phone its tabs become a bottom bar. */
function Rail({ tab, go, onSignOut }: { tab: Tab; go: (t: Tab) => void; onSignOut: () => void }) {
  const { session, data } = useApp()
  const lab = useDoc(['labs', session.labId])
  const docs = (c: string) => data[c]?.docs ?? []
  const open = docs('escalations').filter((e) => e.status === 'open')
  const crit = open.filter((e) => e.reason === 'critical_value').length
  const badge: Partial<Record<Tab, string>> = {}
  const review = docs('reports').filter((r) => r.status === 'needs_review').length
  const live = docs('calls').filter((c) => LIVE.includes(c.status)).length
  const waiting = docs('actions').filter((a) => a.status === 'proposed').length
  if (review) badge.Reports = `${review} to review`
  if (live) badge.Calls = `${live} live`
  if (waiting) badge.Approvals = String(waiting)
  if (open.length) badge.Escalations = `${open.length} open`
  return (
    <nav className="rail" aria-label="Sections">
      <div className="brand">
        <div className="mark">MedSense</div>
        {lab?.name && <div className="lab">{String(lab.name)}</div>}
      </div>
      <div className="tabs">
        {(Object.keys(TABS) as Tab[]).map((t) => (
          <button key={t} className={t === tab ? 'tab on' : 'tab'} aria-current={t === tab ? 'page' : undefined} onClick={() => go(t)}>
            <svg viewBox="0 0 24 24" aria-hidden="true">{ICON[t]}</svg>
            <span className="name">{t}</span>
            {badge[t] && <>{' '}<span className={t === 'Escalations' && crit ? 'sr' : 'badge m'}>{badge[t]}</span></>}
            {t === 'Escalations' && crit > 0 && <>{' '}<span className="badge crit m">{crit} CRITICAL</span></>}
          </button>
        ))}
      </div>
      <div className="who">
        <div className="email">{session.email}</div>
        <div>{session.role} · lab {session.labId}</div>
        <button className="secondary" onClick={onSignOut}>Sign out</button>
      </div>
    </nav>
  )
}

/** On every page while a critical result is open: the oldest one first. */
function CriticalBanner({ tab, go }: { tab: Tab; go: (t: Tab) => void }) {
  const { data, patients } = useApp()
  const now = useNow()
  const callsOf = (e: Doc) => reportCalls(data.calls?.docs ?? []).filter((c) => c.id === e.callId || (e.reportId && c.reportId === e.reportId))
  const reachedFor = (e: Doc) => callsOf(e).some((c) => REACHED.includes(c.status))
  // Not yet reached first, then the oldest: that is the one someone has to act on.
  const crit = (data.escalations?.docs ?? []).filter((e) => e.status === 'open' && e.reason === 'critical_value')
    .sort((a, b) => Number(reachedFor(a)) - Number(reachedFor(b)) || +(when(a.createdAt) ?? 0) - +(when(b.createdAt) ?? 0))
  if (!crit.length) return null
  const e = crit[0]
  const report = data.reports?.docs?.find((r) => r.id === e.reportId)
  const calls = callsOf(e)
  const pid = report?.patientId ?? calls[0]?.patientId
  const test = criticalTest(report)
  const reached = reachedFor(e)
  const age = ago(e.createdAt, now)
  return (
    <section className="crit-banner" aria-label="Critical results">
      <strong className="word">CRITICAL</strong>
      <span className="what">
        {test ? <b className="m">{test}</b> : 'Critical value'}, {pid ? patientName(patients, pid) : 'Unknown patient'}.
        {' '}{reached ? 'Patient reached.' : 'Not yet reached.'}{age && ` Raised ${age} ago.`}
        {crit.length > 1 && ` ${crit.length - 1} more critical open.`}
      </span>
      {tab !== 'Escalations' && <button className="on-red" onClick={() => go('Escalations')}>Open escalations <span aria-hidden="true">→</span></button>}
    </section>
  )
}

export function App({ backend, session, onSignOut }: { backend: Backend; session: Session; onSignOut: () => void }) {
  const [tab, setTab] = useState<Tab>('Today')
  const [focus, setFocus] = useState<{ tab: Tab; id: string } | null>(null)
  const [message, setMessage] = useState('')
  const data = useLive(backend, session.labId)
  const patients: Record<string, Doc> = Object.fromEntries((data.patients?.docs ?? []).map((d) => [d.id, d]))
  const calls = data.calls?.docs, escs = data.escalations?.docs
  const seenCall = useRef<Record<string, string>>({})
  const seenEsc = useRef<Set<string> | null>(null)
  // These live here, not in a tab, so a change is noticed whichever tab is open and is never announced twice.
  useEffect(() => {
    if (!calls) return
    for (const c of calls) {
      const was = seenCall.current[c.id]
      if (was && was !== c.status) setMessage(`Call for ${patientName(patients, c.patientId)} is now ${(CALL_TEXT[c.status] ?? c.status).toLowerCase()}.`)
      seenCall.current[c.id] = c.status
    }
  }, [calls])
  useEffect(() => {
    if (!escs) return
    const first = seenEsc.current === null
    seenEsc.current ??= new Set()
    for (const e of escs) {
      if (!seenEsc.current.has(e.id) && !first && e.reason === 'critical_value' && e.status === 'open') setMessage('New critical escalation. Open Escalations.')
      seenEsc.current.add(e.id)
    }
  }, [escs])
  useEffect(() => {  // the toast fades after a while; the text was already read out
    if (!message) return
    const t = setTimeout(() => setMessage(''), 8000)
    return () => clearTimeout(t)
  }, [message])
  useEffect(() => { if (document.scrollingElement) document.scrollingElement.scrollTop = 0 }, [tab])
  const View = TABS[tab]
  const go = (t: Tab) => { setTab(t); setFocus(null); setMessage('') }
  return (
    <AppCtx.Provider value={{ backend, session, announce: setMessage, patients, data, focus,
      goto: (t, id) => { setTab(t); setFocus({ tab: t, id }) } }}>
      <div className="shell">
        <Rail tab={tab} go={go} onSignOut={onSignOut} />
        <div className="content">
          <CriticalBanner tab={tab} go={go} />
          <main key={tab} className="page"><ErrorBoundary key={tab}><View /></ErrorBoundary></main>
        </div>
      </div>
      <div className="live" role="status" aria-live="polite" aria-atomic="true">{message}</div>
    </AppCtx.Provider>
  )
}
