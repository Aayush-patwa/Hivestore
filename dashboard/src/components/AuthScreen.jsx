import { useState } from 'react'
import { api, session } from '../api'

export default function AuthScreen({ onAuthed }) {
  const [mode, setMode] = useState('login')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const res = await (mode === 'login' ? api.login : api.register)(username.trim(), password)
      session.token = res.token
      onAuthed(res.user)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth">
      <div className="auth-orbit" aria-hidden="true">
        <i />
        <i />
        <i />
      </div>
      <form className="auth-card glass" onSubmit={submit}>
        <div className="brand big">
          <span className="brand-mark" />
          <div>
            <h1>Hivestore FS</h1>
            <p>distributed storage you can watch think</p>
          </div>
        </div>
        <div className="seg">
          <button type="button" className={mode === 'login' ? 'on' : ''} onClick={() => setMode('login')}>
            Sign in
          </button>
          <button type="button" className={mode === 'register' ? 'on' : ''} onClick={() => setMode('register')}>
            Create account
          </button>
        </div>
        <label>
          Username
          <input value={username} onChange={(e) => setUsername(e.target.value)} autoFocus autoComplete="username" required minLength={3} />
        </label>
        <label>
          Password
          <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} required minLength={6} />
        </label>
        {error && <div className="form-error">{error}</div>}
        <button className="btn primary wide" disabled={busy}>
          {busy ? '…' : mode === 'login' ? 'Enter the cluster' : 'Create account'}
        </button>
        <p className="fine">The first account created becomes the cluster admin and unlocks the Chaos Lab.</p>
      </form>
    </div>
  )
}
