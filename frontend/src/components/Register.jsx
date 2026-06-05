import React, { useMemo, useState } from 'react'
import { SEV } from '../api.js'
import { SevTag } from './common.jsx'

// The shared red-flag register. Ranked by deal impact, filterable, with every
// row drilling down to its cited source document/record.
export default function Register({ findings, activeWorkstream, onWorkstream }) {
  const [minSev, setMinSev] = useState('low')
  const floor = SEV[minSev].rank

  const rows = useMemo(() => {
    return (findings || [])
      .filter((f) => (SEV[f.severity]?.rank ?? 0) >= floor)
      .filter((f) => !activeWorkstream || f.workstream === activeWorkstream)
  }, [findings, floor, activeWorkstream])

  const workstreams = useMemo(
    () => Array.from(new Set((findings || []).map((f) => f.workstream))).sort(),
    [findings],
  )

  return (
    <div className="card">
      <h2>Red-flag register {activeWorkstream ? `· ${activeWorkstream}` : ''}</h2>
      <div className="filters">
        <select value={activeWorkstream || ''} onChange={(e) => onWorkstream(e.target.value || null)}>
          <option value="">All workstreams</option>
          {workstreams.map((w) => <option key={w} value={w}>{w}</option>)}
        </select>
        <select value={minSev} onChange={(e) => setMinSev(e.target.value)}>
          {Object.keys(SEV).slice().reverse().map((k) => (
            <option key={k} value={k}>≥ {SEV[k].label}</option>
          ))}
        </select>
        <span className="muted" style={{ alignSelf: 'center' }}>{rows.length} findings</span>
      </div>

      <div style={{ overflowX: 'auto' }}>
        <table>
          <thead>
            <tr>
              <th>Severity</th><th>Workstream</th><th>Finding</th><th>Conf.</th><th>Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((f) => {
              const ref = (f.source_refs || [])[0]
              const label = ref ? [ref.title, ref.locator].filter(Boolean).join(' · ') || ref.source_id : '—'
              return (
                <tr key={f.id}>
                  <td><SevTag severity={f.severity} /></td>
                  <td>{f.workstream}</td>
                  <td>
                    <div>{f.claim}</div>
                    {f.deal_impact ? <div className="impact">↳ {f.deal_impact}</div> : null}
                  </td>
                  <td className="muted">{Math.round((f.confidence || 0) * 100)}%</td>
                  <td>
                    {ref && ref.url
                      ? <a href={ref.url} target="_blank" rel="noreferrer" title={ref.snippet}>{label} ↗</a>
                      : <span className="muted" title={ref?.snippet}>{label}</span>}
                  </td>
                </tr>
              )
            })}
            {!rows.length && (
              <tr><td colSpan={5} className="muted">No findings at this threshold.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
