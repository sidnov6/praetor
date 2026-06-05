import React, { useEffect, useRef } from 'react'
import { SEV, REC } from '../api.js'

// distinct colour per workstream so the "war room" reads at a glance
const WS_COLOR = {
  INTEGRITAS: '#e5484d', FISCUS: '#46a758', LEX: '#6e8bff', AGORA: '#ffb224',
  CENSUS: '#22d3ee', PEOPLE: '#f76808', CYBER: '#9a6dff', ESG: '#10b981',
  PULSE: '#ec4899', SYNTHESIS: '#eab308', TRIBUNAL: '#e7e8ea', PRAETOR: '#9a9da6',
}
const wsColor = (k) => WS_COLOR[k] || '#8b8d98'

function Roster({ roster }) {
  return (
    <div className="roster">
      {roster.map((a) => (
        <div key={a.key} className={'agentcard ' + a.status}
             style={{ '--wsc': wsColor(a.key) }}>
          <div className="ac-top">
            <span className="ac-key">{a.key}</span>
            {a.status === 'running' && <span className="ac-spin" />}
            {a.status === 'done' && <span className="ac-dot" style={{ background: SEV[a.maxSeverity]?.color || '#8b8d98' }} />}
          </div>
          <div className="ac-title">{a.title}</div>
          <div className="ac-status">
            {a.status === 'queued' && 'queued'}
            {a.status === 'running' && 'working…'}
            {a.status === 'done' && `${a.findings} finding${a.findings === 1 ? '' : 's'}`}
          </div>
        </div>
      ))}
    </div>
  )
}

function Bubble({ m }) {
  if (m.kind === 'status') return <div className="feed-status">{m.text}</div>
  if (m.kind === 'link') {
    return (
      <div className="feed-link">
        <span className="link-badge">SYNTHESIS ⇄</span>
        <span>{m.workstreams.map((w, i) => (
          <span key={w}><b style={{ color: wsColor(w) }}>{w}</b>{i < m.workstreams.length - 1 ? ' · ' : ''}</span>
        ))}</span>
        <span className="muted"> — {m.reason}</span>
      </div>
    )
  }
  if (m.kind === 'verdict') {
    const rec = REC[m.rec] || { label: m.rec, color: '#8b8d98' }
    return (
      <div className="feed-msg">
        <span className="avatar" style={{ background: WS_COLOR.TRIBUNAL, color: '#0c0d10' }}>TRB</span>
        <div className="msg-body">
          <div className="msg-who">TRIBUNAL</div>
          <div><span className="sevtag" style={{ background: rec.color }}>{rec.label}</span> {m.text}</div>
        </div>
      </div>
    )
  }
  // agent message (start / finding / gate)
  const c = wsColor(m.agent)
  return (
    <div className="feed-msg">
      <span className="avatar" style={{ background: c, color: '#0c0d10' }}>{(m.agent || '?').slice(0, 3)}</span>
      <div className="msg-body">
        <div className="msg-who" style={{ color: c }}>{m.agent}</div>
        <div>
          {m.severity && <span className="dot" style={{ background: SEV[m.severity]?.color, marginRight: 6 }} />}
          {m.text}
        </div>
      </div>
    </div>
  )
}

export default function LiveRun({ live }) {
  const feedRef = useRef(null)
  useEffect(() => {
    const el = feedRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [live.feed.length])

  const done = live.roster.filter((a) => a.status === 'done').length
  return (
    <div className="card warroom">
      <div className="wr-head">
        <span className="livedot" />
        <h2 style={{ margin: 0 }}>PRAETOR engagement live{live.target ? ` · ${live.target}` : ''}</h2>
        <span className="muted" style={{ marginLeft: 'auto' }}>
          {done}/{live.roster.length || 9} workstreams complete
        </span>
      </div>
      <Roster roster={live.roster} />
      <div className="feed" ref={feedRef}>
        {live.feed.map((m) => <Bubble key={m.id} m={m} />)}
        {!live.feed.length && <div className="muted">Spinning up the engagement…</div>}
      </div>
    </div>
  )
}
