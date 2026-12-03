import { useState } from 'react'

export function Login({ onSignIn }: { onSignIn: (email: string, password: string) => Promise<unknown> }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  return (
    <main>
      <h1>MedSense Lab Portal</h1>
      <form onSubmit={async (e) => {
        e.preventDefault(); setError('')
        try { await onSignIn(email, password) } catch { setError('Could not sign in. Check your email and password.') }
      }}>
        <label>Email <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
        <label>Password <input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
        <button type="submit">Sign in</button>
        {error && <p className="err" role="alert">Error: {error}</p>}
      </form>
    </main>
  )
}
