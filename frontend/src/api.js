// Thin API client. Uses relative /api paths (vite proxies to the FastAPI backend
// in dev; in production serve the build behind the same origin or set VITE_API_BASE).
const BASE = import.meta.env.VITE_API_BASE || ''

async function req(path, opts) {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    let detail = res.statusText
    try { detail = (await res.json()).detail || detail } catch { /* ignore */ }
    throw new Error(detail)
  }
  return res.json()
}

async function upload(path, formData) {
  const res = await fetch(BASE + path, { method: 'POST', body: formData })
  if (!res.ok) {
    let detail = res.statusText
    try { detail = (await res.json()).detail || detail } catch { /* ignore */ }
    throw new Error(detail)
  }
  return res.json()
}

// Stream a diligence run as Server-Sent Events, calling onEvent(ev) per event.
// Works for JSON bodies and multipart (FormData) uploads. Resolves when the
// stream ends (after the `done`/`error` event).
async function stream(path, { body, form } = {}, onEvent) {
  const opts = { method: 'POST' }
  if (form) opts.body = form
  else { opts.headers = { 'Content-Type': 'application/json' }; opts.body = JSON.stringify(body) }
  const res = await fetch(BASE + path, opts)
  if (!res.ok || !res.body) {
    let detail = res.statusText
    try { detail = (await res.json()).detail || detail } catch { /* ignore */ }
    throw new Error(detail)
  }
  const reader = res.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let i
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const frame = buf.slice(0, i); buf = buf.slice(i + 2)
      const line = frame.split('\n').find((l) => l.startsWith('data:'))
      if (!line) continue
      try { onEvent(JSON.parse(line.slice(5).trim())) } catch { /* ignore */ }
    }
  }
}

export const api = {
  health: () => req('/api/health'),
  streamCompany: (body, onEvent) => stream('/api/deals/company/stream', { body }, onEvent),
  streamTicker: (body, onEvent) => stream('/api/deals/run/stream', { body }, onEvent),
  streamUpload: (file, company, onEvent) => {
    const fd = new FormData(); fd.append('file', file); fd.append('company', company)
    return stream('/api/deals/upload/stream', { form: fd }, onEvent)
  },
  listDeals: () => req('/api/deals'),
  searchCompanies: (q) => req(`/api/companies/search?q=${encodeURIComponent(q)}&limit=8`),
  runDeal: (body) => req('/api/deals/run', { method: 'POST', body: JSON.stringify(body) }),
  runCompany: (body) => req('/api/deals/company', { method: 'POST', body: JSON.stringify(body) }),
  uploadReport: (file, company, buyer = '') => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('company', company)
    fd.append('buyer', buyer)
    return upload('/api/deals/upload', fd)
  },
  getDeal: (id) => req(`/api/deals/${id}`),
  findings: (id, q = '') => req(`/api/deals/${id}/findings${q}`),
  verdict: (id) => req(`/api/deals/${id}/verdict`),
  graph: (id) => req(`/api/deals/${id}/graph`),
  memo: (id) => req(`/api/deals/${id}/memo`),
  audit: (id) => req(`/api/deals/${id}/audit`),
  gates: (id) => req(`/api/deals/${id}/gates`),
  resolveGate: (gid, body) =>
    req(`/api/gates/${gid}/resolve`, { method: 'POST', body: JSON.stringify(body) }),
}

export const SEV = {
  critical: { label: 'Critical', color: '#e5484d', rank: 4 },
  high: { label: 'High', color: '#f76808', rank: 3 },
  medium: { label: 'Medium', color: '#ffb224', rank: 2 },
  low: { label: 'Low', color: '#3b82f6', rank: 1 },
  info: { label: 'Info', color: '#8b8d98', rank: 0 },
}

export const REC = {
  GO: { label: 'GO', color: '#46a758' },
  NO_GO: { label: 'NO-GO', color: '#e5484d' },
  CONDITIONAL: { label: 'CONDITIONAL', color: '#ffb224' },
}
