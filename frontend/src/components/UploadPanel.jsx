import React, { useRef, useState } from 'react'

// Provide your own company report → run diligence on it (document + web + screening).
export default function UploadPanel({ onUpload, busy }) {
  const fileRef = useRef()
  const [company, setCompany] = useState('')
  const [file, setFile] = useState(null)
  const [drag, setDrag] = useState(false)

  const submit = () => { if (file && company.trim()) onUpload(file, company.trim()) }

  return (
    <div className="card">
      <h2>Or: provide your own company report</h2>
      <div className="uploadrow">
        <input className="grow" value={company} onChange={(e) => setCompany(e.target.value)}
               placeholder="Company name (used for screening + the globe)" />
        <div
          className={'drop' + (drag ? ' drag' : '')}
          onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files?.[0]; if (f) setFile(f) }}
          onClick={() => fileRef.current?.click()}
        >
          {file ? <span>{file.name}</span> : <span className="muted">Drop a PDF / DOCX / TXT / MD / CSV, or click to choose</span>}
          <input ref={fileRef} type="file" style={{ display: 'none' }}
                 accept=".pdf,.txt,.md,.csv,.docx"
                 onChange={(e) => setFile(e.target.files?.[0] || null)} />
        </div>
        <button disabled={busy || !file || !company.trim()} onClick={submit}>Run diligence</button>
      </div>
      <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
        The agents read your document, screen the company against sanctions/registries, and (with a Groq key) web-search its current standing.
      </div>
    </div>
  )
}
