import React from 'react'
import { REC, SEV } from '../api.js'

function List({ title, items }) {
  if (!items || !items.length) return null
  return (
    <div>
      <h4>{title}</h4>
      <ul>{items.map((x, i) => <li key={i}>{x}</li>)}</ul>
    </div>
  )
}

export default function VerdictCard({ verdict }) {
  if (!verdict) return null
  const rec = REC[verdict.recommendation] || { label: verdict.recommendation, color: '#8b8d98' }
  const counts = verdict.severity_counts || {}
  return (
    <div className="card">
      <h2>Verdict</h2>
      <div className="verdict">
        <div className="recbadge" style={{ background: rec.color }}>{rec.label}</div>
        <div style={{ flex: 1 }}>
          <div className="headline">{verdict.headline}</div>
          <div className="conf">Confidence {Math.round((verdict.confidence || 0) * 100)}% · {verdict.finding_count} findings</div>
        </div>
      </div>

      <div className="chips" style={{ marginTop: 14 }}>
        {Object.keys(SEV).map((k) => (
          <span className="chip" key={k}>
            <span className="dot" style={{ background: SEV[k].color }} />
            {counts[k] || 0} {SEV[k].label}
          </span>
        ))}
      </div>

      <div className="lists">
        <List title="Rationale" items={verdict.rationale} />
        <List title="Top deal-breakers / drivers" items={verdict.deal_breakers} />
        <List title="Conditions precedent" items={verdict.conditions_precedent} />
        <List title="Protections to demand" items={verdict.protections} />
        <List title="Open items" items={verdict.open_items} />
      </div>
    </div>
  )
}
