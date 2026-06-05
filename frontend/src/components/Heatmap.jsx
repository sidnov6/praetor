import React from 'react'
import { sevColor } from './common.jsx'

// Diligence heatmap: one cell per workstream, coloured by its worst finding.
export default function Heatmap({ workstreams, active, onSelect }) {
  if (!workstreams || !workstreams.length) return null
  return (
    <div className="card">
      <h2>Diligence heatmap by workstream</h2>
      <div className="heat">
        {workstreams.map((w) => {
          const color = sevColor(w.max_severity)
          const isActive = active === w.workstream
          return (
            <div
              key={w.workstream}
              className={'heatcell' + (isActive ? ' active' : '')}
              onClick={() => onSelect(isActive ? null : w.workstream)}
              title={w.summary}
            >
              <div className="ws">{w.workstream}</div>
              <div className="wt">{w.title}</div>
              <div className="cnt" style={{ color }}>{w.finding_count}</div>
              <div className="muted" style={{ fontSize: 11 }}>
                max {w.max_severity}{w.status !== 'complete' ? ` · ${w.status}` : ''}
              </div>
              <div className="bar" style={{ background: color }} />
            </div>
          )
        })}
      </div>
    </div>
  )
}
