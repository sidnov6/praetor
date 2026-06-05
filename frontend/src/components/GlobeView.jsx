import React, { useRef, useEffect, useState, useCallback } from 'react'
import Globe from 'react-globe.gl'
import { api } from '../api.js'

const RECCOLOR = { GO: '#46a758', NO_GO: '#e5484d', CONDITIONAL: '#ffb224' }

// The world globe: search any company (GLEIF), fly to its HQ city, and launch
// diligence. Analysed deals are plotted as coloured points by verdict.
export default function GlobeView({ deals, selected, onSelect, onRunCompany, onUpload, busy }) {
  const globeRef = useRef()
  const wrapRef = useRef()
  const fileRef = useRef()
  const [w, setW] = useState(800)
  const [q, setQ] = useState('')
  const [results, setResults] = useState([])
  const [searching, setSearching] = useState(false)
  const [open, setOpen] = useState(false)
  const H = 460

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setW(el.clientWidth))
    ro.observe(el)
    setW(el.clientWidth)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    const g = globeRef.current
    if (g && g.controls()) {
      g.controls().autoRotate = true
      g.controls().autoRotateSpeed = 0.35
      g.pointOfView({ lat: 20, lng: 10, altitude: 2.4 })
    }
  }, [])

  useEffect(() => {
    if (q.trim().length < 2) { setResults([]); return }
    setSearching(true)
    const t = setTimeout(async () => {
      try { setResults(await api.searchCompanies(q.trim())) } catch { setResults([]) }
      finally { setSearching(false); setOpen(true) }
    }, 350)
    return () => clearTimeout(t)
  }, [q])

  const flyTo = useCallback((lat, lng) => {
    const g = globeRef.current
    if (g && lat != null && lng != null) {
      if (g.controls()) g.controls().autoRotate = false
      g.pointOfView({ lat, lng, altitude: 1.5 }, 1500)
    }
  }, [])

  const pick = (c) => {
    setOpen(false); setQ(c.name)
    onSelect(c)
    if (c.lat != null) flyTo(c.lat, c.lng)
  }

  const points = []
  for (const d of deals || []) {
    if (d.lat != null && d.lng != null) {
      points.push({ lat: d.lat, lng: d.lng, size: 0.45, alt: 0.01,
        color: RECCOLOR[d.recommendation] || '#6e8bff',
        label: `${d.target_name} — ${d.recommendation || 'analysed'}` })
    }
  }
  if (selected && selected.lat != null) {
    points.push({ lat: selected.lat, lng: selected.lng, size: 0.9, alt: 0.02,
      color: '#22d3ee', label: `${selected.name} (${selected.city || ''} ${selected.country || ''})` })
  }
  const rings = selected && selected.lat != null
    ? [{ lat: selected.lat, lng: selected.lng }] : []

  return (
    <div className="card globehero">
      <h2>Global company map</h2>
      <div className="globe-search">
        <input value={q} onChange={(e) => setQ(e.target.value)}
               onFocus={() => results.length && setOpen(true)}
               placeholder="Search any company worldwide (GLEIF) — e.g. Siemens, Tesla, Nestlé…" />
        {searching && <span className="spin" />}
        {open && results.length > 0 && (
          <ul className="ac" onMouseLeave={() => setOpen(false)}>
            {results.map((c, i) => (
              <li key={c.lei || i} onClick={() => pick(c)}>
                <strong>{c.name}</strong>
                <span className="muted"> · {c.city || '—'} {c.country}
                  {c.lat == null ? ' · (not on map)' : ''}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="globe-wrap" ref={wrapRef}>
        <Globe
          ref={globeRef}
          width={w}
          height={H}
          globeImageUrl="//unpkg.com/three-globe/example/img/earth-night.jpg"
          bumpImageUrl="//unpkg.com/three-globe/example/img/earth-topology.png"
          backgroundColor="rgba(0,0,0,0)"
          atmosphereColor="#6e8bff"
          atmosphereAltitude={0.18}
          pointsData={points}
          pointLat="lat" pointLng="lng" pointColor="color"
          pointAltitude="alt" pointRadius="size" pointLabel="label"
          ringsData={rings}
          ringLat="lat" ringLng="lng"
          ringColor={() => (t) => `rgba(34,211,238,${1 - t})`}
          ringMaxRadius={5} ringPropagationSpeed={2} ringRepeatPeriod={700}
        />
      </div>

      {selected && (
        <div className="selcard">
          <div>
            <div className="seltitle">{selected.name}</div>
            <div className="muted">
              {selected.city || '—'} {selected.country}
              {selected.lei ? ` · LEI ${selected.lei}` : ''}
              {selected.lat == null ? ' · location unknown' : ''}
            </div>
          </div>
          <div className="selactions">
            <button disabled={busy} onClick={() => onRunCompany(selected)}>
              Run screening diligence
            </button>
            <button disabled={busy} onClick={() => fileRef.current?.click()}>
              Upload report for this company
            </button>
            <input ref={fileRef} type="file" style={{ display: 'none' }}
                   accept=".pdf,.txt,.md,.csv,.docx"
                   onChange={(e) => { const f = e.target.files?.[0]; if (f) onUpload(f, selected.name) }} />
          </div>
        </div>
      )}
    </div>
  )
}
