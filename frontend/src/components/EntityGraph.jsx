import React, { useEffect, useRef, useState, useCallback } from 'react'
import * as d3 from 'd3'

const TYPE_COLOR = {
  LegalEntity: '#6e8bff',
  Person: '#46a758',
  Counterparty: '#ffb224',
  Contract: '#9a6dff',
  Litigation: '#e5484d',
}
const colorOf = (d) => TYPE_COLOR[d.type] || '#8b8d98'

// Interactive D3 force view of the deal knowledge graph — who owns / directs / is
// party to / is subject of what. Directional arrows, curved edges, readable
// relationship labels, hover-to-trace highlighting, zoom controls and a
// fullscreen mode for reading every link across a dense structure.
export default function EntityGraph({ graph }) {
  const svgRef = useRef(null)
  const stageRef = useRef(null)
  const zoomRef = useRef(null)      // { svg, zoom }
  const [fullscreen, setFullscreen] = useState(false)
  const [tip, setTip] = useState(null)   // {x, y, node, degree}

  const empty = !graph || !graph.nodes || !graph.nodes.length

  // ---- D3 render (re-runs on graph change, fullscreen toggle, resize) -------
  const render = useCallback(() => {
    if (empty || !svgRef.current || !stageRef.current) return
    const width = stageRef.current.clientWidth || 640
    const height = stageRef.current.clientHeight || 480

    const nodes = graph.nodes.map((d) => ({ ...d }))
    const links = graph.links.map((d) => ({ ...d }))

    // degree (for node sizing + tooltips) and parallel-edge index (for curvature)
    const deg = {}
    const pairCount = {}
    links.forEach((l) => {
      const s = typeof l.source === 'object' ? l.source.id : l.source
      const t = typeof l.target === 'object' ? l.target.id : l.target
      deg[s] = (deg[s] || 0) + 1; deg[t] = (deg[t] || 0) + 1
      const key = s < t ? `${s}|${t}` : `${t}|${s}`
      l._i = (pairCount[key] = (pairCount[key] || 0) + 1) - 1
    })
    const nodeR = (d) => (((d.flags || []).includes('target') ? 13 : 9) + Math.min(7, (deg[d.id] || 0) * 1.3))

    const svg = d3.select(svgRef.current)
    svg.selectAll('*').remove()
    svg.attr('viewBox', [0, 0, width, height]).attr('preserveAspectRatio', 'xMidYMid meet')

    const defs = svg.append('defs')
    defs.append('marker').attr('id', 'arrow').attr('viewBox', '0 -5 10 10')
      .attr('refX', 9).attr('refY', 0).attr('markerWidth', 6.5).attr('markerHeight', 6.5)
      .attr('orient', 'auto').append('path').attr('d', 'M0,-4L8,0L0,4').attr('fill', '#7b8190')

    const g = svg.append('g')
    const zoom = d3.zoom().scaleExtent([0.2, 4]).on('zoom', (e) => g.attr('transform', e.transform))
    svg.call(zoom).on('dblclick.zoom', null)
    zoomRef.current = { svg, zoom }

    const sim = d3.forceSimulation(nodes)
      .force('link', d3.forceLink(links).id((d) => d.id).distance(fullscreen ? 130 : 95))
      .force('charge', d3.forceManyBody().strength(fullscreen ? -420 : -300))
      .force('center', d3.forceCenter(width / 2, height / 2))
      .force('collide', d3.forceCollide((d) => nodeR(d) + 18))

    const link = g.append('g').selectAll('path').data(links).join('path')
      .attr('class', 'link').attr('fill', 'none').attr('marker-end', 'url(#arrow)')
    const linkLabel = g.append('g').selectAll('g').data(links).join('g').attr('class', 'linklabel')
    linkLabel.append('text').attr('text-anchor', 'middle').attr('dy', '0.32em')
      .text((d) => d.type + (d.pct != null ? ` ${d.pct}%` : ''))

    const node = g.append('g').selectAll('g').data(nodes).join('g').attr('class', 'gnode')
      .call(d3.drag()
        .on('start', (e, d) => { if (!e.active) sim.alphaTarget(0.3).restart(); d.fx = d.x; d.fy = d.y })
        .on('drag', (e, d) => { d.fx = e.x; d.fy = e.y })
        .on('end', (e, d) => { if (!e.active) sim.alphaTarget(0); d.fx = null; d.fy = null }))

    node.append('circle')
      .attr('r', nodeR).attr('fill', colorOf)
      .attr('stroke', '#0c0d10').attr('stroke-width', 1.5)
      .style('filter', (d) => `drop-shadow(0 0 5px ${colorOf(d)})`)
    node.append('text').attr('x', (d) => nodeR(d) + 5).attr('y', 4)
      .text((d) => (d.label.length > 30 ? d.label.slice(0, 29) + '…' : d.label))

    // ---- hover-to-trace: highlight a node's edges + neighbours -------------
    const adj = {}
    links.forEach((l) => {
      const s = l.source.id ?? l.source, t = l.target.id ?? l.target
      ;(adj[s] = adj[s] || new Set()).add(t)
      ;(adj[t] = adj[t] || new Set()).add(s)
    })
    const focus = (d) => {
      const keep = adj[d.id] || new Set()
      node.style('opacity', (n) => (n.id === d.id || keep.has(n.id) ? 1 : 0.12))
      link.style('opacity', (l) => ((l.source.id === d.id || l.target.id === d.id) ? 1 : 0.06))
        .style('stroke', (l) => ((l.source.id === d.id || l.target.id === d.id) ? colorOf(d) : null))
      linkLabel.style('opacity', (l) => ((l.source.id === d.id || l.target.id === d.id) ? 1 : 0.06))
    }
    const unfocus = () => {
      node.style('opacity', 1)
      link.style('opacity', null).style('stroke', null)
      linkLabel.style('opacity', null)
    }
    node.on('mouseenter', (e, d) => {
      focus(d)
      const rect = stageRef.current.getBoundingClientRect()
      setTip({ x: e.clientX - rect.left, y: e.clientY - rect.top, node: d, degree: deg[d.id] || 0 })
    }).on('mousemove', (e) => {
      const rect = stageRef.current.getBoundingClientRect()
      setTip((p) => p && { ...p, x: e.clientX - rect.left, y: e.clientY - rect.top })
    }).on('mouseleave', () => { unfocus(); setTip(null) })

    sim.on('tick', () => {
      link.attr('d', (d) => {
        const r = nodeR(d.target) + 6
        const dx = d.target.x - d.source.x, dy = d.target.y - d.source.y
        const dist = Math.hypot(dx, dy) || 1
        const tx = d.target.x - (dx / dist) * r, ty = d.target.y - (dy / dist) * r
        const curve = (d._i || 0) * 22
        const mx = (d.source.x + tx) / 2 - (dy / dist) * curve
        const my = (d.source.y + ty) / 2 + (dx / dist) * curve
        return `M${d.source.x},${d.source.y}Q${mx},${my} ${tx},${ty}`
      })
      linkLabel.attr('transform', (d) => {
        const r = nodeR(d.target) + 6
        const dx = d.target.x - d.source.x, dy = d.target.y - d.source.y
        const dist = Math.hypot(dx, dy) || 1
        const tx = d.target.x - (dx / dist) * r, ty = d.target.y - (dy / dist) * r
        const curve = (d._i || 0) * 22
        const mx = (d.source.x + tx) / 2 - (dy / dist) * curve
        const my = (d.source.y + ty) / 2 + (dx / dist) * curve
        return `translate(${mx},${my})`
      })
      node.attr('transform', (d) => `translate(${d.x},${d.y})`)
    })

    return () => sim.stop()
  }, [graph, fullscreen, empty])

  useEffect(() => {
    const stop = render()
    return stop
  }, [render])

  // re-fit on window resize (matters in fullscreen)
  useEffect(() => {
    const onResize = () => render()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [render])

  // Esc closes fullscreen
  useEffect(() => {
    if (!fullscreen) return
    const onKey = (e) => { if (e.key === 'Escape') setFullscreen(false) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [fullscreen])

  const zoomBy = (k) => {
    const z = zoomRef.current
    if (z) z.svg.transition().duration(220).call(z.zoom.scaleBy, k)
  }
  const resetView = () => {
    const z = zoomRef.current
    if (z) z.svg.transition().duration(300).call(z.zoom.transform, d3.zoomIdentity)
  }

  const present = new Set((graph?.nodes || []).map((n) => n.type))
  const nodeCount = graph?.nodes?.length || 0
  const linkCount = graph?.links?.length || 0

  return (
    <div className={'card graphwrap' + (fullscreen ? ' gw-fs' : '')}>
      <div className="gw-head">
        <h2 style={{ margin: 0 }}>Deal knowledge graph</h2>
        {!empty && <span className="muted gw-count">{nodeCount} entities · {linkCount} links</span>}
        <div className="gw-controls">
          <button title="Zoom in" onClick={() => zoomBy(1.35)}>+</button>
          <button title="Zoom out" onClick={() => zoomBy(1 / 1.35)}>−</button>
          <button title="Reset view" onClick={resetView}>fit</button>
          <button className="gw-fsbtn" onClick={() => setFullscreen((f) => !f)}>
            {fullscreen ? '✕ Close' : '⛶ Fullscreen'}
          </button>
        </div>
      </div>

      {empty ? (
        <div className="muted">No entities resolved for this deal.</div>
      ) : (
        <div className="gw-stage" ref={stageRef}>
          <svg ref={svgRef} className="gw-svg" />
          {tip && (
            <div className="gw-tip" style={{ left: tip.x + 14, top: tip.y + 14 }}>
              <div className="gw-tip-title">
                <span className="dot" style={{ background: colorOf(tip.node) }} /> {tip.node.label}
              </div>
              <div className="muted">
                {tip.node.type}{tip.node.jurisdiction ? ` · ${tip.node.jurisdiction}` : ''} · {tip.degree} link{tip.degree === 1 ? '' : 's'}
              </div>
              {(tip.node.flags || []).length > 0 && (
                <div className="gw-tip-flags">{tip.node.flags.join(' · ')}</div>
              )}
            </div>
          )}
          <div className="graph-legend">
            {Object.keys(TYPE_COLOR).filter((t) => present.has(t)).map((t) => (
              <span key={t}><span className="dot" style={{ background: TYPE_COLOR[t] }} />{t}</span>
            ))}
          </div>
          <div className="gw-hint">drag nodes · scroll to zoom · hover to trace links{fullscreen ? ' · Esc to exit' : ''}</div>
        </div>
      )}
    </div>
  )
}
