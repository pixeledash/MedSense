import { initializeApp } from 'firebase/app'
import {
  connectAuthEmulator, getAuth, getIdTokenResult, onAuthStateChanged, signInWithEmailAndPassword, signOut,
} from 'firebase/auth'
import { collection, connectFirestoreEmulator, doc, getFirestore, onSnapshot, query, where } from 'firebase/firestore'
import type { Backend, Session } from './backend'

const env = import.meta.env
const app = initializeApp({
  apiKey: env.VITE_FIREBASE_API_KEY, authDomain: env.VITE_FIREBASE_AUTH_DOMAIN,
  projectId: env.VITE_FIREBASE_PROJECT_ID, appId: env.VITE_FIREBASE_APP_ID,
})
const auth = getAuth(app)
const db = getFirestore(app)
if (env.VITE_AUTH_EMULATOR) connectAuthEmulator(auth, `http://${env.VITE_AUTH_EMULATOR}`, { disableWarnings: true })
if (env.VITE_FIRESTORE_EMULATOR) {
  const [h, p] = String(env.VITE_FIRESTORE_EMULATOR).split(':')
  connectFirestoreEmulator(db, h, Number(p))
}
const API = env.VITE_API_BASE ?? ''

export const backend: Backend = {
  subscribe: (col, labId, cb, onError) =>
    onSnapshot(query(collection(db, col), where('labId', '==', labId)),
      (s) => cb(s.docs.map((d) => ({ ...d.data(), id: d.id }))), onError),
  subscribeDoc: (path, cb) =>
    onSnapshot(doc(db, path[0], ...path.slice(1)), (s) => cb(s.exists() ? { ...s.data(), id: s.id } : null), () => cb(null)),
  async request(path, init = {}) {
    const token = await auth.currentUser?.getIdToken()
    if (!token) return new Response(null, { status: 401 })  // never send "Bearer undefined"
    return fetch(API + path, {
      method: init.method ?? 'GET',
      headers: { Authorization: `Bearer ${token}`, ...(init.json ? { 'Content-Type': 'application/json' } : {}) },
      body: init.json ? JSON.stringify(init.json) : init.body,
    })
  },
}

export const signIn = (email: string, password: string) => signInWithEmailAndPassword(auth, email, password)
export const logOut = () => signOut(auth)
export function watchSession(cb: (s: Session | null | 'nolab') => void) {
  return onAuthStateChanged(auth, async (u) => {
    if (!u) return cb(null)
    const { claims } = await getIdTokenResult(u)
    const { labId, role } = claims as { labId?: string; role?: string }
    cb(labId && role ? { email: u.email ?? '', labId, role } : 'nolab')
  })
}
