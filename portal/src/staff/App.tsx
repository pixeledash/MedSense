import { useEffect, useRef, useState } from 'react'
import type { Backend, Doc, Session } from './backend'
import { Approvals } from './Approvals'
import { Calls, CALL_TEXT } from './Calls'
import { Escalations } from './Escalations'
import { Reports } from './Reports'
import { AppCtx, ErrorBoundary, patientName, useLive } from './ui'
import type { Tab } from './ui'

const TABS = { Reports, Calls, Approvals, Escalations }

export function App({ backend, session, onSignOut }: { backend: Backend; session: Session; onSignOut: () => void }) {
  const [tab, setTab] = useState<Tab>('Reports')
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
      if (was && was !== c.status) setMessage(`Call for ${patientName(patients, c.patientId)} is now ${CALL_TEXT[c.status] ?? c.status}.`)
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
  const badge: Partial<Record<Tab, string>> = {}
  const open = (escs ?? []).filter((e) => e.status === 'open').length
  const ringing = (calls ?? []).filter((c) => c.status === 'ringing').length
  if (open) badge.Escalations = `${open} open`
  if (ringing) badge.Calls = `${ringing} ringing`
  const View = TABS[tab]
  const go = (t: Tab) => { setTab(t); setFocus(null); setMessage('') }
  return (
    <AppCtx.Provider value={{ backend, session, announce: setMessage, patients, data, focus,
      goto: (t, id) => { setTab(t); setFocus({ tab: t, id }) } }}>
      <header>
        <h1>MedSense Lab Portal</h1>
        <p>{session.email} ({session.role}) at lab {session.labId}</p>
        <button className="secondary" onClick={onSignOut}>Sign out</button>
      </header>
      <nav aria-label="Sections">
        {(Object.keys(TABS) as Tab[]).map((t) => (
          <button key={t} className={t === tab ? 'tab on' : 'tab'} aria-current={t === tab ? 'page' : undefined} onClick={() => go(t)}>
            {t}{badge[t] && <>{' '}<span className="badge">{badge[t]}</span></>}
          </button>
        ))}
      </nav>
      <main><ErrorBoundary key={tab}><View /></ErrorBoundary></main>
      <div className="live" role="status" aria-live="polite" aria-atomic="true">{message}</div>
    </AppCtx.Provider>
  )
}
