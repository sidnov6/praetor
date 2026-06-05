"""AGORA — Commercial.

Reads the 10-K Business (Item 1) and Risk Factors (Item 1A) for market position,
competition, demand/pricing dynamics and customer concentration — the commercial
quality lens that complements FISCUS's numbers.
"""
from __future__ import annotations

from ..models import Severity, Workstream, WorkstreamResult
from .base import DiligenceAgent, register

_SPECS = [
    {"claim": "Intense competition / pricing pressure disclosed",
     "pattern": r"intense(?:ly)? competit|highly competitive|pricing pressure|"
                r"competitive pressures?|average selling price.{0,40}declin",
     "severity": Severity.MEDIUM, "tags": ["commercial", "competition"],
     "impact": "Pricing-power and growth-quality risk; stress the commercial plan.",
     "detail": "Filing flags a highly competitive market or ASP pressure — a check on "
               "pricing power and growth durability."},
    {"claim": "Customer / revenue concentration risk disclosed",
     "pattern": r"limited number of (?:large )?customers|substantial portion of (?:our )?"
                r"(?:net )?(?:sales|revenue)|customer concentration|one customer|"
                r"a few customers",
     "severity": Severity.MEDIUM, "tags": ["commercial", "concentration"],
     "impact": "Concentration discount; reconcile with FISCUS.",
     "detail": "Revenue concentrated in a few customers raises churn and bargaining-power "
               "risk; cross-check against FISCUS concentration finding."},
    {"claim": "Demand cyclicality / end-market dependence disclosed",
     "pattern": r"cyclical|seasonal|dependent on (?:the )?(?:demand|government|subsid)|"
                r"reduction or elimination of government (?:incentives|subsidies)|tariff",
     "severity": Severity.MEDIUM, "tags": ["commercial", "demand"],
     "impact": "Cyclicality / policy dependence affects forecast confidence.",
     "detail": "Demand exposed to cycles, subsidies, tariffs or policy — model downside "
               "scenarios and the durability of the growth thesis."},
    {"claim": "Supply-chain / input-cost concentration disclosed",
     "pattern": r"single[- ]source|sole[- ]source|limited number of suppliers|"
                r"reliance on (?:a |certain |key )?suppliers|dependent on (?:certain |key )?"
                r"suppliers|supplier concentration",
     "exclude": r"do(?:es)? not (?:rely|depend)|not (?:reliant|dependent)|"
                r"reduce[sd]? (?:our )?reliance|diversif|no single",
     "severity": Severity.LOW, "tags": ["commercial", "supply-chain"],
     "impact": "Input continuity and cost-pass-through risk.",
     "detail": "Supplier concentration or input-cost exposure can compress margins and "
               "disrupt delivery."},
]


@register
class AgoraAgent(DiligenceAgent):
    workstream = Workstream.AGORA
    name = "AGORA"
    mandate = ("Commercial: market position, competition, pricing power, demand "
               "dynamics and customer concentration.")

    def run(self) -> WorkstreamResult:
        n = self.topic_scan(["commercial", "risk_factors", "report"], _SPECS)
        if n == 0:
            self.finding(
                "No acute commercial risks surfaced in the public filings",
                severity=Severity.INFO, confidence=0.5,
                detail="Business and Risk Factor sections were scanned for competition, "
                       "concentration and demand signals.",
                tags=["commercial", "clean"])
        summary = (f"Commercial scan of Business & Risk Factors: "
                   f"{len([f for f in self._findings if f.severity.rank >= 2])} material "
                   f"commercial flag(s).")
        narrative = self.narrate(
            role="Write the commercial due-diligence summary.",
            instruction="Summarise market position, competitive intensity, demand drivers "
                        "and concentration from the filings. 140 words max.",
            evidence=self.evidence_digest(),
            fallback=self._fallback(summary), max_tokens=500)
        return self.result(summary=summary, narrative=narrative)

    def _fallback(self, summary: str) -> str:
        lines = [f"## Commercial Assessment — {self.ctx.deal.target_name}", "", summary,
                 "", "### Signals"]
        for f in sorted(self._findings, key=lambda x: -x.priority):
            lines.append(f"- [{f.severity.value.upper()}] {f.claim}")
        return "\n".join(lines)
