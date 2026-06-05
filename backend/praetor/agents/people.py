"""PEOPLE — Human Resources.

Reads the 10-K Human Capital disclosure (Item 1) and the DEF 14A proxy for the
people-risk lens: key-person dependence, change-of-control payouts (golden
parachutes), severance, equity acceleration, pension/benefit obligations and
labour/employment exposure.
"""
from __future__ import annotations

from ..models import Severity, Workstream, WorkstreamResult
from .base import DiligenceAgent, register

_SPECS = [
    {"claim": "Change-of-control / severance payouts disclosed (golden parachutes)",
     "pattern": r"change[ -]in[ -]control|change of control|golden parachute|"
                r"severance|accelerat(?:e|ion) of (?:equity|vesting|options)|"
                r"double[- ]trigger",
     "severity": Severity.MEDIUM, "tags": ["hr", "change-of-control"],
     "impact": "Quantify CoC payouts; deduct from equity value / negotiate treatment.",
     "detail": "Executive change-of-control and severance arrangements create cash/equity "
               "outflows on the transaction — quantify and allocate."},
    {"claim": "Key-person dependence disclosed",
     "pattern": r"key (?:person|personnel|employee|management)|depend(?:ent|ence) on "
                r"(?:our )?(?:senior )?(?:management|key)|loss of (?:key|senior)|"
                r"attract and retain",
     "severity": Severity.MEDIUM, "tags": ["hr", "key-person"],
     "impact": "Retention packages / key-person CPs at closing.",
     "detail": "Reliance on key individuals is a continuity risk — secure retention and "
               "non-compete arrangements."},
    {"claim": "Pension / post-employment benefit obligations disclosed",
     "pattern": r"pension|defined benefit|post[- ]retirement|post[- ]employment benefit|"
                r"unfunded",
     "severity": Severity.LOW, "tags": ["hr", "pension"],
     "impact": "Treat unfunded benefit obligations as debt-like in the bridge.",
     "detail": "Defined-benefit / post-employment obligations may be debt-like; confirm "
               "funded status with FISCUS."},
    {"claim": "Labour / employment-law or union exposure disclosed",
     "pattern": r"collective bargaining|\bunion(?:s|ized|ised)?\b|works council|"
                r"labor (?:dispute|relations)|employment (?:claim|litigation|practices)|"
                r"wage and hour",
     "severity": Severity.LOW, "tags": ["hr", "labour"],
     "impact": "Employment-law reps & warranties.",
     "detail": "Labour-relations or employment-practice exposure to cover via reps and "
               "warranties."},
]


@register
class PeopleAgent(DiligenceAgent):
    workstream = Workstream.PEOPLE
    name = "PEOPLE"
    mandate = ("Human resources: key-person dependence, change-of-control payouts, "
               "pension/benefit liabilities and employment exposure.")

    def run(self) -> WorkstreamResult:
        n = self.topic_scan(["proxy", "commercial", "risk_factors", "report"], _SPECS)
        if n == 0:
            self.finding("No acute people/HR risks surfaced in the public filings",
                         severity=Severity.INFO, confidence=0.5,
                         detail="Human-capital disclosure and the proxy were scanned for "
                                "key-person, change-of-control and benefit exposure.",
                         tags=["hr", "clean"])
        summary = (f"People review: {len([f for f in self._findings if f.severity.rank >= 2])} "
                   f"material HR flag(s).")
        narrative = self.narrate(
            role="Write the HR / people due-diligence summary.",
            instruction="Summarise key-person dependence, change-of-control payouts, pension "
                        "obligations and labour exposure. 130 words max.",
            evidence=self.evidence_digest(),
            fallback=self._fallback(summary), max_tokens=480)
        return self.result(summary=summary, narrative=narrative)

    def _fallback(self, summary: str) -> str:
        lines = [f"## People & HR — {self.ctx.deal.target_name}", "", summary, "", "### Findings"]
        for f in sorted(self._findings, key=lambda x: -x.priority):
            lines.append(f"- [{f.severity.value.upper()}] {f.claim}")
        return "\n".join(lines)
