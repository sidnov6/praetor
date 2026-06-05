import React from 'react'

// Replayable audit trail: which actor did what, when, from where.
export default function Audit({ events }) {
  if (!events || !events.length) return null
  return (
    <div className="card">
      <details>
        <summary>Audit trail · {events.length} events</summary>
        <div style={{ overflowX: 'auto', marginTop: 12 }}>
          <table>
            <thead>
              <tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th></tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id}>
                  <td className="muted">{(e.ts || '').replace('T', ' ').slice(0, 19)}</td>
                  <td>{e.actor}</td>
                  <td>{e.action}</td>
                  <td className="muted">{e.target}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  )
}
