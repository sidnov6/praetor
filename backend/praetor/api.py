"""FastAPI backend for the PRAETOR dashboard.

Exposes the orchestrator and the persisted diligence artifacts as JSON for the
React front-end: run a deal, browse the red-flag register, inspect the verdict,
walk the deal knowledge graph, resolve human gates and read the audit trail.

    uvicorn praetor.api:app --reload --port 8000
"""
from __future__ import annotations

from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .config import get_config
from .geo import geocode
from .knowledge.graph import DealGraph
from .knowledge.lakehouse import get_lakehouse
from .llm.client import get_llm
from .models import Severity, Workstream
from .orchestrator import Orchestrator, assemble_report
from .report import render_memo
from .sources.gleif import GleifSource

import json
import os
import queue
import threading

app = FastAPI(title="PRAETOR", version="0.1.0",
              description="Agentic M&A due-diligence engine — from data room to deal verdict.")
# Local dev tool: a wildcard origin is fine because the API is bound to localhost
# and is not authenticated. Tighten allow_origins for any networked deployment.
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)

# The lakehouse uses a single SQLite connection and each run does reset_deal()+
# repopulate. Serialise diligence runs so concurrent requests can't interleave a
# reset with another run's writes. (Offline is a deploy-time setting — PRAETOR_OFFLINE
# at server start — not a per-request toggle, because get_config() is cached process-wide.)
_RUN_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# request / response shapes
# --------------------------------------------------------------------------- #
class RunRequest(BaseModel):
    ticker: str = "FSLR"
    offline: bool = False
    buyer: str = ""
    workstreams: Optional[list[str]] = None


class CompanyRequest(BaseModel):
    name: str
    lei: str = ""
    city: str = ""
    country: str = ""
    buyer: str = ""


class GateResolution(BaseModel):
    status: str = "approved"        # approved | rejected
    resolved_by: str = "reviewer"
    note: str = ""


def _verdict_block(result: dict) -> dict:
    v = result.get("verdict")
    findings = result.get("findings", [])
    counts = {s.value: len([f for f in findings if f.severity == s]) for s in Severity}
    return {
        "recommendation": v.recommendation.value if v else None,
        "headline": v.headline if v else "",
        "confidence": v.confidence if v else 0.0,
        "rationale": v.rationale if v else [],
        "deal_breakers": v.deal_breakers if v else [],
        "conditions_precedent": v.conditions_precedent if v else [],
        "protections": v.protections if v else [],
        "open_items": v.open_items if v else [],
        "severity_counts": counts,
        "finding_count": len(findings),
    }


def _deal_summary(result: dict) -> dict:
    deal = result["deal"]
    return {
        "deal": deal.model_dump(mode="json"),
        "verdict": _verdict_block(result),
        "workstreams": [
            {"workstream": r.workstream.value, "title": r.workstream.title,
             "status": r.status, "summary": r.summary,
             "finding_count": len(r.findings),
             "max_severity": r.max_severity.value}
            for r in result["results"]],
        "gates": [g.model_dump(mode="json") for g in result.get("gates", [])],
        "audit_events": len(result.get("audit", [])),
        "llm_live": get_llm().live,
    }


# --------------------------------------------------------------------------- #
# routes
# --------------------------------------------------------------------------- #
@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "llm_live": get_llm().live}


@app.get("/api/deals")
def list_deals() -> list[dict]:
    lake = get_lakehouse()
    out = []
    for d in lake.list_deals():
        v = lake.get_verdict(d.id)
        out.append({"id": d.id, "code_name": d.code_name, "target_name": d.target_name,
                    "sector": d.sector, "jurisdiction": d.jurisdiction,
                    "source_kind": d.source_kind,
                    "hq_city": d.hq_city, "hq_country": d.hq_country,
                    "lat": d.hq_lat, "lng": d.hq_lng,
                    "recommendation": v.recommendation.value if v else None})
    return out


