"""CYBER — IT / Technology / Privacy.

Reads the 10-K Item 1C (Cybersecurity) — mandatory since FY2023 — plus data /
privacy risk factors. Assesses incident history, governance of cyber risk, and
GDPR / data-protection exposure (material for EU-facing targets).
"""
from __future__ import annotations

from ..models import Severity, Workstream, WorkstreamResult
from .base import DiligenceAgent, register

_SPECS = [
    {"claim": "Past cybersecurity incident / breach disclosed",
     # require genuine past-occurrence phrasing, not governance/process prose
     "pattern": r"(?:we|have|has)\s+(?:previously\s+|in the past\s+)?(?:experienced|"
                r"suffered|been subject to|been the target of|identified)\s+"
                r"(?:\w+\s+){0,4}?(?:data breach|breach of|security breach|ransomware|"
                r"cyber-?attack|unauthorized access)",
     "exclude": r"\bnot\b|\bno\b|\bmay\b|\bcould\b|potential|if (?:we|a|an)|"
                r"escalation|protocol|determining|criteria|in the future",
     "severity": Severity.HIGH, "confidence": 0.7, "tags": ["cyber", "incident"],
     "impact": "Incident remediation, notification liability and indemnity.",
     "detail": "A disclosed past security incident is a concrete exposure — confirm scope, "
               "remediation and residual liability."},
    {"claim": "Material reliance on IT systems / cyber-risk dependence disclosed",
     "pattern": r"depend(?:ent|ence)? on.{0,30}(?:information technology|systems)|"
                r"disruption.{0,30}(?:systems|IT)|system (?:failure|outage)",
     "exclude": r"risk management (?:process|program)|oversee|oversight|governance",
     "severity": Severity.LOW, "tags": ["cyber", "dependence"],
     "impact": "IT resilience and continuity diligence.",
     "detail": "Operations depend materially on IT systems; assess resilience, DR and the "
               "cyber programme maturity."},
    {"claim": "GDPR / data-protection / privacy exposure disclosed",
     # require a named regime or a regulatory/exposure context, not bare 'data protection'
     "pattern": r"\bGDPR\b|\bCCPA\b|general data protection regulation|"
                r"data protection (?:law|regulation|authority|act)|data privacy law|"
                r"personal data.{0,40}(?:breach|processing|regulat|transfer|consent)|"
                r"cross[- ]border (?:personal )?data (?:transfer|flow)",
     "severity": Severity.MEDIUM, "tags": ["cyber", "privacy", "gdpr"],
     "impact": "Privacy-compliance review; EU data-residency and DPA coverage.",
     "detail": "Data-protection / GDPR/CCPA exposure — review compliance posture, processing "
               "agreements and breach history (material for EU targets)."},
    {"claim": "Cyber-risk governance / board oversight described",
     "pattern": r"board.{0,40}(?:oversee|oversight).{0,40}(?:cyber|risk)|"
                r"(?:risk committee|audit committee).{0,40}cyber|incident response (?:plan|process)",
     "severity": Severity.INFO, "tags": ["cyber", "governance"],
     "impact": "Confirms governance maturity (mitigant).",
     "detail": "Item 1C describes cyber-risk governance / incident response — a positive "
               "governance signal to validate operationally."},
]


@register
class CyberAgent(DiligenceAgent):
    workstream = Workstream.CYBER
    name = "CYBER"
    mandate = ("IT / tech / privacy: cyber incident history, IT dependence, cyber-risk "
               "governance and GDPR / data-protection exposure.")

    def run(self) -> WorkstreamResult:
        n = self.topic_scan(["it_security", "risk_factors", "report"], _SPECS)
        if n == 0:
            self.finding("No acute cyber/privacy risks surfaced in the public filings",
                         severity=Severity.INFO, confidence=0.5,
                         detail="Item 1C Cybersecurity and data/privacy risk factors were scanned.",
                         tags=["cyber", "clean"])
        summary = (f"Cyber & privacy review: "
                   f"{len([f for f in self._findings if f.severity.rank >= 2])} material flag(s) "
                   f"from Item 1C and privacy disclosures.")
        narrative = self.narrate(
            role="Write the IT / cybersecurity / privacy due-diligence summary.",
            instruction="Summarise incident history, IT dependence, cyber governance and "
                        "GDPR/data-protection exposure. 130 words max.",
            evidence=self.evidence_digest(),
            fallback=self._fallback(summary), max_tokens=480)
        return self.result(summary=summary, narrative=narrative)

    def _fallback(self, summary: str) -> str:
        lines = [f"## IT / Cyber / Privacy — {self.ctx.deal.target_name}", "", summary,
                 "", "### Findings"]
        for f in sorted(self._findings, key=lambda x: -x.priority):
            lines.append(f"- [{f.severity.value.upper()}] {f.claim}")
        return "\n".join(lines)
