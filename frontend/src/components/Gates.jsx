import React, { useState } from 'react'

// Human-in-the-loop gates. High/critical findings force a sign-off here; PRAETOR
// drafts, humans decide.
export default function Gates({ gates, onResolve }) {
  if (!gates || !gates.length) return null
  return (
    <div className="card">
      <h2>Human-in-the-loop gates</h2>
      {gates.map((g) => <Gate key={g.id} gate={g} onResolve={onResolve} />)}
    </div>
  )
}

function Gate({ gate, onResolve }) {
  const [busy, setBusy] = useState(false)
  const act = async (status) => {
    setBusy(true)
    try { await onResolve(gate.id, { status, resolved_by: 'reviewer', note: '' }) }
    finally { setBusy(false) }
  }
  return (
    <div className={'gate ' + gate.status}>
      <div>
        <strong>[{(gate.severity || '').toUpperCase()}]</strong> {gate.reason}
      </div>
      <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
        {gate.finding_ids?.length || 0} finding(s) · status: <strong>{gate.status}</strong>
        {gate.resolved_by ? ` · by ${gate.resolved_by}` : ''}
      </div>
      {gate.status === 'pending' && (
        <div className="actions">
          <button disabled={busy} onClick={() => act('approved')}>Approve & sign off</button>
          <button disabled={busy} onClick={() => act('rejected')}>Reject</button>
        </div>
      )}
    </div>
  )
}