@app.get("/api/companies/search")
def search_companies(q: str = Query(..., min_length=2), limit: int = 8) -> list[dict]:
    """Global company search across the GLEIF universe, with HQ coordinates for the
    world globe. Each hit carries name, LEI, HQ city/country and lat/lng."""
    try:
        hits = GleifSource().search(q, limit=limit)
    except Exception:
        hits = []
    out = []
    for h in hits:
        loc = geocode(h.get("hq_city", ""), h.get("hq_country", "")) or {}
        out.append({
            "name": h.get("legal_name", ""), "lei": h.get("lei", ""),
            "jurisdiction": h.get("jurisdiction", ""),
            "city": h.get("hq_city", ""), "country": h.get("hq_country", ""),
            "lat": loc.get("lat"), "lng": loc.get("lng"),
            "precision": loc.get("precision"), "url": h.get("url", ""),
        })
    return out


def _parse_ws(workstreams):
    if not workstreams:
        return None
    try:
        return [Workstream(w.strip().upper()) for w in workstreams]
    except ValueError as e:
        raise HTTPException(400, f"unknown workstream: {e}")


def _sse_stream(run_callable) -> StreamingResponse:
    """Run a diligence in a worker thread and stream live agent events as SSE so
    the front-end 'war room' can show the agents working + cross-referencing in
    real time. The final `done` event carries the deal_id; the client then loads
    the full dashboard via the GET endpoints."""
    q: "queue.Queue" = queue.Queue()

    def worker():
        try:
            with _RUN_LOCK:
                res = run_callable(q.put)
            q.put({"type": "done", "deal_id": res["deal"].id})
        except Exception:
            import logging
            logging.exception("stream run failed")
            q.put({"type": "error", "message": "diligence run failed; see server logs"})
        finally:
            q.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def gen():
        yield ": connected\n\n"
        while True:
            ev = q.get()
            if ev is None:
                break
            yield "data: " + json.dumps(ev) + "\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no",
                                      "Connection": "keep-alive"})


@app.post("/api/deals/run/stream")
def run_deal_stream(req: RunRequest) -> StreamingResponse:
    ws = _parse_ws(req.workstreams)
    return _sse_stream(lambda emit: Orchestrator(events=emit).run_ticker(
        req.ticker, workstreams=ws, buyer=req.buyer))


@app.post("/api/deals/company/stream")
def run_company_stream(req: CompanyRequest) -> StreamingResponse:
    if not req.name.strip():
        raise HTTPException(400, "company name is required")
    return _sse_stream(lambda emit: Orchestrator(events=emit).run_company(
        req.name.strip(), lei=req.lei, city=req.city, country=req.country, buyer=req.buyer))


@app.post("/api/deals/upload/stream")
async def upload_report_stream(file: UploadFile = File(...),
                               company: str = Form(...),
                               buyer: str = Form("")) -> StreamingResponse:
    from pathlib import Path
    name = (company or "").strip()
    if not name:
        raise HTTPException(400, "company name is required")
    data = await file.read()
    if not data:
        raise HTTPException(400, "empty file")
    updir = (get_config().data_dir / "uploads" / new_upload_id()).resolve()
    updir.mkdir(parents=True, exist_ok=True)
    dest = (updir / _safe_upload_name(file.filename)).resolve()
    if not dest.is_relative_to(updir):
        raise HTTPException(400, "invalid filename")
    dest.write_bytes(data)
    return _sse_stream(lambda emit: Orchestrator(events=emit).run_report(
        str(dest), name, buyer=buyer))


@app.post("/api/deals/run")
def run_deal(req: RunRequest) -> dict:
    ws = _parse_ws(req.workstreams)
    with _RUN_LOCK:
        try:
            result = Orchestrator().run_ticker(req.ticker, workstreams=ws, buyer=req.buyer)
        except ValueError as e:
            raise HTTPException(404, str(e))
        except Exception:
            import logging; logging.exception("run_deal failed")
            raise HTTPException(500, "diligence run failed; see server logs")
    return _deal_summary(result)


@app.post("/api/deals/company")
def run_company(req: CompanyRequest) -> dict:
    """Run screening-led diligence on a company picked from the world globe
    (web search + sanctions/registry screening; no data room)."""
    if not req.name.strip():
        raise HTTPException(400, "company name is required")
    with _RUN_LOCK:
        try:
            result = Orchestrator().run_company(req.name.strip(), lei=req.lei,
                                                city=req.city, country=req.country,
                                                buyer=req.buyer)
        except Exception:
            import logging; logging.exception("run_company failed")
            raise HTTPException(500, "diligence run failed; see server logs")
    return _deal_summary(result)


