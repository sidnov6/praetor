import React, { useEffect, useState, useCallback, useRef } from 'react'
import { api } from './api.js'
import GlobeView from './components/GlobeView.jsx'
import UploadPanel from './components/UploadPanel.jsx'
import LiveRun from './components/LiveRun.jsx'
import VerdictCard from './components/VerdictCard.jsx'
import PulsePanel from './components/PulsePanel.jsx'
import Heatmap from './components/Heatmap.jsx'
import Register from './components/Register.jsx'
import EntityGraph from './components/EntityGraph.jsx'
import Valuation from './components/Valuation.jsx'
import Gates from './components/Gates.jsx'
import Audit from './components/Audit.jsx'

export default function App() {
  const [ticker, setTicker] = useState('FSLR')
  const [offline, setOffline] = useState(false)
  const [deals, setDeals] = useState([])
  const [data, setData] = useState(null)
  const [selected, setSelected] = useState(null)
  const [activeWs, setActiveWs] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [llmLive, setLlmLive] = useState(false)
  const [live, setLive] = useState(null)   // {target, roster:[], feed:[]} while a run streams
  const seqRef = useRef(0)

  const loadDeal = useCallback(async (id) => {
    const [summary, findings, verdict, graph, gates, audit] = await Promise.all([
      api.getDeal(id), api.findings(id), api.verdict(id),
      api.graph(id), api.gates(id), api.audit(id),
    ])
    setData({ summary, findings, verdict, graph, gates, audit })
    setActiveWs(null)
    return summary
  }, [])

  const refreshList = useCallback(async () => {
    try { setDeals(await api.listDeals()) } catch { /* ignore */ }
  }, [])

  useEffect(() => {
    (async () => {
      try {
        const h = await api.health(); setLlmLive(h.llm_live)
        const ds = await api.listDeals(); setDeals(ds)
      } catch (e) { setError(String(e.message || e)) }
    })()
  }, [])

  // -- live event handling: drive the "war room" from the SSE stream ----------
  const nextId = () => (seqRef.current += 1)
  const push = (msg) => setLive((L) => L && { ...L, feed: [...L.feed, { id: nextId(), ...msg }] })

  const handleEvent = (ev) => setLive((L) => {
    if (!L) return L
    if (ev.type === 'plan') {
      return { ...L, target: ev.target,
        roster: (ev.workstreams || []).map((w) => ({ key: w.key, title: w.title, status: 'queued', findings: 0, maxSeverity: 'info' })) }
    }
    if (ev.type === 'status') return { ...L, feed: [...L.feed, { id: nextId(), kind: 'status', text: ev.message }] }
    if (ev.type === 'agent_start') {
      return { ...L, roster: L.roster.map((a) => a.key === ev.workstream ? { ...a, status: 'running' } : a),
        feed: [...L.feed, { id: nextId(), agent: ev.workstream, text: `${ev.title} — ${ev.mandate || 'starting'}` }] }
    }
    if (ev.type === 'finding') {
      const roster = L.roster.map((a) => a.key === ev.workstream
        ? { ...a, findings: a.findings + 1, maxSeverity: rank(ev.severity) > rank(a.maxSeverity) ? ev.severity : a.maxSeverity } : a)
      return { ...L, roster, feed: [...L.feed, { id: nextId(), agent: ev.workstream, severity: ev.severity, text: ev.claim }] }
    }
    if (ev.type === 'agent_done') {
      return { ...L, roster: L.roster.map((a) => a.key === ev.workstream
        ? { ...a, status: 'done', findings: ev.findings, maxSeverity: ev.max_severity } : a) }
    }
    if (ev.type === 'link') return { ...L, feed: [...L.feed, { id: nextId(), kind: 'link', workstreams: ev.workstreams, reason: ev.reason }] }
    if (ev.type === 'gate') return { ...L, feed: [...L.feed, { id: nextId(), agent: 'PRAETOR', text: `⚠ Human gate raised: ${ev.reason}` }] }
    if (ev.type === 'verdict') return { ...L, feed: [...L.feed, { id: nextId(), kind: 'verdict', rec: ev.recommendation, text: ev.headline }] }
    return L
  })

  const startStream = async (label, target, streamFn) => {
    setBusy(true); setError(''); setData(null)
    setLive({ target, roster: [], feed: [{ id: nextId(), kind: 'status', text: label }] })
    let dealId = null
    try {
      await streamFn((ev) => {
        if (ev.type === 'done') { dealId = ev.deal_id }
        else if (ev.type === 'error') { throw new Error(ev.message) }
        else handleEvent(ev)
      })
      if (dealId) {
        const summary = await loadDeal(dealId)
        await refreshList()
        if (summary) {
          setLlmLive(summary.llm_live)
          const d = summary.deal
          if (d.hq_lat != null) setSelected({ name: d.target_name, lei: d.lei, city: d.hq_city, country: d.hq_country, lat: d.hq_lat, lng: d.hq_lng })
        }
      }
    } catch (e) {
      setError(String(e.message || e))
    } finally {
      setBusy(false); setLive(null)
    }
  }

  const rank = (s) => ({ info: 0, low: 1, medium: 2, high: 3, critical: 4 }[s] ?? 0)

  const runTicker = () => ticker.trim() && startStream(
    `PRAETOR is opening an SEC engagement on ${ticker.toUpperCase()}…`, ticker.toUpperCase(),
    (onEv) => api.streamTicker({ ticker: ticker.trim() }, onEv))

  const runCompany = (c) => startStream(
    `PRAETOR is screening ${c.name}…`, c.name,
    (onEv) => api.streamCompany({ name: c.name, lei: c.lei || '', city: c.city || '', country: c.country || '' }, onEv))

  const runUpload = (file, company) => startStream(
    `PRAETOR is analysing the ${company} report…`, company,
    (onEv) => api.streamUpload(file, company, onEv))

  const onResolve = async (gid, body) => {
    await api.resolveGate(gid, body)
    if (data) {
      const [gates, audit] = await Promise.all([api.gates(data.summary.deal.id), api.audit(data.summary.deal.id)])
      setData((d) => ({ ...d, gates, audit }))
    }
  }

  const deal = data?.summary?.deal
  const verdict = data?.verdict
  const workstreams = data?.summary?.workstreams || []

  return (
    <>
      <div className="topbar">
        <div className="brand">PRAETOR<small>M&A diligence · any company on Earth</small></div>
        <div className="spacer" />
        <div className="runbar">
          {deals.length > 0 && (
            <select value={deal?.id || ''} onChange={(e) => e.target.value && loadDeal(e.target.value)}>
              <option value="">— analysed deals —</option>
              {deals.map((d) => <option key={d.id} value={d.id}>{d.target_name}</option>)}
            </select>
          )}
          <input value={ticker} onChange={(e) => setTicker(e.target.value)}
                 onKeyDown={(e) => e.key === 'Enter' && runTicker()} placeholder="US ticker" size={9} />
          <label><input type="checkbox" checked={offline} onChange={(e) => setOffline(e.target.checked)} />offline</label>
          <button onClick={runTicker} disabled={busy}>{busy ? '…' : 'Run SEC'}</button>
        </div>
      </div>

      <div className="wrap">
        {error && <div className="banner">Error: {error}</div>}
        {live && <LiveRun live={live} />}

        <GlobeView deals={deals} selected={selected} onSelect={setSelected}
                   onRunCompany={runCompany} onUpload={runUpload} busy={busy} />

        <UploadPanel onUpload={runUpload} busy={busy} />

        {deal && (
          <>
            <div className="card dealhead">
              <div className="tgt">{deal.target_name}
                <span className="muted" style={{ fontSize: 14 }}> · {deal.code_name} · {deal.source_kind}</span>
              </div>
              <div className="meta">
                {deal.sector ? deal.sector + ' · ' : ''}
                {[deal.hq_city, deal.hq_country].filter(Boolean).join(', ') || deal.jurisdiction}
                {deal.lei ? ` · LEI ${deal.lei}` : ''}
              </div>
              <div className="meta" style={{ marginTop: 4 }}>{deal.description}</div>
            </div>

            <VerdictCard verdict={verdict || data.summary.verdict} />
            <PulsePanel findings={data.findings} />
            <Heatmap workstreams={workstreams} active={activeWs} onSelect={setActiveWs} />

            <div className="grid2">
              <Register findings={data.findings} activeWorkstream={activeWs} onWorkstream={setActiveWs} />
              <EntityGraph graph={data.graph} />
            </div>

            <Valuation impacts={verdict?.valuation_impacts} crossRefs={verdict?.cross_refs} />
            <Gates gates={data.gates} onResolve={onResolve} />
            <Audit events={data.audit} />

            <div className="foot">
              {data.audit?.length || 0} audit events · {llmLive ? 'live LLM' : 'offline/templated'} narration ·
              real public data (SEC · GLEIF · OFAC · GDELT · web) · not investment advice · PRAETOR drafts, humans decide.
            </div>
          </>
        )}

        {!deal && !busy && (
          <div className="card muted">
            Search a company on the globe and run screening diligence, upload your own company report,
            or run a US ticker through the SEC pipeline. Every finding is traced to a real source.
          </div>
        )}
      </div>
    </>
  )
}
