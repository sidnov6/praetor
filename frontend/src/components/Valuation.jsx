import React from 'react'
import { SevTag } from './common.jsx'

// The "so what": red flags translated into deal mechanics, plus the cross-
// workstream links that synthesis surfaced.
export default function Valuation({ impacts, crossRefs }) {
  return (
    <div className="card">
      <h2>Valuation-impact layer</h2>
      {(!impacts || !impacts.length) ? (
        <div className="muted">No valuation impacts derived.</div>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table>
            <thead>
              <tr><th>Mechanism</th><th>Severity</th><th>Description</th><th>Quantum</th></tr>
            </thead>
            <tbody>
              {impacts.map((i, n) => (
                <tr key={n}>
                  <td>{i.mechanism}</td>
                  <td><SevTag severity={i.severity} /></td>
                  <td>{i.description}</td>
                  <td className="muted">{i.quantum}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {crossRefs && crossRefs.length > 0 && (
        <>
          <h2 style={{ marginTop: 18 }}>Cross-workstream links</h2>
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {crossRefs.map((x, n) => (
              <li key={n}>
                <strong>{x.reason}</strong> — links {x.workstreams.join(', ')} ({x.findings.length} findings)
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  )
}
