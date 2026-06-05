"""ESG — Environmental, Social & Governance.

Reads Risk Factors, Business and Legal Proceedings for environmental liabilities,
regulatory/climate transition exposure, governance flags and supply-chain
obligations (EU CSRD reporting, German LkSG supply-chain due-diligence).
"""
from __future__ import annotations

from ..models import Severity, Workstream, WorkstreamResult
from .base import DiligenceAgent, register

_SPECS = [
    {"claim": "Environmental liability / remediation exposure disclosed",
     "pattern": r"environmental (?:liabilit|remediation|contamination|cleanup)|hazardous "
                r"(?:material|substance|waste)|superfund|soil contamination|groundwater|"
                r"\bspill(?:s|ed|age)?\b|emissions (?:liabilit|allowance)",
     "severity": Severity.MEDIUM, "tags": ["esg", "environmental"],
     "impact": "Environmental reserve, remediation indemnity / escrow.",
     "detail": "Environmental liabilities can be long-tailed and material — size reserves and "
               "seek specific environmental indemnity."},
    {"claim": "Climate-transition / regulatory ESG exposure disclosed",
     "pattern": r"climate change|greenhouse gas|\bcarbon (?:emission|tax|price|credit|"
                r"footprint|neutral)|transition risk|environmental regulation|"
                r"emission(?:s)? (?:standard|regulation)|net[- ]zero|decarboni",
     "severity": Severity.LOW, "tags": ["esg", "climate"],
     "impact": "Transition-risk and compliance-capex sensitivity.",
     "detail": "Climate / environmental-regulation exposure affecting compliance capex and "
               "long-run demand."},
    {"claim": "Supply-chain ESG / human-rights obligations disclosed (CSRD / LkSG)",
     "pattern": r"supply chain.{0,40}(?:due diligence|human rights|forced labor|"
                r"conflict mineral|sustainab)|CSRD|LkSG|forced labor|conflict minerals|"
                r"modern slavery|uyghur",
     "severity": Severity.MEDIUM, "tags": ["esg", "supply-chain", "lksg", "csrd"],
     "impact": "Supply-chain due-diligence compliance (EU CSRD / German LkSG).",
     "detail": "Supply-chain human-rights / sustainability obligations (CSRD reporting, LkSG "
               "due-diligence) — confirm programme and traceability."},
    {"claim": "Governance flag disclosed (controls, related-party, board)",
     "pattern": r"material weakness|significant deficiency|related[- ]party transaction|"
                r"controlled company|dual[- ]class|conflict of interest",
     "severity": Severity.MEDIUM, "tags": ["esg", "governance"],
     "impact": "Governance remediation / enhanced reps.",
     "detail": "Governance signal (controls weakness, related-party dealings, control "
               "structure) — assess oversight quality."},
]


@register
class EsgAgent(DiligenceAgent):
    workstream = Workstream.ESG
    name = "ESG"
    mandate = ("Environmental, social & governance: environmental liabilities, climate "
               "transition, supply-chain (CSRD / LkSG) and governance flags.")

    def run(self) -> WorkstreamResult:
        n = self.topic_scan(["risk_factors", "commercial", "litigation", "controls", "report"], _SPECS)
        if n == 0:
            self.finding("No acute ESG risks surfaced in the public filings",
                         severity=Severity.INFO, confidence=0.5,
                         detail="Environmental, climate, supply-chain and governance "
                                "disclosures were scanned.",
                         tags=["esg", "clean"])
        summary = (f"ESG review: {len([f for f in self._findings if f.severity.rank >= 2])} "
                   f"material ESG/governance flag(s).")
        narrative = self.narrate(
            role="Write the ESG due-diligence summary.",
            instruction="Summarise environmental liabilities, climate-transition exposure, "
                        "supply-chain obligations (CSRD/LkSG) and governance. 130 words max.",
            evidence=self.evidence_digest(),
            fallback=self._fallback(summary), max_tokens=480)
        return self.result(summary=summary, narrative=narrative)

    def _fallback(self, summary: str) -> str:
        lines = [f"## ESG — {self.ctx.deal.target_name}", "", summary, "", "### Findings"]
        for f in sorted(self._findings, key=lambda x: -x.priority):
            lines.append(f"- [{f.severity.value.upper()}] {f.claim}")
        return "\n".join(lines)
