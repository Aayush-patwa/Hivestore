import { api } from '../api'
import { colorFor, fmtBytes } from '../lib/geometry'
import { Bolt, Heart, Plus, Scan, Scissors, Skull } from './Icons'

export default function ClusterPanel({ snap, run }) {
  const admin = snap.me.is_admin
  const isolated = snap.partition

  const toggleIsolation = (id) => {
    const next = isolated.includes(id) ? isolated.filter((x) => x !== id) : [...isolated, id]
    return run(() => api.chaos.partition(next))
  }

  return (
    <section className="panel glass cluster">
      <h2>
        Cluster <small>{admin ? 'chaos lab' : 'read-only'}</small>
      </h2>

      <div className="nodes">
        {snap.nodes.map((n) => {
          const status = n.isolated ? 'partitioned' : n.up ? 'up' : 'down'
          return (
            <div key={n.id} className={`node ${status}`}>
              <div className="node-head">
                <span className="swatch" style={{ background: colorFor(n.idx), boxShadow: `0 0 12px ${colorFor(n.idx)}` }} />
                <b>{n.id}</b>
                <span className={`chip ${status}`}>{status}</span>
              </div>
              <div className="node-stats">
                <span>{n.chunks} chunks</span>
                <span>{fmtBytes(n.bytes)}</span>
                <span>{n.latency_ms != null ? `${n.latency_ms} ms` : '— ms'}</span>
              </div>
              {admin && (
                <div className="node-actions">
                  {n.up ? (
                    <button className="btn mini danger" onClick={() => run(() => api.chaos.fail(n.id), `${n.id} crashed`)}>
                      <Bolt /> Crash
                    </button>
                  ) : (
                    !n.isolated && (
                      <button className="btn mini good" onClick={() => run(() => api.chaos.revive(n.id), `${n.id} restarted`)}>
                        <Heart /> Restart
                      </button>
                    )
                  )}
                  <button className="btn mini warn" disabled={!n.up} onClick={() => run(() => api.chaos.corrupt(n.id), `Bit-rot injected on ${n.id}`)}>
                    <Skull /> Bit-rot
                  </button>
                  <button className={`btn mini ${n.isolated ? 'good' : ''}`} onClick={() => toggleIsolation(n.id)}>
                    <Scissors /> {n.isolated ? 'Rejoin' : 'Isolate'}
                  </button>
                </div>
              )}
            </div>
          )
        })}
      </div>

      {admin && (
        <div className="global-actions">
          <button className="btn" onClick={() => run(() => api.scrub(), 'Scrub complete: checksums verified, repairs queued')}>
            <Scan /> Run scrub
          </button>
          {isolated.length > 0 && (
            <button className="btn good" onClick={() => run(() => api.chaos.heal(), 'Partition healed')}>
              <Scissors /> Heal partition
            </button>
          )}
          {snap.standby.map((s) => (
            <button key={s.id} className="btn primary" onClick={() => run(() => api.join(s.id), `${s.id} joined, rebalancing`)}>
              <Plus /> Add {s.id}
            </button>
          ))}
        </div>
      )}
      {!admin && <p className="hint">Chaos controls are available to the admin (first registered user).</p>}
    </section>
  )
}
