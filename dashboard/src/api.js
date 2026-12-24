// Thin API client. The token lives in localStorage; a 401 anywhere logs the user out.

const KEY = 'hivestore_token'
let onUnauthorized = () => {}

export const session = {
  get token() {
    return localStorage.getItem(KEY)
  },
  set token(v) {
    v ? localStorage.setItem(KEY, v) : localStorage.removeItem(KEY)
  },
  onUnauthorized(fn) {
    onUnauthorized = fn
  },
}

async function request(path, { method = 'GET', body, raw } = {}) {
  const headers = {}
  if (session.token) headers.Authorization = `Bearer ${session.token}`
  if (body !== undefined && !raw) headers['Content-Type'] = 'application/json'
  const res = await fetch(path, { method, headers, body: body === undefined ? undefined : raw ? body : JSON.stringify(body) })
  if (res.status === 401 && session.token) onUnauthorized()
  if (!res.ok) {
    let detail = res.statusText
    try {
      detail = (await res.json()).detail || detail
    } catch {
      /* not json */
    }
    throw new Error(detail)
  }
  return res.status === 204 ? null : res.json()
}

export const api = {
  login: (username, password) => request('/api/auth/login', { method: 'POST', body: { username, password } }),
  register: (username, password) => request('/api/auth/register', { method: 'POST', body: { username, password } }),
  state: () => request('/api/state'),
  deleteFile: (id) => request(`/api/files/${id}`, { method: 'DELETE' }),
  sendToCold: (id) => request(`/api/files/${id}/cold`, { method: 'POST' }),
  async download(id) {
    const { url } = await request(`/api/files/${id}/link`, { method: 'POST' })
    const a = document.createElement('a') // the signed URL streams straight to disk, no blob in memory
    a.href = url
    document.body.appendChild(a)
    a.click()
    a.remove()
  },
  chaos: {
    fail: (n) => request(`/api/chaos/nodes/${n}/fail`, { method: 'POST' }),
    revive: (n) => request(`/api/chaos/nodes/${n}/revive`, { method: 'POST' }),
    corrupt: (n) => request(`/api/chaos/nodes/${n}/corrupt`, { method: 'POST' }),
    partition: (isolated) => request('/api/chaos/partition', { method: 'POST', body: { isolated } }),
    heal: () => request('/api/chaos/heal', { method: 'POST' }),
  },
  scrub: () => request('/api/maintenance/scrub', { method: 'POST' }),
  join: (id) => request(`/api/cluster/nodes/${id}/join`, { method: 'POST' }),
}

/** Streaming upload with progress (XHR is the only API that reports upload progress). */
export function uploadFile(file, { n, w }, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const q = new URLSearchParams({ name: file.name, n, w })
    xhr.open('PUT', `/api/files?${q}`)
    xhr.setRequestHeader('Authorization', `Bearer ${session.token}`)
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total)
    xhr.onload = () => {
      let data = {}
      try {
        data = JSON.parse(xhr.responseText)
      } catch {
        /* ignore */
      }
      if (xhr.status === 401) onUnauthorized()
      xhr.status >= 200 && xhr.status < 300 ? resolve(data) : reject(new Error(data.detail || `upload failed (${xhr.status})`))
    }
    xhr.onerror = () => reject(new Error('network error'))
    xhr.send(file)
  })
}

export function openEvents(onEvent, onStatus) {
  let ws
  let closed = false
  let retry
  const connect = () => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(session.token || '')}`)
    ws.onopen = () => onStatus(true)
    ws.onmessage = (m) => onEvent(JSON.parse(m.data))
    ws.onclose = () => {
      onStatus(false)
      if (!closed) retry = setTimeout(connect, 1500)
    }
  }
  connect()
  return () => {
    closed = true
    clearTimeout(retry)
    ws && ws.close()
  }
}
