import React from 'react'
import { SEV } from '../api.js'

export function SevTag({ severity }) {
  const s = SEV[severity] || SEV.info
  return <span className="sevtag" style={{ background: s.color }}>{severity}</span>
}

export function Dot({ severity }) {
  const s = SEV[severity] || SEV.info
  return <span className="dot" style={{ background: s.color }} />
}

// pick the worst severity present, for coloring a workstream cell
export function sevColor(severity) {
  return (SEV[severity] || SEV.info).color
}
