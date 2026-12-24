import { useEffect, useState } from 'react'
import { timeAgo } from '../lib/geometry'

const TONE = {
  node_down: 'bad', corruption: 'bad', upload_failed: 'bad', partition: 'bad', replica_missing: 'bad',
  node_up: 'good', node_join: 'good', partition_healed: 'good', upload_done: 'good',
  repair_copy: 'warn', failover: 'warn', chaos: 'warn', gc: 'dim', scrub_done: 'info',
  tier_demote: 'cold', tier_promote: 'cold',
}

export default function EventLog({ events }) {
  const [, tick] = useState(0)
  useEffect(() => {
    const t = setInterval(() => tick((v) => v + 1), 4000)
    return () => clearInterval(t)
  }, [])
  const shown = events.filter((e) => e.type !== 'chunk_placed')
  return (
    <section className="panel glass log">
      <h2>
        Event stream <small>{shown.length} recent</small>
      </h2>
      <div className="log-body">
        {shown.length === 0 && <p className="empty">Waiting for activity…</p>}
        {shown.map((e) => (
          <div key={e.id} className={`ev ${TONE[e.type] || 'info'}`}>
            <time>{timeAgo(e.ts)}</time>
            <span className="ev-type">{e.type.replace('_', ' ')}</span>
            <span className="ev-msg">{e.msg}</span>
          </div>
        ))}
      </div>
    </section>
  )
}
