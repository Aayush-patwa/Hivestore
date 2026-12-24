import { renderToString } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import ClusterPanel from '../components/ClusterPanel'
import EventLog from '../components/EventLog'
import FilesPanel from '../components/FilesPanel'
import RingView from '../components/RingView'
import StatsBar from '../components/StatsBar'
import { effectsFor } from '../hooks/useHivestore'
import degraded from './fixture-degraded.json'
import healthy from './fixture-healthy.json'

// Fixtures are real /api/state snapshots produced by the Python backend test-harness,
// so these tests break if the API shape and the UI ever drift apart.
const noop = () => {}
const count = (html, re) => (html.match(re) || []).length

describe('RingView against real backend snapshots', () => {
  it('renders every node, one arc per virtual node, and a dot per chunk', () => {
    const { snap } = healthy
    const html = renderToString(<RingView snap={snap} selectedFileId={null} effects={[]} />)
    snap.nodes.forEach((n) => expect(html).toContain(n.id))
    expect(count(html, /class="arc"/g)).toBe(snap.ring.tokens.length)
    expect(count(html, /class="chunk"/g)).toBe(snap.chunks.length)
    expect(html).toContain('REPLICA HEALTH')
    expect(html).toContain('core-ok')
  })

  it('shows degradation: offline + partitioned nodes, amber/red core, re-homed arcs', () => {
    const { snap } = degraded
    const html = renderToString(<RingView snap={snap} selectedFileId={null} effects={[]} />)
    expect(html).toContain('OFFLINE')
    expect(html).toContain('CUT OFF')
    expect(html).toMatch(/core-(degraded|lost)/)
    expect(html).toContain('stroke-dasharray="2 3"') // markers for arcs served by a stand-in node
    expect(html).toContain('stroke="#ef4444"') // vector scissors on the severed link
  })

  it('draws constellation lines only for the selected file', () => {
    const { snap } = healthy
    const id = snap.files.find((f) => f.name === 'thesis.pdf').id // a hot file; cold chunks have no replica lines
    const some = renderToString(<RingView snap={snap} selectedFileId={id} effects={[]} />)
    const none = renderToString(<RingView snap={{ ...snap, chunks: [...snap.chunks, ...snap.chunks.map((c) => ({ ...c, id: c.id + 'x' }))] }} selectedFileId={null} effects={[]} />)
    expect(count(some, /Q /g)).toBeGreaterThan(0)
    expect(count(none, /Q /g)).toBe(0) // >40 chunks and nothing selected => no ambient line clutter
  })

  it('renders effects without crashing', () => {
    const { snap } = degraded
    const fx = [
      { id: 1, kind: 'place', pos: 0.3, nodes: ['node1', 'node2'] },
      { id: 2, kind: 'copy', src: 'node1', dst: 'node2', pos: 0.1, variant: 'repair' },
      { id: 3, kind: 'failover', hops: [{ node: 'node2', hash: 'abcd1234', pos: 0.5 }] },
      { id: 4, kind: 'corrupt', node: 'node1', pos: 0.7 },
      { id: 5, kind: 'node_down', node: 'node3' },
      { id: 6, kind: 'tier', dir: 'down', pos: 0.2 },
      { id: 7, kind: 'node_up', node: 'ghost' },
    ]
    expect(() => renderToString(<RingView snap={snap} selectedFileId={null} effects={fx} />)).not.toThrow()
  })
})

describe('panels', () => {
  it('render with real data for admin', () => {
    const { snap, events } = degraded
    const run = noop
    expect(renderToString(<StatsBar snap={snap} live onLogout={noop} />)).toContain('Replica health')
    const files = renderToString(<FilesPanel snap={snap} selectedId={null} onSelect={noop} notify={noop} run={run} />)
    snap.files.forEach((f) => expect(files).toContain(f.name))
    const cluster = renderToString(<ClusterPanel snap={snap} run={run} />)
    expect(cluster).toContain('Crash')
    expect(cluster).toContain('Heal partition')
    expect(cluster).toMatch(/Add\s*(<!-- -->)?\s*node5/)
    expect(renderToString(<EventLog events={events} />)).toContain('ev ')
  })

  it('hides chaos controls from non-admins', () => {
    const snap = { ...healthy.snap, me: { ...healthy.snap.me, is_admin: false } }
    expect(renderToString(<ClusterPanel snap={snap} run={noop} />)).not.toContain('Crash')
  })
})

describe('event -> effect mapping', () => {
  it('maps backend events to visual effects', () => {
    expect(effectsFor({ type: 'chunk_placed', data: { pos: 0.1, replicas: ['a'], deduped: false } })[0].kind).toBe('place')
    expect(effectsFor({ type: 'repair_copy', data: { src: 'a', dst: 'b', pos: 0.2, kind: 'repair' } })[0].variant).toBe('repair')
    expect(effectsFor({ type: 'node_join', data: { node: 'n' } })[0].kind).toBe('node_up')
    expect(effectsFor({ type: 'tier_promote', data: { pos: 0.4 } })[0].dir).toBe('up')
    expect(effectsFor({ type: 'something_else', data: {} })).toEqual([])
  })

  it('every event type the backend emits is either animated or intentionally ignored', () => {
    const seen = new Set([...healthy.events, ...degraded.events].map((e) => e.type))
    const animated = new Set(['chunk_placed', 'repair_copy', 'failover', 'corruption', 'node_down', 'node_up', 'node_join', 'tier_demote', 'tier_promote'])
    const ignoredOnPurpose = new Set(['state', 'upload_done', 'download', 'chaos', 'partition', 'partition_healed', 'scrub_done', 'gc', 'file_deleted', 'replica_missing', 'upload_failed'])
    for (const t of seen) expect(animated.has(t) || ignoredOnPurpose.has(t), `unmapped event type: ${t}`).toBe(true)
  })
})
