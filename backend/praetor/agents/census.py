"""CENSUS — Tax.

Combines reported tax figures (XBRL: income-tax expense, deferred tax, NOL carry-
forwards where tagged) with the 10-K's tax risk disclosures: effective-rate
volatility, loss carryforwards, foreign/transfer-pricing exposure and audits.
"""
from __future__ import annotations

from ..models import Severity, SourceRef, SourceType, Workstream, WorkstreamResult
from ..sources.edgar import EdgarSource
from .base import DiligenceAgent, register

_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_TAX_EXP = ["IncomeTaxExpenseBenefit"]
_PRETAX = ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
           "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"]
_NOL = ["OperatingLossCarryforwards", "DeferredTaxAssetsOperatingLossCarryforwards"]

_SPECS = [
    {"claim": "Net operating loss carryforwards disclosed (utilisation / expiry risk)",
     "pattern": r"net operating loss(?:es)? carryforward|loss carryforward|"
                r"section 382|change of ownership.{0,40}limit",
     "severity": Severity.MEDIUM, "tags": ["tax", "nol"],
     "impact": "NOLs may be limited on change of control (e.g. §382); value carefully.",
     "detail": "NOL carryforwards can be a tax asset but are often limited by ownership "
               "change — quantify usable balance post-acquisition."},
    {"claim": "Effective-tax-rate volatility / uncertain tax positions disclosed",
     "pattern": r"effective tax rate.{0,60}(?:vary|fluctuat|differ)|uncertain tax position|"
                r"unrecognized tax benefit",
     "severity": Severity.MEDIUM, "tags": ["tax", "etr"],
     "impact": "Tax exposure reserve; reps & specific indemnity.",
     "detail": "Uncertain tax positions / ETR volatility signal contingent tax exposure to "
               "size and protect against."},
    {"claim": "Foreign operations / transfer-pricing tax exposure disclosed",
     "pattern": r"transfer pricing|foreign (?:tax|jurisdiction).{0,40}(?:audit|examination|"
                r"dispute)|repatriat|permanent establishment",
     "severity": Severity.MEDIUM, "tags": ["tax", "transfer-pricing"],
     "impact": "Cross-border structuring and TP documentation review.",
     "detail": "Cross-border tax / transfer-pricing exposure warrants TP documentation "
               "review and structuring advice."},
    {"claim": "Ongoing tax audit / examination disclosed",
     "pattern": r"(?:currently |presently )?under (?:examination|audit) by"
                r"(?:\s+\w+){0,5}?\s+(?:tax|revenue|IRS)|"
                r"(?:IRS|tax authorit\w+)\s+(?:is|are|has|have|recently)?\s*"
                r"(?:currently )?(?:examining|auditing|conducting an audit|issued a notice)|"
                r"received a (?:notice|assessment) (?:of|from).{0,30}tax",
     "exclude": r"\bmay\b|\bcould\b|from time to time|subject to (?:a |various |audit|"
                r"examination)|in the (?:ordinary|normal) course|interpretations of",
     "severity": Severity.HIGH, "tags": ["tax", "audit"],
     "impact": "Specific tax indemnity / escrow pending resolution.",
     "detail": "An open tax audit is a quantifiable contingent liability — seek a specific "
               "indemnity or escrow."},
]


def _fmt(v):
    a = abs(v)
    return f"${v/1e9:.2f}bn" if a >= 1e9 else f"${v/1e6:.1f}m" if a >= 1e6 else f"${v:,.0f}"


@register
class CensusAgent(DiligenceAgent):
    workstream = Workstream.CENSUS
    name = "CENSUS"
    mandate = ("Tax: effective-rate volatility, NOLs/carryforwards, transfer-pricing "
               "and audit exposure, structuring notes.")

    def run(self) -> WorkstreamResult:
        self._effective_rate()
        n = self.topic_scan(["risk_factors", "financials", "tax", "report"], _SPECS)
        if not self._findings:
            self.finding("No acute tax exposures surfaced in the public filings",
                         severity=Severity.INFO, confidence=0.5,
                         detail="Reported tax figures and tax risk disclosures were reviewed.",
                         tags=["tax", "clean"])
        summary = (f"Tax review: {len([f for f in self._findings if f.severity.rank >= 2])} "
                   f"material tax flag(s) from reported figures and disclosures.")
        narrative = self.narrate(
            role="Write the tax due-diligence summary.",
            instruction="Summarise effective-rate, NOL utilisation, transfer-pricing and any "
                        "audit exposure. 130 words max.",
            evidence=self.evidence_digest(),
            fallback=self._fallback(summary), max_tokens=500)
        return self.result(summary=summary, narrative=narrative)

    def _effective_rate(self) -> None:
        cik = (self.ctx.deal.known_structure or {}).get("cik", "")
        if not cik:
            return
        edgar = EdgarSource(lake=self.ctx.lake)
        tax = edgar.financial_series(cik, _TAX_EXP)
        pre = edgar.financial_series(cik, _PRETAX)
        ty = sorted(tax.get("by_year", {}))
        if not ty:
            return
        y = ty[-1]
        t = tax["by_year"][y]
        p = pre.get("by_year", {}).get(y)
        ref = SourceRef(source_type=SourceType.EXTERNAL_API, source_id=tax.get("concept", ""),
                        title=f"SEC XBRL · Income tax expense (FY{y})",
                        locator=f"FY{y}={_fmt(t)}", url=_FACTS_URL.format(cik=cik))
        if p and p != 0:
            etr = t / p * 100
            sev = Severity.LOW
            note = f"Reported effective tax rate ~{etr:.0f}% in FY{y}."
            if etr < 5 or etr > 40:
                sev = Severity.MEDIUM
                note += " Materially off the statutory band — investigate drivers (credits, "
                note += "valuation allowance, foreign mix)."
            self.finding(f"Effective tax rate ~{etr:.0f}% in FY{y}",
                         severity=sev, confidence=0.7, detail=note,
                         source_refs=[ref], tags=["tax", "etr"])

    def _fallback(self, summary: str) -> str:
        lines = [f"## Tax Review — {self.ctx.deal.target_name}", "", summary, "", "### Findings"]
        for f in sorted(self._findings, key=lambda x: -x.priority):
            lines.append(f"- [{f.severity.value.upper()}] {f.claim}")
        return "\n".join(lines)
