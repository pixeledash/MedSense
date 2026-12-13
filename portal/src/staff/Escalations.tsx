import { call, when } from './backend'
import type { Doc } from './backend'
import { ConfirmButton, Err, Loading, REACHED, ago, criticalTest, hhmm, patientName, reportCalls, useAction, useApp, useCollection, useNow } from './ui'

const REASON: Record<string, string> = {
  critical_value: 'Critical value', asked_for_human: 'Asked for a person', distress: 'Patient distressed',
  identity_failed: 'Identity check failed', emergency: 'Emergency', consent_refused: 'Refused consent',
}

function Item({ e, reports, calls, now }: { e: Doc; reports: Doc[]; calls: Doc[]; now: Date }) {
  const { backend, session, patients, goto } = useApp()
  const { run, busy, error } = useAction()
  // Only this lab's documents are loaded, so a missing report or call is shown as missing.
  const report = reports.find((r) => r.id === e.reportId)
  const theCall = calls.find((c) => c.id === e.callId)
  const patientId = report?.patientId ?? theCall?.patientId
  const who = patientId ? patientName(patients, patientId) : 'Unknown patient'
  const crit = e.reason === 'critical_value'
  const canResolve = e.status === 'open' && (!crit || session.role === 'supervisor')
  const label = REASON[e.reason] ?? String(e.reason)
  const test = crit ? criticalTest(report) : ''
  const reached = reportCalls(calls).some((c) => (c.id === e.callId || (e.reportId && c.reportId === e.reportId)) && REACHED.includes(c.status))
  return (
    <li className={crit ? 'esc crit' : 'esc'}>
      <div className="it">
        <div>
          <h2 className="k">{label}</h2>
          <div className="who">{who}</div>
          {test && <div className="m">{test}</div>}
        </div>
        <div>
          <div className="big m">{(ago(e.createdAt, now) || '–').replace(/ (?=\D)/g, '\u00a0')}</div>
          <div className="muted">since raised{crit && (reached ? ' · patient reached' : ' · patient not yet reached')}</div>
        </div>
        <div>
          <div className="refs">
            {e.reportId && (report ? <><span className="m muted">Report {e.reportId}</span> <button className="link" onClick={() => goto('Reports', e.reportId)}>View report</button> </> : <span className="muted">Report {e.reportId} (not found in this lab) </span>)}
            {e.callId && (theCall ? <><span className="m muted">Call {e.callId}</span> <button className="link" onClick={() => goto('Calls', e.callId)}>View call</button></> : <span className="muted">Call {e.callId} (not found in this lab)</span>)}
          </div>
          {e.status === 'open' && !canResolve && <p className="only">Only a supervisor can resolve a critical value.</p>}
          {canResolve && (
            <ConfirmButton label="Resolve" ask={`Resolve ${label} for ${who}?`} disabled={busy}
              onConfirm={() => run(() => call(backend, `/api/escalations/${e.id}/resolve`, { method: 'POST' }), `Resolved: ${label} for ${who}.`)} />
          )}
          <Err>{error}</Err>
        </div>
      </div>
    </li>
  )
}

export function Escalations() {
  const list = useCollection('escalations')
  const reports = useCollection('reports').docs ?? []
  const calls = useCollection('calls').docs ?? []
  const { patients } = useApp()
  const now = useNow()
  const t = (e: Doc) => +(when(e.createdAt) ?? 0)
  const reached = (e: Doc) => reportCalls(calls).some((c) => (c.id === e.callId || (e.reportId && c.reportId === e.reportId)) && REACHED.includes(c.status))
  const rank = (e: Doc) => (e.reason === 'critical_value' ? (reached(e) ? 1 : 0) : 2)
  // Critical not yet reached first, then other critical, then the rest; oldest first within each.
  const open = (list.docs ?? []).filter((e) => e.status === 'open').sort((a, b) => rank(a) - rank(b) || t(a) - t(b))
  const done = (list.docs ?? []).filter((e) => e.status !== 'open').sort((a, b) => t(b) - t(a))
  const whoOf = (e: Doc) => {
    const pid = reports.find((r) => r.id === e.reportId)?.patientId ?? calls.find((c) => c.id === e.callId)?.patientId
    return pid ? patientName(patients, pid) : 'Unknown patient'
  }
  return (
    <div className="escalations">
      <header className="ph">
        <h1>Escalations</h1>
        <p className="meta">{open.length} open · critical first, then oldest</p>
      </header>
      <Loading list={list} what="escalations" />
      {!!open.length && <ul className="esc-list">{open.map((e) => <Item key={e.id} e={e} reports={reports} calls={calls} now={now} />)}</ul>}
      {list.docs && !open.length && <p className="empty"><b>No open escalations.</b> When a call needs a person, it appears here.</p>}
      {!!done.length && (
        <details className="resolved">
          <summary>Resolved ({done.length})</summary>
          {done.map((e) => (
            <p key={e.id} className="muted">{whoOf(e)} · {(REASON[e.reason] ?? String(e.reason)).toLowerCase()} · resolved{e.resolvedAt ? ` at ${hhmm(e.resolvedAt)}` : ''}</p>
          ))}
        </details>
      )}
    </div>
  )
}
