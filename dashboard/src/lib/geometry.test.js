import { describe, expect, it } from 'vitest'
import { arcPath, curve, bezier, fmtBytes, jitter, nodeAngles, polar, segments, spiral, timeAgo } from './geometry'

describe('polar', () => {
  it('puts fraction 0 at the top and 0.25 at the right of the ring', () => {
    const top = polar(0, 100)
    expect(top.x).toBeCloseTo(500)
    expect(top.y).toBeCloseTo(400)
    const right = polar(0.25, 100)
    expect(right.x).toBeCloseTo(600)
    expect(right.y).toBeCloseTo(500)
  })
})

describe('segments', () => {
  const tokens = [[0.1, 'a'], [0.3, 'b'], [0.6, 'c'], [0.9, 'a']]

  it('assigns every arc to its own token owner when all nodes are up', () => {
    const segs = segments(tokens, new Set(['a', 'b', 'c']))
    expect(segs.map((s) => s.owner)).toEqual(['a', 'b', 'c', 'a'])
    expect(segs[0].start).toBe(0.9) // wraps around from the last token
  })

  it('hands a dead node\'s arcs to the next live node clockwise', () => {
    const segs = segments(tokens, new Set(['a', 'c']))
    expect(segs.map((s) => s.owner)).toEqual(['a', 'c', 'c', 'a'])
    expect(segs[1].origin).toBe('b') // still remembers who it originally belonged to
  })

  it('has no owner when the whole cluster is down', () => {
    expect(segments(tokens, new Set()).every((s) => s.owner === null)).toBe(true)
  })
})

describe('arcPath', () => {
  it('draws nothing for a zero-length arc and handles wrap-around', () => {
    expect(arcPath(0.2, 0.2, 100)).toBe('')
    expect(arcPath(0.9, 0.1, 100)).toMatch(/^M .* A 100 100 0 0 1 /)
    expect(arcPath(0.1, 0.8, 100)).toMatch(/ 0 1 1 /) // > half the circle uses the large-arc flag
  })
})

describe('helpers', () => {
  it('spaces nodes evenly', () => expect(nodeAngles(4)).toEqual([0, 0.25, 0.5, 0.75]))
  it('jitter is stable and bounded', () => {
    expect(jitter('deadbeef')).toBe(jitter('deadbeef'))
    for (const id of ['00000000', 'ffffffff', '12345678']) expect(Math.abs(jitter(id))).toBeLessThanOrEqual(1)
  })
  it('spiral grows outward', () => {
    const r = (p) => Math.hypot(p.dx, p.dy)
    expect(r(spiral(30))).toBeGreaterThan(r(spiral(2)))
  })
  it('bezier hits its endpoints', () => {
    const a = { x: 0, y: 0 }
    const b = { x: 100, y: 0 }
    const { q } = curve(a, b)
    expect(bezier(a, q, b, 0)).toEqual(a)
    expect(bezier(a, q, b, 1).x).toBeCloseTo(100)
  })
  it('formats bytes and ages', () => {
    expect(fmtBytes(0)).toBe('0 B')
    expect(fmtBytes(1536)).toBe('1.5 KB')
    expect(fmtBytes(5 * 1024 * 1024)).toBe('5.0 MB')
    expect(timeAgo(1000, 1000 * 1000 + 90_000)).toBe('1m')
    expect(timeAgo(1000, 1000 * 1000)).toBe('now')
  })
})
