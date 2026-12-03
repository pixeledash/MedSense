import { call, fmt } from './backend'
import type { Doc } from './backend'
import { ConfirmButton, Err, Loading, patientName, useAction, useApp, useCollection } from './ui'

const BOOKING = ['book_retest', 'home_collection']
const words = (s: unknown) => String(s).replace(/_/g, ' ')

function Item({ a, slot }: { a: Doc; slot?: Doc }) {
  const { backend, patients } = useApp()
  const { run, busy, error } = useAction()
  const who = patientName(patients, a.patientId)
  const what = `${words(a.type)} for ${who}`
  const decide = (decision: 'approved' | 'rejected') => run(
    () => call(backend, `/api/actions/${a.id}/decision`, { method: 'POST', json: { decision } }),
    `${decision === 'approved' ? 'Approved' : 'Rejected'}: ${what}.`)
  const ask = (verb: string) => (a.type === 'mark_acknowledged' ? undefined : `${verb} ${what}?`)
  return (
    <li className="card">
      <h3>{what}</h3>
      {BOOKING.includes(a.type) && (
        <p>{slot ? `Slot: ${words(slot.type)}, ${fmt(slot.start)}` : 'Slot: not found, check before approving'}</p>
      )}
      {a.reason && <p>Reason: {String(a.reason)}</p>}
      <p>Proposed {fmt(a.createdAt)}</p>
      <ConfirmButton label="Approve" name={`Approve ${what}`} ask={ask('Approve')} disabled={busy} onConfirm={() => decide('approved')} />{' '}
      <ConfirmButton label="Reject" name={`Reject ${what}`} ask={ask('Reject')} disabled={busy} secondary onConfirm={() => decide('rejected')} />
      <Err>{error}</Err>
    </li>
  )
}

export function Approvals() {
  const list = useCollection('actions')
  const slots = useCollection('slots')
  const proposed = (list.docs ?? []).filter((a) => a.status === 'proposed')
  return (
    <section aria-labelledby="ah">
      <h2 id="ah">Approvals</h2>
      <Loading list={list} />
      <ul className="cards">{proposed.map((a) => <Item key={a.id} a={a} slot={slots.docs?.find((s) => s.id === a.slotId)} />)}</ul>
      {list.docs && proposed.length === 0 && <p>Nothing waiting for approval.</p>}
    </section>
  )
}
