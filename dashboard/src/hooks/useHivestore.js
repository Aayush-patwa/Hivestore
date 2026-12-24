import { useCallback, useEffect, useRef, useState } from 'react'
import { api, openEvents } from '../api'

const FX_TTL = 2600

/** Maps a server event to zero or more visual effects the ring can animate. */
export function effectsFor(ev) {
  const d = ev.data || {}
  switch (ev.type) {
    case 'chunk_placed':
      return [{ kind: 'place', pos: d.pos, nodes: d.replicas, deduped: d.deduped }]
    case 'repair_copy':
      return [{ kind: 'copy', src: d.src, dst: d.dst, pos: d.pos, variant: d.kind }]
    case 'failover':
      return [{ kind: 'failover', hops: d.hops || [] }]
    case 'corruption':
      return [{ kind: 'corrupt', node: d.node, pos: d.pos }]
    case 'node_down':
      return [{ kind: 'node_down', node: d.node }]
    case 'node_up':
    case 'node_join':
      return [{ kind: 'node_up', node: d.node }]
    case 'tier_demote':
      return [{ kind: 'tier', dir: 'down', pos: d.pos }]
    case 'tier_promote':
      return [{ kind: 'tier', dir: 'up', pos: d.pos }]
    default:
      return []
  }
}

export function useHivestore() {
  const [snap, setSnap] = useState(null)
  const [events, setEvents] = useState([])
  const [effects, setEffects] = useState([])
  const [live, setLive] = useState(false)
  const [error, setError] = useState(null)
  const timer = useRef(null)
  const fxId = useRef(0)

  const refresh = useCallback(async () => {
    try {
      setSnap(await api.state())
      setError(null)
    } catch (e) {
      setError(e.message)
    }
  }, [])

  // Coalesce bursts of "state changed" events into one fetch.
  const refreshSoon = useCallback(() => {
    clearTimeout(timer.current)
    timer.current = setTimeout(refresh, 220)
  }, [refresh])

  useEffect(() => {
    refresh()
    const poll = setInterval(refresh, 5000) // safety net if a WebSocket message is ever missed
    const close = openEvents((ev) => {
      if (ev.type === 'state') return refreshSoon()
      if (ev.msg) setEvents((prev) => [ev, ...prev].slice(0, 80))
      const fx = effectsFor(ev).map((f) => ({ ...f, id: ++fxId.current }))
      if (fx.length) {
        setEffects((prev) => [...prev, ...fx].slice(-60))
        fx.forEach((f) => setTimeout(() => setEffects((prev) => prev.filter((p) => p.id !== f.id)), FX_TTL))
      }
    }, setLive)
    return () => {
      clearInterval(poll)
      clearTimeout(timer.current)
      close()
    }
  }, [refresh, refreshSoon])

  return { snap, events, effects, live, error, refresh }
}
