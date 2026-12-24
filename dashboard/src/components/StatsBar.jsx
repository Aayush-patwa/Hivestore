import { fmtBytes } from '../lib/geometry'
import { Logout } from './Icons'

function Tile({ label, value, sub, tone }) {
  return (
    <div className={`tile ${tone || ''}`}>
      <span className="tile-label">{label}</span>
      <span className="tile-value">{value}</span>
      {sub && <span className="tile-sub">{sub}</span>}
    </div>
  )
}

export default function StatsBar({ snap, live, onLogout }) {
  const s = snap.stats
  const healthTone = s.chunks_unavailable ? 'bad' : s.chunks_under_replicated ? 'warn' : 'good'
  return (
    <header className="topbar glass">
      <div className="brand">
        <span className="brand-mark" />
        <div>
          <h1>Hivestore FS</h1>
          <p>
            <span className={`dot ${live ? 'on' : ''}`} /> {live ? 'live' : 'reconnecting…'}
          </p>
        </div>
      </div>
      <div className="tiles">
        <Tile label="Nodes" value={`${s.nodes_up}/${s.nodes_total}`} sub="reachable" tone={s.nodes_up < s.nodes_total ? 'warn' : 'good'} />
        <Tile label="Replica health" value={`${s.durability}%`} sub={s.chunks_under_replicated ? `${s.chunks_under_replicated} degraded` : 'all chunks safe'} tone={healthTone} />
        <Tile label="Unique chunks" value={s.chunks_total} sub={`${s.chunks_cold} cold`} />
        <Tile label="Stored (unique)" value={fmtBytes(s.unique_bytes)} sub={`${fmtBytes(s.logical_bytes)} logical`} />
        <Tile label="Dedup" value={`${s.dedup_ratio}×`} sub="content-addressed" tone={s.dedup_ratio > 1 ? 'good' : ''} />
      </div>
      <div className="who">
        <span className="who-name">
          {snap.me.username}
          {snap.me.is_admin && <em>admin</em>}
        </span>
        <button className="btn ghost icon" onClick={onLogout} title="Sign out">
          <Logout />
        </button>
      </div>
    </header>
  )
}
