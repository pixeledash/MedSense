import { useState } from 'react'

export function Login({ onSignIn }: { onSignIn: (email: string, password: string) => Promise<unknown> }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <div className="login">
      <div className="slate">
        <div className="brand"><div className="mark">MedSense</div><div className="what">Lab portal</div></div>
        <p>Calls patients when their report is ready. Says only which tests are inside or outside the printed range. Critical results go to a person.</p>
      </div>
      <main>
        <form onSubmit={async (e) => {
          e.preventDefault(); setError(''); setBusy(true)
          try { await onSignIn(email, password) } catch { setError('Could not sign in. Check your email and password.') } finally { setBusy(false) }
        }}>
          <h1>Sign in</h1>
          <label className="field">Email <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
          <label className="field">Password <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
          <button type="submit" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
          {error && <p className="err box" role="alert">Error: {error}</p>}
          <p className="note">All patients and results here are synthetic.</p>
        </form>
      </main>
    </div>
  )
}
