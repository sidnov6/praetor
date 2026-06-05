"""PRAETOR — the engagement lead (Layer 0).

Owns the diligence run end-to-end: build the engagement from a real issuer, stand
up the knowledge layer (lakehouse + deal graph + hybrid index), dispatch the
specialist workstreams in parallel, fold every finding into one shared register,
synthesise cross-workstream risk, enforce human-in-the-loop gates on the serious
ones, and have TRIBUNAL render the verdict. Every step is written to the audit log.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Callable, Optional

from .agents.base import AgentContext, get_agent_classes
from .deal_factory import DealFactory
from .knowledge.graph import DealGraph
from .knowledge.index import HybridIndex
from .knowledge.lakehouse import Lakehouse, get_lakehouse
from .llm.client import LLMClient, get_llm
from .models import (
    AuditEvent, Deal, Finding, HumanGate, Severity, Workstream, WorkstreamResult,
    new_id,
)
from .synthesis import SynthesisEngine
from .tribunal import Tribunal

# default diligence plan — order is informational; execution is parallel
DEFAULT_PLAN = [
    Workstream.INTEGRITAS, Workstream.FISCUS, Workstream.LEX, Workstream.AGORA,
    Workstream.CENSUS, Workstream.PEOPLE, Workstream.CYBER, Workstream.ESG,
    Workstream.PULSE,
]


class Orchestrator:
    def __init__(self, lake: Optional[Lakehouse] = None,
                 llm: Optional[LLMClient] = None,
                 progress: Optional[Callable[[str], None]] = None,
                 events: Optional[Callable[[dict], None]] = None):
        self.lake = lake or get_lakehouse()
        self.llm = llm or get_llm()
        self._progress = progress or (lambda _m: None)
        # structured live-event sink for the front-end "war room" (SSE). Thread-safe
        # because agents run in parallel — the sink (a queue.put) must be too.
        self._events = events or (lambda _e: None)

    # ------------------------------------------------------------ audit
    def _audit(self, deal_id: str, actor: str, action: str, target: str = "",
               detail: Optional[dict] = None) -> None:
        self.lake.log_audit(AuditEvent(deal_id=deal_id, actor=actor, action=action,
                                       target=target, detail=detail or {}))

    def _emit(self, **event) -> None:
        try:
            self._events(event)
        except Exception:
            pass

    def _say(self, msg: str) -> None:
        self._progress(msg)
        self._emit(type="status", message=msg)

    # ------------------------------------------------------------ entry points
    def run_ticker(self, ticker: str, *, workstreams: Optional[list[Workstream]] = None,
                   fresh: bool = True, buyer: str = "") -> dict:
        self._say(f"Resolving {ticker} against SEC EDGAR…")
        factory = DealFactory(self.lake)
        deal = factory.build(ticker, buyer=buyer)
        if fresh:
            self.lake.reset_deal(deal.id)
            self.lake.save_deal(deal)
        self._audit(deal.id, "PRAETOR", "plan", deal.target_name,
                    {"sector": deal.sector, "jurisdiction": deal.jurisdiction})
        graph = DealGraph()
        index = HybridIndex()
        self._say(f"Ingesting {deal.target_name} filings (10-K, DEF 14A, EX-21, EX-10)…")
        stats = factory.ingest(deal, graph, index,
                               audit=lambda a, t, d: self._audit(deal.id, "INGEST", a, t, d))
        self._audit(deal.id, "PRAETOR", "ingest", deal.target_name, stats)
        self._say(f"Ingested {stats.get('documents',0)} documents, "
                  f"{stats.get('chunks',0)} chunks, {graph.g.number_of_nodes()} entities.")
        return self._run(deal, graph, index, workstreams)

    def run_report(self, file_path: str, company_name: str, *,
                   workstreams: Optional[list[Workstream]] = None, buyer: str = "") -> dict:
        """Run diligence on a user-supplied company report + live web + screening."""
        self._say(f"Building engagement for {company_name} from uploaded report…")
        factory = DealFactory(self.lake)
        deal = factory.build_from_report(file_path, company_name, buyer=buyer)
        self.lake.reset_deal(deal.id)
        self.lake.save_deal(deal)
        self._audit(deal.id, "PRAETOR", "plan", deal.target_name,
                    {"source": "report", "hq": f"{deal.hq_city} {deal.hq_country}".strip()})
        graph = DealGraph()
        index = HybridIndex()
        self._say("Parsing report and indexing…")
        stats = factory.ingest_report(deal, graph, index,
                                      audit=lambda a, t, d: self._audit(deal.id, "INGEST", a, t, d))
        self._audit(deal.id, "PRAETOR", "ingest", deal.target_name, stats)
        self._say(f"Report ingested: {stats.get('chunks',0)} chunks "
                  f"(detected as {stats.get('detected_kind','?')}).")
        return self._run(deal, graph, index, workstreams)

    def run_company(self, name: str, *, lei: str = "", city: str = "", country: str = "",
                    workstreams: Optional[list[Workstream]] = None, buyer: str = "") -> dict:
        """Diligence on a company selected from the world map — no data room, so it
        runs on live web search (PULSE) + sanctions/registry screening (INTEGRITAS)."""
        self._say(f"Building screening engagement for {name}…")
        factory = DealFactory(self.lake)
        deal = factory.build_from_gleif(name, lei=lei, city=city, country=country, buyer=buyer)
        self.lake.reset_deal(deal.id)
        self.lake.save_deal(deal)
        self._audit(deal.id, "PRAETOR", "plan", deal.target_name,
                    {"source": "gleif", "hq": f"{deal.hq_city} {deal.hq_country}".strip()})
        graph = DealGraph()
        index = HybridIndex()
        factory.seed_target(deal, graph)
        return self._run(deal, graph, index, workstreams)

    def run_deal(self, deal: Deal, *, workstreams: Optional[list[Workstream]] = None) -> dict:
        """Run against an already-ingested deal (rebuilds graph/index from the lake)."""
        graph = DealGraph.load(self.lake, deal.id)
        index = HybridIndex()
        index.add(self.lake.list_chunks(deal.id))
        return self._run(deal, graph, index, workstreams)

    # ------------------------------------------------------------ core run
    def _run(self, deal: Deal, graph: DealGraph, index: HybridIndex,
             workstreams: Optional[list[Workstream]]) -> dict:
        plan = workstreams or DEFAULT_PLAN
        agent_classes = get_agent_classes()

        # live event sink for findings as they are created (across parallel agents)
        def agent_audit(a, t, d=None):
            self._audit(deal.id, "AGENT", a, t, d)
            if a == "finding" and d:
                self._emit(type="finding", workstream=d.get("workstream"),
                           severity=d.get("severity"), claim=d.get("claim", ""))

        ctx = AgentContext(deal=deal, lake=self.lake, llm=self.llm, graph=graph,
                           index=index, audit=agent_audit)

        self._emit(type="plan", target=deal.target_name, deal_id=deal.id,
                   source_kind=deal.source_kind,
                   workstreams=[{"key": w.value, "title": w.title} for w in plan])
        self._say(f"PRAETOR dispatched {len(plan)} specialist workstreams in parallel.")
        results: list[WorkstreamResult] = []

        def _run_one(ws: Workstream) -> WorkstreamResult:
            cls = agent_classes.get(ws.value)
            if cls is None:
                return WorkstreamResult(workstream=ws, status="skipped",
                                        summary="No agent registered.")
            agent = cls(ctx)
            self._audit(deal.id, "PRAETOR", "dispatch", ws.value)
            self._emit(type="agent_start", workstream=ws.value, title=ws.title,
                       mandate=getattr(agent, "mandate", ""))
            try:
                res = agent.run()
            except Exception as e:  # one workstream failing must not sink the run
                res = WorkstreamResult(workstream=ws, status="error", error=str(e),
                                       summary=f"{ws.value} failed: {e}")
            res.finished_at = datetime.now(timezone.utc)
            return res

        with ThreadPoolExecutor(max_workers=min(8, len(plan))) as pool:
            futs = {pool.submit(_run_one, ws): ws for ws in plan}
            for fut in as_completed(futs):
                res = fut.result()
                results.append(res)
                self.lake.save_workstream_result(deal.id, res)
                self._emit(type="agent_done", workstream=res.workstream.value,
                           status=res.status, findings=len(res.findings),
                           max_severity=res.max_severity.value, summary=res.summary)

        all_findings: list[Finding] = [f for r in results for f in r.findings]

        # ---- synthesis -----------------------------------------------------
        self._say("SYNTHESIS is cross-referencing findings between workstreams…")
        synth = SynthesisEngine(deal.id)
        sresult = synth.run(all_findings)
        # the "agents talking to each other": each link ties findings across workstreams
        for x in sresult["cross_refs"]:
            self._emit(type="link", reason=x["reason"], workstreams=x["workstreams"],
                       count=len(x["findings"]))
        for f in sresult["synthesis_findings"]:
            self.lake.save_finding(f)
            self._emit(type="finding", workstream="SYNTHESIS",
                       severity=f.severity.value, claim=f.claim)
        all_findings_with_synth = all_findings + sresult["synthesis_findings"]
        # persist the link mutations made on the originals
        self.lake.save_findings(all_findings)
        if sresult["synthesis_findings"]:
            sres = WorkstreamResult(
                workstream=Workstream.SYNTHESIS,
                summary=f"{len(sresult['synthesis_findings'])} cross-cutting risk(s); "
                        f"{len(sresult['cross_refs'])} cross-reference link(s).",
                findings=sresult["synthesis_findings"],
                finished_at=datetime.now(timezone.utc))
            self.lake.save_workstream_result(deal.id, sres)
            results.append(sres)
        self._audit(deal.id, "SYNTHESIS", "synthesis", deal.id,
                    {"cross_refs": len(sresult["cross_refs"]),
                     "valuation_impacts": len(sresult["valuation_impacts"])})

        # ---- human-in-the-loop gates --------------------------------------
        gates = self._raise_gates(deal, all_findings_with_synth)
        for g in gates:
            self._emit(type="gate", severity=g.severity.value, count=len(g.finding_ids),
                       reason=g.reason)

        # ---- verdict -------------------------------------------------------
        self._say("TRIBUNAL is weighing the evidence and rendering the verdict…")
        verdict = Tribunal(deal, self.llm).render(
            all_findings_with_synth, sresult["valuation_impacts"])
        self.lake.save_verdict(verdict)
        self._audit(deal.id, "TRIBUNAL", "verdict", deal.id,
                    {"recommendation": verdict.recommendation.value,
                     "confidence": verdict.confidence})
        self._emit(type="verdict", recommendation=verdict.recommendation.value,
                   headline=verdict.headline, confidence=verdict.confidence,
                   counts={s.value: len([f for f in all_findings_with_synth if f.severity == s])
                           for s in Severity})
        self._say(f"Verdict: {verdict.recommendation.value}")

        return {
            "deal": deal,
            "results": sorted(results, key=lambda r: -r.max_severity.rank),
            "findings": sorted(all_findings_with_synth, key=lambda f: -f.priority),
            "valuation_impacts": sresult["valuation_impacts"],
            "cross_refs": sresult["cross_refs"],
            "gates": gates,
            "verdict": verdict,
            "graph": graph,
            "audit": self.lake.list_audit(deal.id),
        }

    # ------------------------------------------------------------ resolve gate
    def resolve_gate(self, gate_id: str, *, status: str, resolved_by: str,
                     note: str = "") -> Optional[HumanGate]:
        gate = self.lake.get_gate(gate_id)
        if gate is None:
            return None
        gate.status = status
        gate.resolved_by = resolved_by
        gate.resolved_at = datetime.now(timezone.utc)
        gate.note = note
        self.lake.save_gate(gate)
        self._audit(gate.deal_id, resolved_by, "sign-off", gate_id,
                    {"status": status, "note": note[:200]})
        return gate

    # ------------------------------------------------------------ gates
    def _raise_gates(self, deal: Deal, findings: list[Finding]) -> list[HumanGate]:
        gates: list[HumanGate] = []
        crit = [f for f in findings if f.severity == Severity.CRITICAL]
        high = [f for f in findings if f.severity == Severity.HIGH]
        if crit:
            g = HumanGate(deal_id=deal.id, severity=Severity.CRITICAL,
                          reason="Critical finding(s) require sign-off before the deal can "
                                 "advance (sanctions/integrity or equivalent).",
                          finding_ids=[f.id for f in crit])
            gates.append(g)
        if high:
            g = HumanGate(deal_id=deal.id, severity=Severity.HIGH,
                          reason="High-severity finding(s) require reviewer acceptance and a "
                                 "mitigation plan.",
                          finding_ids=[f.id for f in high])
            gates.append(g)
        for g in gates:
            self.lake.save_gate(g)
            self._audit(deal.id, "PRAETOR", "gate", g.id,
                        {"severity": g.severity.value, "count": len(g.finding_ids)})
        return gates


def assemble_report(lake: Lakehouse, deal_id: str) -> Optional[dict]:
    """Rebuild a full report dict (the shape render_memo / the API expect) from
    persisted artifacts. Synthesis-derived layers (valuation impacts, cross-refs)
    are recomputed deterministically from the stored findings."""
    deal = lake.get_deal(deal_id)
    if deal is None:
        return None
    results = lake.list_workstream_results(deal_id)
    findings = lake.list_findings(deal_id)
    verdict = lake.get_verdict(deal_id)
    gates = lake.list_gates(deal_id)
    audit = lake.list_audit(deal_id)
    base = [f for f in findings if f.workstream != Workstream.SYNTHESIS]
    s = SynthesisEngine(deal_id).run(base)
    return {
        "deal": deal,
        "results": sorted(results, key=lambda r: -r.max_severity.rank),
        "findings": sorted(findings, key=lambda f: -f.priority),
        "valuation_impacts": s["valuation_impacts"],
        "cross_refs": s["cross_refs"],
        "gates": gates,
        "verdict": verdict,
        "graph": DealGraph.load(lake, deal_id),
        "audit": audit,
    }
