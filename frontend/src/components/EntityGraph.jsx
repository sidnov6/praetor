import React, { useEffect, useRef } from 'react'
import * as d3 from 'd3'

const TYPE_COLOR = {
  LegalEntity: '#6e8bff',
  Person: '#46a758',
  Counterparty: '#ffb224',
  Contract: '#9a6dff',
  Litigation: '#e5484d',
}

// D3 force-directed view of the deal knowledge graph: who owns / directs / is
// party to / is subject of what. The relational layer behind UBO and conflict
// reasoning, rendered for drill-down.
export default function EntityGraph({ graph }) {
  const ref = useRef(null)

  useEffect(() => {
    if (!graph || !graph.nodes || !graph.nodes.length) return
    const width = ref.current.clientWidth || 600
    const height = 420
    const svg = d3.select(ref.current)
    svg.selectAll('*').remove()
    svg.attr('viewBox', [0, 0, width, height])

    const nodes = graph.nodes.map((d) => ({ ...d }))
    const links = graph.links.map((d) => ({ ...d }))

    const sim = d3.forceSimulation(nodes)
      .force('link', d3.forceLink(links).id((d) => d.id).distance(90))
      .force('charge', d3.forceManyBody().strength(-260))
      .force('center', d3.forceCenter(width / 2, height / 2))
      .force('collide', d3.forceCollide(28))

    const g = svg.append('g')
    svg.call(d3.zoom().scaleExtent([0.3, 3]).on('zoom', (e) => g.attr('transform', e.transform)))

    const link = g.append('g').selectAll('line').data(links).join('line').attr('class', 'link')
    const linkLabel = g.append('g').selectAll('text').data(links).join('text')
      .attr('class', 'linklabel').text((d) => d.type + (d.pct != null ? ` ${d.pct}%` : ''))

    const node = g.append('g').selectAll('g').data(nodes).join('g').attr('class', 'node')
      .call(d3.drag()
        .on('start', (e, d) => { if (!e.active) sim.alphaTarget(0.3).restart(); d.fx = d.x; d.fy = d.y })
        .on('drag', (e, d) => { d.fx = e.x; d.fy = e.y })
        .on('end', (e, d) => { if (!e.active) sim.alphaTarget(0); d.fx = null; d.fy = null }))

    node.append('circle')
      .attr('r', (d) => (d.type === 'LegalEntity' && (d.flags || []).includes('target') ? 14 : 10))
      .attr('fill', (d) => TYPE_COLOR[d.type] || '#8b8d98')
    node.append('title').text((d) => `${d.label} (${d.type}${d.jurisdiction ? ', ' + d.jurisdiction : ''})`)
    node.append('text').attr('x', 14).attr('y', 4)
      .text((d) => (d.label.length > 26 ? d.label.slice(0, 25) + '…' : d.label))

    sim.on('tick', () => {
      link.attr('x1', (d) => d.source.x).attr('y1', (d) => d.source.y)
        .attr('x2', (d) => d.target.x).attr('y2', (d) => d.target.y)
      linkLabel.attr('x', (d) => (d.source.x + d.target.x) / 2)
        .attr('y', (d) => (d.source.y + d.target.y) / 2)
      node.attr('transform', (d) => `translate(${d.x},${d.y})`)
    })

    return () => sim.stop()
  }, [graph])

  const present = new Set((graph?.nodes || []).map((n) => n.type))
  return (
    <div className="card graphwrap">
      <h2>Deal knowledge graph</h2>
      {(!graph || !graph.nodes?.length) ? (
        <div className="muted">No entities resolved for this deal.</div>
      ) : (
        <>
          <svg ref={ref} width="100%" height="420" />
          <div className="graph-legend">
            {Object.keys(TYPE_COLOR).filter((t) => present.has(t)).map((t) => (
              <span key={t}><span className="dot" style={{ background: TYPE_COLOR[t] }} />{t}</span>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
