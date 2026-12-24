import { useEffect, useMemo, useRef, useState } from 'react'
import { CX, CY, arcPath, bezier, colorFor, curve, fmtBytes, jitter, nodeAngles, polar, segments, spiral } from '../lib/geometry'

const R_RING = 300 // the hash ring itself
const R_NODE = 418 // orbit of the storage nodes
const R_CHUNK = 262 // chunks sit just inside the ring, at their hash position
const CLOUD = { x: CX, y: 690 } // cold-tier cloud

const STATE_STYLE = {
  ok: { fill: '#dbe7ff', r: 3.2 },
  under: { fill: '#fbbf24', r: 4.4 },
  lost: { fill: '#ef4444', r: 5 },
  cold: { fill: '#60a5fa', r: 3.4 },
}

const ease = (t) => (t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2)

/** A glowing dot that travels along a curve (rAF-driven so it works in every browser). */
function Particle({ from, to, color, r = 3.6, dur = 900, delay = 0, pull = 0.45 }) {
  const ref = useRef(null)
  useEffect(() => {
    const { q } = curve(from, to, pull)
    const t0 = performance.now() + delay
    let raf
    const tick = (now) => {
      const t = Math.min(1, Math.max(0, (now - t0) / dur))
      const p = bezier(from, q, to, ease(t))
      const el = ref.current
      if (el) {
        el.setAttribute('cx', p.x.toFixed(1))
        el.setAttribute('cy', p.y.toFixed(1))
        el.setAttribute('opacity', t <= 0 || t >= 1 ? 0 : 1)
      }
      if (t < 1) raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  return <circle ref={ref} r={r} fill={color} opacity="0" style={{ filter: `drop-shadow(0 0 5px ${color})` }} />
}

function Ripple({ at, color, delay = 0, size = 1 }) {
  return (
    <circle
      className="ripple"
      cx={at.x}
      cy={at.y}
      r={16 * size}
      fill="none"
      stroke={color}
      strokeWidth="2.2"
      style={{ animationDelay: `${delay}ms` }}
    />
  )
}

function Effect({ fx, nodePos, colorOf }) {
  const at = (id) => nodePos[id]
  switch (fx.kind) {
    case 'place': {
      const p = polar(fx.pos, R_CHUNK)
      return (
        <g>
          <Ripple at={p} color="#ffffff" size={0.7} />
          <Particle from={{ x: CX, y: CY }} to={p} color="#ffffff" dur={420} pull={0} />
          {fx.nodes.filter(at).map((n, i) => (
            <Particle key={n} from={p} to={at(n)} color={colorOf(n)} delay={380 + i * 90} dur={850} />
          ))}
          {fx.nodes.filter(at).map((n, i) => (
            <Ripple key={`r${n}`} at={at(n)} color={colorOf(n)} delay={1100 + i * 90} size={1.6} />
          ))}
        </g>
      )
    }
    case 'copy': {
      if (!at(fx.src) || !at(fx.dst)) return null
      const col = fx.variant === 'repair' ? '#fbbf24' : '#5eead4'
      return (
        <g>
          <Particle from={at(fx.src)} to={at(fx.dst)} color={col} r={4.4} dur={1200} pull={0.7} />
          <Ripple at={at(fx.dst)} color={col} delay={1100} size={1.8} />
        </g>
      )
    }
    case 'failover':
      return (
        <g>
          {[...new Set(fx.hops.map((h) => h.node))].filter(at).map((n) => (
            <g key={n}>
              <Ripple at={at(n)} color="#34d399" size={2} />
              <Particle from={at(n)} to={{ x: CX, y: CY }} color="#34d399" dur={900} pull={0.1} />
            </g>
          ))}
        </g>
      )
    case 'corrupt': {
      const p = polar(fx.pos, R_CHUNK)
      return (
        <g>
          <Ripple at={p} color="#ef4444" size={1.4} />
          {at(fx.node) && <Ripple at={at(fx.node)} color="#ef4444" size={2} delay={150} />}
        </g>
      )
    }
    case 'node_down':
      return at(fx.node) ? (
        <g>
          <Ripple at={at(fx.node)} color="#ef4444" size={3} />
          <Ripple at={at(fx.node)} color="#ef4444" size={3} delay={250} />
        </g>
      ) : null
    case 'node_up':
      return at(fx.node) ? (
        <g>
          <Ripple at={at(fx.node)} color="#34d399" size={3} />
          <Ripple at={at(fx.node)} color="#34d399" size={3} delay={250} />
        </g>
      ) : null
    case 'tier': {
      const p = polar(fx.pos, R_CHUNK)
      return fx.dir === 'down' ? (
        <Particle from={p} to={CLOUD} color="#60a5fa" r={4.4} dur={1300} pull={0.2} />
      ) : (
        <Particle from={CLOUD} to={p} color="#fb923c" r={4.4} dur={1300} pull={0.2} />
      )
    }
    default:
      return null
  }
}

export default function RingView({ snap, selectedFileId, effects = [] }) {
  const wrap = useRef(null)
  const [hover, setHover] = useState(null)
  const { nodes, ring, chunks, stats, config } = snap

  const idxOf = useMemo(() => Object.fromEntries(nodes.map((n) => [n.id, n.idx])), [nodes])
  const colorOf = (id) => colorFor(idxOf[id] ?? 0)

  const nodePos = useMemo(() => {
    const angles = nodeAngles(nodes.length)
    return Object.fromEntries(nodes.map((n, i) => [n.id, polar(angles[i], R_NODE)]))
  }, [nodes.map((n) => n.id).join()]) // eslint-disable-line react-hooks/exhaustive-deps

  const upKey = nodes.map((n) => `${n.id}:${n.up ? 1 : 0}`).join()
  const segs = useMemo(
    () => segments(ring.tokens, new Set(nodes.filter((n) => n.up).map((n) => n.id))),
    [ring.tokens, upKey], // eslint-disable-line react-hooks/exhaustive-deps
  )

  const isSel = (c) => selectedFileId != null && c.files.includes(selectedFileId)
  const dimOthers = selectedFileId != null
  const coldChunks = chunks.filter((c) => c.tier === 'cold')
  const hotChunks = chunks.filter((c) => c.tier !== 'cold')
  const showAmbient = chunks.length <= 40 && selectedFileId == null

  const dotPos = (c) => {
    if (c.tier === 'cold') {
      const i = coldChunks.indexOf(c)
      const s = spiral(i, 7)
      return { x: CLOUD.x + s.dx, y: CLOUD.y + 6 + s.dy }
    }
    return polar(c.pos, R_CHUNK + jitter(c.id) * 9)
  }

  const health = stats.durability
  const coreState = stats.chunks_unavailable > 0 ? 'lost' : stats.chunks_under_replicated > 0 ? 'degraded' : 'ok'
  const lineChunks = hotChunks.filter((c) => isSel(c) || hover?.id === c.id || showAmbient)

  const onMove = (e, c) => {
    const box = wrap.current.getBoundingClientRect()
    setHover({ ...c, x: e.clientX - box.left, y: e.clientY - box.top })
  }

  return (
    <div className="ring-wrap" ref={wrap}>
      <svg viewBox="0 0 1000 1000" className="ring-svg" role="img" aria-label="Consistent hash ring with storage nodes and chunks">
        <defs>
          <radialGradient id="coreGrad" cx="50%" cy="45%" r="60%">
            <stop offset="0%" stopColor="#14213d" />
            <stop offset="100%" stopColor="#070b18" />
          </radialGradient>
          <radialGradient id="orbGrad" cx="35%" cy="30%" r="80%">
            <stop offset="0%" stopColor="#1a2547" />
            <stop offset="100%" stopColor="#060a16" />
          </radialGradient>
          <filter id="glow" x="-50%" y="-50%" width="200%" height="200%">
            <feGaussianBlur stdDeviation="4" result="b" />
            <feMerge>
              <feMergeNode in="b" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        {/* faint concentric guides + hash-space ticks */}
        {[120, 200, 340].map((r) => (
          <circle key={r} cx={CX} cy={CY} r={r} fill="none" stroke="rgba(130,160,255,.07)" strokeDasharray="2 7" />
        ))}
        {Array.from({ length: 64 }, (_, i) => {
          const major = i % 16 === 0
          const a = polar(i / 64, R_RING + 20)
          const b = polar(i / 64, R_RING + (major ? 34 : 26))
          return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={major ? 'rgba(180,200,255,.55)' : 'rgba(130,160,255,.22)'} strokeWidth={major ? 1.6 : 1} />
        })}
        {[['0', 0], ['¼', 0.25], ['½', 0.5], ['¾', 0.75]].map(([t, f]) => {
          const p = polar(f, R_RING + 52)
          return (
            <text key={t} x={p.x} y={p.y + 4} textAnchor="middle" className="tick-label">
              {t}
            </text>
          )
        })}

        {/* coordinator links */}
        {nodes.map((n) => {
          const p = nodePos[n.id]
          return (
            <line
              key={`l${n.id}`}
              x1={CX}
              y1={CY}
              x2={p.x}
              y2={p.y}
              stroke={n.isolated ? '#ef4444' : colorOf(n.id)}
              strokeOpacity={n.isolated ? 0.9 : n.up ? 0.1 : 0.04}
              strokeDasharray={n.isolated ? '6 8' : undefined}
              strokeWidth={n.isolated ? 2 : 1}
            />
          )
        })}
        {nodes
          .filter((n) => n.isolated)
          .map((n) => {
            const q = nodePos[n.id]
            return (
              <g key={`cut${n.id}`} transform={`translate(${(CX + q.x) / 2 - 13} ${(CY + q.y) / 2 - 13}) scale(1.1)`}>
                <circle cx="12" cy="12" r="13" fill="#05070f" stroke="#ef4444" strokeWidth="1.2" />
                <path d="M6 6a3 3 0 1 0 0 .01M6 18a3 3 0 1 0 0 .01M8.1 7.9 20 20M8.1 16.1 20 4" fill="none" stroke="#ef4444" strokeWidth="2" strokeLinecap="round" />
              </g>
            )
          })}

        {/* ownership ring: one arc per virtual node, coloured by who serves it right now */}
        <g className="ring-arcs">
          {segs.map((s, i) => {
            const d = arcPath(s.start, s.end, R_RING)
            if (!d) return null
            const col = s.owner ? colorOf(s.owner) : '#334155'
            return (
              <g key={i}>
                <path d={d} fill="none" stroke={col} strokeWidth="22" strokeOpacity={0.5 + 0.32 * (i % 2)} className="arc" />
                {s.owner !== s.origin && (
                  <path d={arcPath(s.start, s.end, R_RING - 17)} fill="none" stroke={colorOf(s.origin)} strokeWidth="3" strokeOpacity="0.9" strokeDasharray="2 3" />
                )}
              </g>
            )
          })}
        </g>

        {/* constellation lines: chunk -> each replica */}
        <g fill="none">
          {lineChunks.map((c) => {
            const p = dotPos(c)
            const sel = isSel(c)
            const hov = hover?.id === c.id
            return c.replicas
              .filter((r) => nodePos[r])
              .map((r) => {
                const down = !nodes.find((n) => n.id === r)?.up
                return (
                  <path
                    key={`${c.id}${r}`}
                    d={curve(p, nodePos[r], 0.4).d}
                    stroke={colorOf(r)}
                    strokeWidth={sel || hov ? 1.5 : 1}
                    strokeOpacity={hov ? 0.95 : sel ? 0.6 : 0.16}
                    strokeDasharray={down ? '3 5' : undefined}
                  />
                )
              })
          })}
        </g>

        {/* cold tier cloud */}
        <g className="cloud" transform={`translate(${CLOUD.x} ${CLOUD.y - 8})`}>
          <g fill="rgba(96,165,250,.10)" stroke="rgba(96,165,250,.55)" strokeWidth="1.6">
            <circle cx="-26" cy="4" r="17" />
            <circle cx="0" cy="-8" r="24" />
            <circle cx="28" cy="5" r="16" />
            <rect x="-40" y="4" width="82" height="17" rx="8" />
          </g>
          <text y="56" textAnchor="middle" className="cloud-label">
            COLD TIER · {stats.chunks_cold}
          </text>
        </g>

        {/* chunk dots */}
        <g>
          {chunks.map((c) => {
            const p = dotPos(c)
            const st = STATE_STYLE[c.state] || STATE_STYLE.ok
            const sel = isSel(c)
            return (
              <g key={c.id} className="chunk" style={{ transform: `translate(${p.x}px, ${p.y}px)` }} opacity={dimOthers && !sel ? 0.28 : 1}>
                {(c.state === 'under' || c.state === 'lost') && <circle r={st.r + 5} fill={st.fill} className="pulse-dot" />}
                <circle r={sel ? st.r + 2.4 : st.r} fill={sel ? '#7cf5d4' : st.fill} filter={sel ? 'url(#glow)' : undefined} />
                <circle r="9" fill="transparent" onMouseMove={(e) => onMove(e, c)} onMouseLeave={() => setHover(null)} />
              </g>
            )
          })}
        </g>

        {/* core: coordinator + replica health */}
        <g className={`core core-${coreState}`}>
          <circle cx={CX} cy={CY} r="84" fill="none" stroke="currentColor" strokeOpacity=".22" className="core-halo" />
          <circle cx={CX} cy={CY} r="70" fill="url(#coreGrad)" stroke="currentColor" strokeOpacity=".55" strokeWidth="1.6" />
          <text x={CX} y={CY - 22} textAnchor="middle" className="core-label">
            REPLICA HEALTH
          </text>
          <text x={CX} y={CY + 18} textAnchor="middle" className="core-big">
            {Number.isInteger(health) ? health : health.toFixed(1)}%
          </text>
          <text x={CX} y={CY + 40} textAnchor="middle" className="core-sub">
            N={config.default_n} · W={config.default_w} · {fmtBytes(config.chunk_size)} chunks
          </text>
        </g>

        {/* storage nodes */}
        {nodes.map((n) => {
          const p = nodePos[n.id]
          const col = colorOf(n.id)
          return (
            <g key={n.id} className={`orb ${n.up ? '' : 'down'} ${n.isolated ? 'iso' : ''}`} style={{ transform: `translate(${p.x}px, ${p.y}px)` }}>
              <circle r="58" fill={col} opacity={n.up ? 0.1 : 0.03} className="orb-halo" />
              <circle r="41" fill="url(#orbGrad)" stroke={col} strokeWidth="2" opacity={n.up ? 1 : 0.5} />
              <circle r="41" fill="none" stroke={col} strokeWidth="5" strokeLinecap="round" strokeDasharray={`${Math.max(0.01, n.share) * 257.6} 257.6`} transform="rotate(-90)" opacity={n.up ? 0.95 : 0.25} />
              {n.isolated && <circle r="51" fill="none" stroke="#ef4444" strokeWidth="2" strokeDasharray="5 5" className="iso-ring" />}
              <text y="-3" textAnchor="middle" className="orb-name" fill={n.up ? '#eaf0ff' : '#7b86a6'}>
                {n.id}
              </text>
              <text y="14" textAnchor="middle" className="orb-sub" fill={n.up ? col : '#ef4444'}>
                {n.isolated ? 'CUT OFF' : n.up ? `${n.chunks} chunks` : 'OFFLINE'}
              </text>
            </g>
          )
        })}

        {/* live effects */}
        <g pointerEvents="none">
          {effects.map((fx) => (
            <Effect key={fx.id} fx={fx} nodePos={nodePos} colorOf={colorOf} />
          ))}
        </g>
      </svg>

      <div className="ring-caption">
        <b>CONSISTENT HASH RING</b>
        <span>
          {ring.vnodes} virtual nodes per node · arcs show who serves each slice of the key space right now
        </span>
      </div>
      <div className="legend">
        <i style={{ background: '#dbe7ff' }} /> healthy
        <i style={{ background: '#fbbf24' }} /> under-replicated
        <i style={{ background: '#ef4444' }} /> unavailable
        <i style={{ background: '#60a5fa' }} /> cold
        <i style={{ background: '#7cf5d4' }} /> selected file
      </div>

      {hover && (
        <div className="tooltip" style={{ left: hover.x + 14, top: hover.y + 14 }}>
          <div className="tt-id">chunk {hover.id}</div>
          <div>
            {fmtBytes(hover.size)} · {hover.tier === 'cold' ? 'cold tier (object store)' : `${hover.live.length}/${hover.n} replicas live`}
          </div>
          {hover.tier === 'hot' && (
            <div className="tt-nodes">
              {hover.replicas.map((r) => (
                <span key={r} style={{ color: colorOf(r), opacity: hover.live.includes(r) ? 1 : 0.4 }}>
                  ● {r}
                </span>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
