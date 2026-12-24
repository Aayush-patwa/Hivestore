// Pure geometry + formatting helpers for the ring visualisation (unit-tested, no React).

export const CX = 500
export const CY = 500
export const TAU = Math.PI * 2

/** Palette indexed by a node's join order, so a node keeps its colour forever. */
export const PALETTE = ['#5eead4', '#a78bfa', '#fbbf24', '#fb7185', '#60a5fa', '#34d399', '#f472b6', '#fb923c']
export const colorFor = (idx) => PALETTE[idx % PALETTE.length]

/** Fraction of the hash space (0 = top, clockwise) -> point at radius r. */
export function polar(frac, r, cx = CX, cy = CY) {
  const a = frac * TAU - Math.PI / 2
  return { x: cx + r * Math.cos(a), y: cy + r * Math.sin(a) }
}

const mod1 = (v) => ((v % 1) + 1) % 1

/** SVG arc path between two hash-space fractions (clockwise), tolerant of wrap-around. */
export function arcPath(f0, f1, r) {
  let span = f1 - f0
  if (span < 0) span += 1
  if (span <= 1e-9) return ''
  const a = polar(mod1(f0), r)
  const b = polar(mod1(f1), r)
  const large = span > 0.5 ? 1 : 0
  return `M ${a.x.toFixed(2)} ${a.y.toFixed(2)} A ${r} ${r} 0 ${large} 1 ${b.x.toFixed(2)} ${b.y.toFixed(2)}`
}

/**
 * Split the ring into one segment per virtual-node token and decide who *effectively* owns it.
 * A key belongs to the first token clockwise at-or-after it; if that token's node is down the
 * key falls through to the next live node, which is exactly how placement fails over.
 * tokens: [[pos, nodeId], ...] sorted by pos.  up: Set of live node ids.
 */
export function segments(tokens, up) {
  const n = tokens.length
  const out = []
  for (let i = 0; i < n; i++) {
    const start = i === 0 ? tokens[n - 1][0] : tokens[i - 1][0]
    const end = tokens[i][0]
    let owner = null
    for (let s = 0; s < n; s++) {
      const cand = tokens[(i + s) % n][1]
      if (up.has(cand)) {
        owner = cand
        break
      }
    }
    out.push({ start, end, origin: tokens[i][1], owner })
  }
  return out
}

/** Evenly spaced node angles around the orbit (fractions), first node at the top. */
export const nodeAngles = (count) => Array.from({ length: count }, (_, i) => i / Math.max(1, count))

/** Stable pseudo-random value in [-1, 1) from an 8-hex chunk id. */
export function jitter(id) {
  return (parseInt(id.slice(0, 6), 16) % 2000) / 1000 - 1
}

/** Golden-angle spiral offset for the i-th chunk drifting around the cold-storage cloud. */
export function spiral(i, spread = 9) {
  const a = i * 2.399963
  const r = spread * Math.sqrt(i + 1)
  return { dx: r * Math.cos(a), dy: r * Math.sin(a) * 0.62 }
}

/** Quadratic curve between two points, bowed toward the ring centre. */
export function curve(a, b, pull = 0.45, cx = CX, cy = CY) {
  const mx = (a.x + b.x) / 2
  const my = (a.y + b.y) / 2
  const qx = mx + (cx - mx) * pull
  const qy = my + (cy - my) * pull
  return { d: `M ${a.x.toFixed(1)} ${a.y.toFixed(1)} Q ${qx.toFixed(1)} ${qy.toFixed(1)} ${b.x.toFixed(1)} ${b.y.toFixed(1)}`, q: { x: qx, y: qy } }
}

/** Point on a quadratic Bezier at t (used to animate particles without SMIL). */
export function bezier(a, q, b, t) {
  const u = 1 - t
  return { x: u * u * a.x + 2 * u * t * q.x + t * t * b.x, y: u * u * a.y + 2 * u * t * q.y + t * t * b.y }
}

export function fmtBytes(n) {
  if (!n) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)))
  const v = n / 1024 ** i
  return `${v >= 100 || i === 0 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`
}

export function timeAgo(tsSeconds, nowMs = Date.now()) {
  const s = Math.max(0, Math.round(nowMs / 1000 - tsSeconds))
  if (s < 5) return 'now'
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m`
  return `${Math.floor(s / 3600)}h`
}
