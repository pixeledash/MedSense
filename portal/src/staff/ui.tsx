import { Component, createContext, useContext, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import type { Backend, Doc, Session } from './backend'

export type Live = { docs: Doc[] | null; failed: boolean }
export type Tab = 'Reports' | 'Calls' | 'Approvals' | 'Escalations'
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

/** Runs an API action, announces the result, shows a short error. */
export function useAction() {
  const { announce } = useApp()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function run(fn: () => Promise<unknown>, done: string) {
    setBusy(true); setError('')
    try { await fn(); announce(done); return true } catch (e) { const m = (e as Error).message; setError(m); announce(m); return false } finally { setBusy(false) }
  }
  return { run, busy, error }
}

/** A button that, when `ask` is set, first shows "<question> Confirm / Cancel". Focus moves to Confirm. */
export function ConfirmButton({ label, name, ask, onConfirm, disabled, secondary }: {
  label: string; name?: string; ask?: string; onConfirm: () => void; disabled?: boolean; secondary?: boolean
}) {
  const [asking, setAsking] = useState(false)
  if (!asking) return (
    <button className={secondary ? 'secondary' : undefined} disabled={disabled} aria-label={name}
      onClick={() => (ask ? setAsking(true) : onConfirm())}>{label}</button>
  )
  return (
    <span role="group" aria-label={ask} className="confirm">
      <span>{ask}</span>{' '}
      <button autoFocus onClick={() => { setAsking(false); onConfirm() }}>Confirm {label.toLowerCase()}</button>{' '}
      <button className="secondary" onClick={() => setAsking(false)}>Cancel</button>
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
export const Loading = ({ list }: { list: Live }) =>
  list.failed ? <p className="err">Error: could not load this list.</p> : list.docs ? null : <p>Loading</p>
