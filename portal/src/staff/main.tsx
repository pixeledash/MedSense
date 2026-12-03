import { StrictMode, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { backend } from './firebase'
import { logOut, signIn, watchSession } from './firebase'
import { Login } from './Login'
import type { Session } from './backend'
import './styles.css'

function Root() {
  const [s, setS] = useState<Session | null | 'nolab' | undefined>(undefined)
  useEffect(() => watchSession(setS), [])
  if (s === undefined) return <p>Loading</p>
  if (s === null) return <Login onSignIn={signIn} />
  if (s === 'nolab') return (
    <main><p className="err" role="alert">Error: this account has no lab access.</p><button onClick={logOut}>Sign out</button></main>
  )
  return <App backend={backend} session={s} onSignOut={logOut} />
}

createRoot(document.getElementById('root')!).render(<StrictMode><Root /></StrictMode>)