def _safe_upload_name(filename: str) -> str:
    """Basename only — defeats path traversal / absolute paths in the client-supplied
    multipart filename (pathlib's `/` drops the left operand on an absolute right one
    and honours '..')."""
    from pathlib import Path
    name = Path(filename or "").name.strip()
    if name in ("", ".", "..") or name.startswith("."):
        name = "report.bin"
    return name[:120]


@app.post("/api/deals/upload")
async def upload_report(file: UploadFile = File(...),
                        company: str = Form(...),
                        buyer: str = Form("")) -> dict:
    """Upload a company report (PDF/DOCX/TXT/MD/CSV) and run diligence on it —
    document analysis + live web search + sanctions/registry screening."""
    from pathlib import Path
    name = (company or "").strip()
    if not name:
        raise HTTPException(400, "company name is required")
    data = await file.read()
    if not data:
        raise HTTPException(400, "empty file")
    updir = (get_config().data_dir / "uploads" / new_upload_id()).resolve()
    updir.mkdir(parents=True, exist_ok=True)
    dest = (updir / _safe_upload_name(file.filename)).resolve()
    if not dest.is_relative_to(updir):           # defence in depth
        raise HTTPException(400, "invalid filename")
    dest.write_bytes(data)
    with _RUN_LOCK:
        try:
            result = Orchestrator().run_report(str(dest), name, buyer=buyer)
        except Exception:
            import logging; logging.exception("upload diligence failed")
            raise HTTPException(500, "diligence run failed; see server logs")
    return _deal_summary(result)


def new_upload_id() -> str:
    import uuid
    return uuid.uuid4().hex[:12]


@app.get("/api/deals/{deal_id}")
def get_deal(deal_id: str) -> dict:
    result = assemble_report(get_lakehouse(), deal_id)
    if result is None:
        raise HTTPException(404, "deal not found")
    return _deal_summary(result)


@app.get("/api/deals/{deal_id}/findings")
def get_findings(deal_id: str,
                 workstream: Optional[str] = Query(None),
                 min_severity: Optional[str] = Query(None)) -> list[dict]:
    lake = get_lakehouse()
    ws = Workstream(workstream.upper()) if workstream else None
    findings = lake.list_findings(deal_id, ws)
    if min_severity:
        floor = Severity.coerce(min_severity).rank
        findings = [f for f in findings if f.severity.rank >= floor]
    return [f.model_dump(mode="json") for f in
            sorted(findings, key=lambda f: -f.priority)]


@app.get("/api/deals/{deal_id}/verdict")
def get_verdict(deal_id: str) -> dict:
    result = assemble_report(get_lakehouse(), deal_id)
    if result is None or result["verdict"] is None:
        raise HTTPException(404, "no verdict for deal")
    return {**_verdict_block(result),
            "valuation_impacts": [i.model_dump(mode="json")
                                  for i in result["valuation_impacts"]],
            "cross_refs": result["cross_refs"]}


@app.get("/api/deals/{deal_id}/graph")
def get_graph(deal_id: str) -> dict:
    g = DealGraph.load(get_lakehouse(), deal_id)
    return g.to_d3()


@app.get("/api/deals/{deal_id}/memo")
def get_memo(deal_id: str) -> dict:
    result = assemble_report(get_lakehouse(), deal_id)
    if result is None:
        raise HTTPException(404, "deal not found")
    return {"deal_id": deal_id, "markdown": render_memo(result)}


@app.get("/api/deals/{deal_id}/audit")
def get_audit(deal_id: str) -> list[dict]:
    return [e.model_dump(mode="json") for e in get_lakehouse().list_audit(deal_id)]


@app.get("/api/deals/{deal_id}/gates")
def get_gates(deal_id: str) -> list[dict]:
    return [g.model_dump(mode="json") for g in get_lakehouse().list_gates(deal_id)]


@app.post("/api/gates/{gate_id}/resolve")
def resolve_gate(gate_id: str, body: GateResolution) -> dict:
    gate = Orchestrator().resolve_gate(gate_id, status=body.status,
                                       resolved_by=body.resolved_by, note=body.note)
    if gate is None:
        raise HTTPException(404, "gate not found")
    return gate.model_dump(mode="json")
