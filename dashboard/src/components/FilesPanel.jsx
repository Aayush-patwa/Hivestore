import { useRef, useState } from 'react'
import { api, uploadFile } from '../api'
import { fmtBytes } from '../lib/geometry'
import { Cloud, Download, Trash, Upload } from './Icons'

function quorumHint(n, w) {
  if (w === 1) return 'Fastest ack. A crash right after the write can lose data until repair catches up.'
  if (w === n) return 'Strictest. Every replica must ack, so one dead node blocks writes (consistency over availability).'
  return `Balanced. Writes survive ${n - w} simultaneous node failure${n - w > 1 ? 's' : ''}.`
}

export default function FilesPanel({ snap, selectedId, onSelect, notify, run }) {
  const { config, files } = snap
  const [n, setN] = useState(Math.min(config.default_n, config.max_n))
  const [w, setW] = useState(Math.min(config.default_w, Math.min(config.default_n, config.max_n)))
  const [progress, setProgress] = useState(null)
  const [drag, setDrag] = useState(false)
  const input = useRef(null)

  const pickN = (v) => {
    setN(v)
    if (w > v) setW(v)
  }

  const send = async (file) => {
    if (!file) return
    setProgress({ name: file.name, pct: 0 })
    try {
      const res = await uploadFile(file, { n, w }, (pct) => setProgress({ name: file.name, pct }))
      const dd = res.deduped_chunks ? ` · ${res.deduped_chunks}/${res.chunks} chunks deduplicated` : ''
      notify(`Stored ${file.name} (${res.chunks} chunks${dd})`)
      onSelect(res.id)
    } catch (e) {
      notify(e.message, 'error')
    } finally {
      setProgress(null)
      if (input.current) input.current.value = ''
    }
  }

  return (
    <section className="panel glass files">
      <h2>Files</h2>

      <div
        className={`drop ${drag ? 'over' : ''} ${progress ? 'busy' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDrag(true)
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDrag(false)
          send(e.dataTransfer.files[0])
        }}
        onClick={() => !progress && input.current?.click()}
      >
        <input ref={input} type="file" hidden onChange={(e) => send(e.target.files[0])} />
        {progress ? (
          <>
            <div className="drop-title">{progress.name}</div>
            <div className="bar">
              <i style={{ width: `${Math.round(progress.pct * 100)}%` }} />
            </div>
            <div className="drop-sub">{progress.pct < 1 ? `streaming ${Math.round(progress.pct * 100)}%` : 'replicating & committing…'}</div>
          </>
        ) : (
          <>
            <Upload width={22} height={22} />
            <div className="drop-title">Drop a file or click to upload</div>
            <div className="drop-sub">split into {fmtBytes(config.chunk_size)} chunks · SHA-256 addressed</div>
          </>
        )}
      </div>

      <div className="quorum">
        <div className="q-row">
          <span>Replicas <b>N</b></span>
          <div className="chips">
            {Array.from({ length: config.max_n }, (_, i) => i + 1).map((v) => (
              <button key={v} className={v === n ? 'on' : ''} onClick={() => pickN(v)}>
                {v}
              </button>
            ))}
          </div>
        </div>
        <div className="q-row">
          <span>Write quorum <b>W</b></span>
          <div className="chips">
            {Array.from({ length: n }, (_, i) => i + 1).map((v) => (
              <button key={v} className={v === w ? 'on' : ''} onClick={() => setW(v)}>
                {v}
              </button>
            ))}
          </div>
        </div>
        <p className="hint">{quorumHint(n, w)}</p>
      </div>

      <div className="list">
        {files.length === 0 && <p className="empty">No files yet. Upload one and watch it scatter across the ring.</p>}
        {files.map((f) => (
          <div key={f.id} className={`file ${selectedId === f.id ? 'sel' : ''}`} onClick={() => onSelect(selectedId === f.id ? null : f.id)}>
            <div className="file-main">
              <span className="file-name" title={f.name}>{f.name}</span>
              <span className="file-meta">
                {fmtBytes(f.size)} · {f.chunks} chunk{f.chunks === 1 ? '' : 's'} · N{f.n}/W{f.w}
                {snap.me.is_admin && f.owner !== snap.me.username ? ` · ${f.owner}` : ''}
              </span>
            </div>
            <div className="file-actions" onClick={(e) => e.stopPropagation()}>
              <button className="btn ghost icon" title="Download" onClick={() => run(() => api.download(f.id))}>
                <Download />
              </button>
              <button className="btn ghost icon" title="Move to cold tier now" onClick={() => run(() => api.sendToCold(f.id), `${f.name} moved to cold tier`)}>
                <Cloud />
              </button>
              <button
                className="btn ghost icon danger"
                title="Delete"
                onClick={() => {
                  if (selectedId === f.id) onSelect(null)
                  run(() => api.deleteFile(f.id), `${f.name} deleted`)
                }}
              >
                <Trash />
              </button>
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}
