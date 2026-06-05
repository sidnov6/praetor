"""Shared contract for every specialist diligence agent."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..knowledge.graph import DealGraph
from ..knowledge.index import HybridIndex, Hit
from ..knowledge.lakehouse import Lakehouse
from ..llm.client import LLMClient
from ..models import (
    Deal, Finding, Severity, SourceRef, SourceType, Workstream, WorkstreamResult,
)


@dataclass
class AgentContext:
    """Everything an agent needs, injected by the orchestrator."""
    deal: Deal
    lake: Lakehouse
    llm: LLMClient
    graph: DealGraph
    index: HybridIndex
    audit: Callable[..., None] = field(default=lambda *a, **k: None)


class DiligenceAgent:
    workstream: Workstream
    name: str = "AGENT"
    # one-line description of the workstream, used in plans and the dashboard
    mandate: str = ""

    def __init__(self, ctx: AgentContext):
        self.ctx = ctx
        self._findings: list[Finding] = []

    # ------------------------------------------------------------------ run
    def run(self) -> WorkstreamResult:  # pragma: no cover - overridden
        raise NotImplementedError

    # ------------------------------------------------------------ helpers
    def finding(self, claim: str, *, severity: Any = Severity.MEDIUM,
                confidence: float = 0.6, detail: str = "",
                source_refs: Optional[list[SourceRef]] = None,
                deal_impact: str = "", tags: Optional[list[str]] = None,
                entities: Optional[list[str]] = None) -> Finding:
        refs = source_refs or []
        # Provenance invariant: no finding without a source_ref. A clean/no-issue
        # result still cites its scan scope (the agent + workstream) as a DERIVED ref.
        if not refs:
            refs = [SourceRef(
                source_type=SourceType.DERIVED,
                title=f"{self.name} scan ({self.ctx.deal.source_kind})",
                locator=self.workstream.value,
                snippet="Derived from this workstream's scan scope; no primary-source hit.")]
        f = Finding(
            deal_id=self.ctx.deal.id, workstream=self.workstream, claim=claim,
            severity=severity, confidence=confidence, detail=detail,
            source_refs=refs, deal_impact=deal_impact,
            tags=tags or [], entities=entities or [], created_by=self.name,
        )
        self._findings.append(f)
        self.ctx.audit("finding", f.id, {"workstream": self.workstream.value,
                                         "severity": f.severity.value, "claim": claim[:160]})
        return f

    def doc_ref(self, doc: dict, locator: str = "", snippet: str = "") -> SourceRef:
        return SourceRef(
            source_type=SourceType.DOCUMENT, source_id=doc.get("id", ""),
            title=doc.get("title", ""), locator=locator, snippet=snippet,
            url=doc.get("url") or None,
        )

    def documents(self, kind: Optional[str] = None) -> list[dict]:
        docs = self.ctx.lake.list_documents(self.ctx.deal.id)
        return [d for d in docs if (kind is None or d.get("kind") == kind)]

    def retrieve(self, query: str, k: int = 6) -> list[Hit]:
        return self.ctx.index.search(query, k=k)

    def topic_scan(self, kinds: list[str], specs: list[dict], *,
                   locator: str = "", once_per_topic: bool = True) -> int:
        """Scan bronze documents of the given `kinds` for each topic spec and emit
        a cited Finding per hit. A spec is:
            {claim, pattern, severity, detail, impact?, tags?, confidence?}
        Returns the number of findings emitted. Keeps everything grounded: each
        finding carries the verbatim snippet + the document it came from."""
        import re
        from .scanning import clause_snippet, locate_line
        docs = [d for k in kinds for d in self.documents(k)]
        emitted = 0
        fired: set[str] = set()
        for spec in specs:
            for d in docs:
                if once_per_topic and spec["claim"] in fired:
                    break
                text = d.get("raw_text", "")
                snip = clause_snippet(text, spec["pattern"], window=spec.get("window", 260))
                if not snip:
                    continue
                # precision guard: skip hypothetical/negated/boilerplate matches
                if spec.get("exclude") and re.search(spec["exclude"], snip, re.I):
                    continue
                loc = locator or locate_line(text, spec["pattern"]) or d.get("meta", {}).get("item", "")
                self.finding(
                    spec["claim"], severity=spec.get("severity", Severity.MEDIUM),
                    confidence=spec.get("confidence", 0.65), detail=spec.get("detail", ""),
                    source_refs=[self.doc_ref(d, locator=str(loc), snippet=snip)],
                    deal_impact=spec.get("impact", ""), tags=spec.get("tags", []))
                fired.add(spec["claim"])
                emitted += 1
                if once_per_topic:
                    break
        return emitted

    # ------------------------------------------------------ labelled context
    # Compact provenance tags so the LLM sees at a glance which REAL source every
    # datum came from. Clear labelling doubles as token economy: the model never
    # has to be told in prose where data lives — it is on every line.
    _SRC_TYPE_LABEL = {
        SourceType.DOCUMENT: "DOC", SourceType.EXTERNAL_API: "API",
        SourceType.REGISTRY: "REGISTRY", SourceType.SANCTIONS_LIST: "SANCTIONS",
        SourceType.NEWS: "WEB/NEWS", SourceType.DERIVED: "DERIVED",
    }

    def src_label(self, ref: SourceRef) -> str:
        """A short source label for one evidence line. SourceRef.title already
        carries the precise source (e.g. 'FY 10-K · Item 3', 'SEC XBRL · …',
        'OpenSanctions · …', 'GLEIF LEI · …'); fall back to the type + locator."""
        title = (ref.title or "").strip()
        if title:
            return title[:64]
        base = self._SRC_TYPE_LABEL.get(ref.source_type, ref.source_type.value.upper())
        return f"{base} {ref.locator}".strip()

    def evidence_digest(self, *, limit: int = 14, header: Optional[list[str]] = None) -> str:
        """Build the LLM context for this agent: clearly labelled and token-light.

        TARGET line, an optional header, a DATA SOURCES line listing every source
        consulted, then findings as '[SEV] claim | SOURCE' — so the model knows
        exactly which real source each datum came from without any prose."""
        deal = self.ctx.deal
        hq = " ".join(x for x in (deal.hq_city, deal.hq_country) if x)
        lines = [f"TARGET: {deal.target_name}" + (f" (HQ {hq})" if hq else "")]
        for h in (header or []):
            lines.append(h)
        sources, seen = [], set()
        for f in self._findings:
            for r in f.source_refs:
                lbl = self.src_label(r)
                if lbl and lbl.lower() not in seen:
                    seen.add(lbl.lower())
                    sources.append(lbl)
        if sources:
            lines.append("DATA SOURCES: " + " | ".join(sources[:10]))
        lines.append("FINDINGS [SEV | claim | source]:")
        for f in sorted(self._findings, key=lambda x: -x.priority)[:limit]:
            src = self.src_label(f.source_refs[0]) if f.source_refs else "uncited"
            lines.append(f"- [{f.severity.value.upper()}] {f.claim} | {src}")
        return "\n".join(lines)

    def narrate(self, role: str, instruction: str, evidence: str,
                fallback: str = "", tier: str = "reasoning", max_tokens: int = 700) -> str:
        """Have the agent lead write a short reasoning memo over the findings.
        The LLM never invents evidence — it summarises what extraction found."""
        system = (
            f"You are {self.name}, the {self.workstream.title} lead on an M&A diligence "
            f"engagement. {role} The context below is pre-extracted from real sources: "
            "the DATA SOURCES line names every source consulted, and each FINDINGS line "
            "is '[SEVERITY] claim | SOURCE'. Reference the relevant source(s); use ONLY "
            "this evidence and never invent facts. Be precise, sober and concise."
        )
        user = f"TASK: {instruction}\n\n{evidence}"
        text = self.ctx.llm.chat(system, user, tier=tier, max_tokens=max_tokens)
        if text.startswith("[offline synthesis]") and fallback:
            return fallback
        return text

    def result(self, summary: str, narrative: str = "", status: str = "complete",
               error: Optional[str] = None) -> WorkstreamResult:
        from datetime import datetime, timezone
        return WorkstreamResult(
            workstream=self.workstream, summary=summary, narrative=narrative,
            findings=self._findings, status=status, error=error,
            finished_at=datetime.now(timezone.utc),
        )


# Registry populated by importing the concrete agents below.
ALL_AGENTS: dict[str, type[DiligenceAgent]] = {}


def register(cls: type[DiligenceAgent]) -> type[DiligenceAgent]:
    ALL_AGENTS[cls.workstream.value] = cls
    return cls


def get_agent_classes() -> dict[str, type[DiligenceAgent]]:
    # import lazily to avoid circulars; populates ALL_AGENTS via @register
    from . import (integritas, fiscus, lex, agora, census, people, cyber, esg,  # noqa: F401
                   pulse)
    return dict(ALL_AGENTS)
