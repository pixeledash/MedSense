import { call, fmt, when } from './backend'
import type { Doc } from './backend'
import { ConfirmButton, Err, Loading, patientName, useAction, useApp, useCollection } from './ui'

const REASON: Record<string, string> = {
  critical_value: 'CRITICAL value', asked_for_human: 'Asked for a person', distress: 'Patient distressed',
  identity_failed: 'Identity check failed', emergency: 'Emergency', consent_refused: 'Refused consent',
}

function Item({ e, reports, calls }: { e: Doc; reports: Doc[]; calls: Doc[] }) {
  const { backend, session, patients, goto } = useApp()
  const { run, busy, error } = useAction()
  // Only this lab's documents are loaded, so a missing report or call is shown as missing.
  const report = reports.find((r) => r.id === e.reportId)
  const theCall = calls.find((c) => c.id === e.callId)
  const patientId = report?.patientId ?? theCall?.patientId
  const who = patientId ? patientName(patients, patientId) : 'Unknown patient'
  const canResolve = e.status === 'open' && (e.reason !== 'critical_value' || session.role === 'supervisor')
  const label = REASON[e.reason] ?? String(e.reason)
  return (
    <li className="card">
      <h3 className={e.reason === 'critical_value' ? 'flag-critical' : ''}>{label}</h3>
      <p>Patient: {who}</p>
      <p>
        {e.reportId && (report ? <>Report {e.reportId} <button className="secondary" onClick={() => goto('Reports', e.reportId)}>View report</button> </> : <>Report {e.reportId} (not found in this lab) </>)}
        {e.callId && (theCall ? <>Call {e.callId} <button className="secondary" onClick={() => goto('Calls', e.callId)}>View call</button></> : <>Call {e.callId} (not found in this lab)</>)}
      </p>
      <p>Status: {e.status === 'open' ? 'Open' : 'Resolved'}. Raised {fmt(e.createdAt)}.</p>
      {e.status === 'open' && !canResolve && <p>Only a supervisor can resolve a critical value.</p>}
      {canResolve && (
        <ConfirmButton label="Resolve" ask={`Resolve ${label} for ${who}?`} disabled={busy}
          onConfirm={() => run(() => call(backend, `/api/escalations/${e.id}/resolve`, { method: 'POST' }), `Resolved: ${label} for ${who}.`)} />
      )}
      <Err>{error}</Err>
    </li>
  )
}

export function Escalations() {
  const list = useCollection('escalations')
  const reports = useCollection('reports').docs ?? []
  const calls = useCollection('calls').docs ?? []
  const rank = (e: Doc) => (e.status === 'open' ? 0 : 2) + (e.reason === 'critical_value' ? 0 : 1)
  const docs = [...(list.docs ?? [])].sort((a, b) => rank(a) - rank(b) || +(when(b.createdAt) ?? 0) - +(when(a.createdAt) ?? 0))
  return (
    <section aria-labelledby="eh">
      <h2 id="eh">Escalations</h2>
      <Loading list={list} />
      <ul className="cards">{docs.map((e) => <Item key={e.id} e={e} reports={reports} calls={calls} />)}</ul>
      {list.docs?.length === 0 && <p>No escalations.</p>}
    </section>
  )
}
