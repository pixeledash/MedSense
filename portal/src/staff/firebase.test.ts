import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  where: vi.fn((...a: unknown[]) => ({ where: a })),
  query: vi.fn((...a: unknown[]) => ({ query: a })),
  collection: vi.fn((_db: unknown, c: string) => ({ col: c })),
  onSnapshot: vi.fn(() => () => {}),
  user: null as null | { getIdToken: () => Promise<string> },
}))
vi.mock('firebase/app', () => ({ initializeApp: () => ({}) }))
vi.mock('firebase/auth', () => ({
  getAuth: () => ({ get currentUser() { return h.user } }), connectAuthEmulator: vi.fn(), getIdTokenResult: vi.fn(),
  onAuthStateChanged: vi.fn(), signInWithEmailAndPassword: vi.fn(), signOut: vi.fn(),
}))
vi.mock('firebase/firestore', () => ({
  getFirestore: () => ({}), connectFirestoreEmulator: vi.fn(), doc: vi.fn(), where: h.where, query: h.query,
  collection: h.collection, onSnapshot: h.onSnapshot,
}))
const { backend } = await import('./firebase')

describe('firebase backend', () => {
  beforeEach(() => { vi.clearAllMocks(); h.user = null })

  it('every collection listener is filtered by the lab', () => {
    backend.subscribe('reports', 'lab-1', () => {}, () => {})
    expect(h.where).toHaveBeenCalledWith('labId', '==', 'lab-1')
    expect(h.query).toHaveBeenCalledWith({ col: 'reports' }, { where: ['labId', '==', 'lab-1'] })
  })

  it('never sends "Bearer undefined"', async () => {
    const f = vi.fn(async () => new Response('{}'))
    vi.stubGlobal('fetch', f)
    expect((await backend.request('/api/x')).status).toBe(401)
    expect(f).not.toHaveBeenCalled()
    h.user = { getIdToken: async () => 'tok' }
    await backend.request('/api/x')
    expect((f.mock.calls[0] as any)[1].headers.Authorization).toBe('Bearer tok')
  })
})
