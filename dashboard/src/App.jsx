import { useCallback, useEffect, useRef, useState } from 'react'
import { session } from './api'
import AuthScreen from './components/AuthScreen'
import ClusterPanel from './components/ClusterPanel'
import EventLog from './components/EventLog'
import FilesPanel from './components/FilesPanel'
import RingView from './components/RingView'
import StatsBar from './components/StatsBar'
import { useHivestore } from './hooks/useHivestore'

function Dashboard({ onLogout }) {
  const { snap, events, effects, live, error, refresh } = useHivestore()
  const [selected, setSelected] = useState(null)
  const [toasts, setToasts] = useState([])
  const toastId = useRef(0)

  const notify = useCallback((text, kind = 'ok') => {
    const id = ++toastId.current
    setToasts((t) => [...t, { id, text, kind }].slice(-4))
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 4200)
  }, [])

  const run = useCallback(
    async (fn, okMsg) => {
      try {
        await fn()
        if (okMsg) notify(okMsg)
      } catch (e) {
        notify(e.message, 'error')
      } finally {
        refresh()
      }
    },
    [notify, refresh],
  )

  if (!snap) {
    return <div className="boot">{error ? `Cannot reach the coordinator: ${error}` : 'Connecting to the cluster…'}</div>
  }

  return (
    <div className="app">
      <StatsBar snap={snap} live={live} onLogout={onLogout} />
      <main className="main">
        <FilesPanel snap={snap} selectedId={selected} onSelect={setSelected} notify={notify} run={run} />
        <div className="center">
          <RingView snap={snap} selectedFileId={selected} effects={effects} />
        </div>
        <div className="side">
          <ClusterPanel snap={snap} run={run} />
          <EventLog events={events} />
        </div>
      </main>
      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`}>
            {t.text}
          </div>
        ))}
      </div>
    </div>
  )
}

export default function App() {
  const [authed, setAuthed] = useState(Boolean(session.token))
  useEffect(() => {
    session.onUnauthorized(() => {
      session.token = null
      setAuthed(false)
    })
  }, [])
  const logout = () => {
    session.token = null
    setAuthed(false)
  }
  return authed ? <Dashboard onLogout={logout} /> : <AuthScreen onAuthed={() => setAuthed(true)} />
}
