import React from 'react'
import { SEV } from '../api.js'

const RATING_COLOR = {
  strong: '#46a758', stable: '#3b82f6', watch: '#ffb224', distressed: '#e5484d',
}

// PULSE: the live web-search "is the company healthy right now?" factor.
export default function PulsePanel({ findings }) {
  const pulse = (findings || []).find((f) => f.workstream === 'PULSE')
  if (!pulse) return null
  const tag = (pulse.tags || []).find((t) => t.startsWith('rating:'))
  const rating = tag ? tag.split(':')[1] : null
  const color = (rating && RATING_COLOR[rating]) || SEV[pulse.severity]?.color || '#8b8d98'
  const sources = (pulse.source_refs || []).filter((r) => r.url)

  return (
    <div className="card">
      <h2>Live web pulse — current standing</h2>
      <div className="pulsehead">
        {rating
          ? <span className="recbadge" style={{ background: color, fontSize: 15 }}>{rating.toUpperCase()}</span>
          : <span className="chip">no live rating</span>}
        <div className="pulseclaim">{pulse.claim}</div>
      </div>
      {pulse.detail && <p className="pulsebody">{pulse.detail}</p>}
      {sources.length > 0 && (
        <>
          <h4 style={{ color: 'var(--muted)', textTransform: 'uppercase', fontSize: 11, letterSpacing: '.08em' }}>Sources</h4>
          <ul className="pulse-sources">
            {sources.map((s, i) => (
              <li key={i}><a href={s.url} target="_blank" rel="noreferrer">{s.title || s.url} ↗</a></li>
            ))}
          </ul>
        </>
      )}
      {sources.length === 0 && (
        <div className="muted" style={{ fontSize: 12 }}>
          Add a Groq API key (GROQ_API_KEY) to enable live web-search sourcing via Groq compound.
        </div>
      )}
    </div>
  )
}
