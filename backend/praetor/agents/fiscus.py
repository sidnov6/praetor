"""FISCUS — Financial / Quality of Earnings.

Works off the issuer's *real* reported numbers (SEC XBRL companyfacts) plus the
MD&A (10-K Item 7). Builds a multi-year revenue / margin / cash trend, then
flags quality-of-earnings signals: revenue decline, margin compression, losses,
weak operating cash conversion, and leverage. Every figure cites the XBRL
concept + fiscal year it came from.
"""
from __future__ import annotations

from ..models import Severity, SourceRef, SourceType, Workstream, WorkstreamResult
from ..sources.edgar import EdgarSource
from .base import DiligenceAgent, register

_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

_REVENUE = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues",
            "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax"]
_NET_INCOME = ["NetIncomeLoss", "ProfitLoss"]
_OP_INCOME = ["OperatingIncomeLoss"]
_GROSS = ["GrossProfit"]
_OCF = ["NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]
_ASSETS = ["Assets"]
_LIAB = ["Liabilities"]
_DEBT = ["LongTermDebtNoncurrent", "LongTermDebt", "DebtCurrent"]


def _fmt(v: float) -> str:
    a = abs(v)
    if a >= 1e9:
        return f"${v/1e9:.2f}bn"
    if a >= 1e6:
        return f"${v/1e6:.1f}m"
    return f"${v:,.0f}"


@register
class FiscusAgent(DiligenceAgent):
    workstream = Workstream.FISCUS
    name = "FISCUS"
    mandate = ("Quality of earnings: revenue quality and trend, margin bridge, "
               "cash conversion, leverage and concentration from reported financials.")

    def run(self) -> WorkstreamResult:
        cik = (self.ctx.deal.known_structure or {}).get("cik", "")
        if not cik:
            return self._report_financials()
        edgar = EdgarSource(lake=self.ctx.lake)
        rev = edgar.financial_series(cik, _REVENUE)
        ni = edgar.financial_series(cik, _NET_INCOME)
        op = edgar.financial_series(cik, _OP_INCOME)
        gp = edgar.financial_series(cik, _GROSS)
        ocf = edgar.financial_series(cik, _OCF)
        assets = edgar.financial_series(cik, _ASSETS)
        liab = edgar.financial_series(cik, _LIAB)

        if not rev.get("by_year"):
            return self.result("XBRL financials could not be retrieved.", status="partial")

        self._revenue_trend(cik, rev)
        self._profitability(cik, rev, ni, op, gp)
        self._cash_conversion(cik, ni, ocf)
        self._leverage(cik, assets, liab)
        self._concentration()

        summary = self._summary(rev, ni)
        narrative = self.narrate(
            role="Write the Quality-of-Earnings summary for an investment committee.",
            instruction="Summarise revenue quality and trend, profitability and margins, "
                        "cash conversion and leverage. Be sober; flag any normalization "
                        "concerns. 160 words max.",
            evidence=self.evidence_digest(), fallback=self._fallback(summary), max_tokens=550)
        return self.result(summary=summary, narrative=narrative)

    # ------------------------------------------------- report-prose QoE (no XBRL)
    def _report_financials(self) -> WorkstreamResult:
        """When the deal is built from an uploaded report (no SEC XBRL), scan the
        document prose for quality-of-earnings red flags."""
        specs = [
            {"claim": "Going-concern doubt disclosed", "severity": Severity.HIGH,
             "pattern": r"going concern|substantial doubt about (?:its|our|the) ability to continue",
             "confidence": 0.75, "tags": ["qoe", "going-concern"],
             "impact": "Solvency risk — fundamental to valuation and deal viability.",
             "detail": "A going-concern qualification is a fundamental solvency red flag."},
            {"claim": "Debt covenant breach / default disclosed", "severity": Severity.HIGH,
             "pattern": r"breach(?:ed)? (?:a |the |its )?covenant|covenant (?:breach|default|"
                        r"violation)|in default under|event of default|waiver of (?:the )?covenant",
             "confidence": 0.7, "tags": ["qoe", "leverage", "covenant"],
             "impact": "Debt acceleration risk; renegotiate or treat as debt-like.",
             "detail": "A covenant breach/default can trigger acceleration of debt."},
            {"claim": "Financial restatement disclosed", "severity": Severity.HIGH,
             "pattern": r"restat(?:e|ed|ement) (?:of |its |our |the )?(?:financial|prior|"
                        r"previously)|prior[- ]period (?:adjustment|error)",
             "exclude": r"\bno (?:material )?restat|not (?:be )?restat|never restat",
             "confidence": 0.65, "tags": ["qoe", "restatement"],
             "impact": "Earnings reliability concern; extend QoE scope.",
             "detail": "A restatement undermines the reliability of reported earnings."},
            {"claim": "Net loss / unprofitability disclosed", "severity": Severity.MEDIUM,
             # require P&L context, not a litigation/impairment 'loss' line item
             "pattern": r"\bnet loss\b|net loss (?:of|for)|operating loss(?: of)?|"
                        r"incurred (?:a |significant |substantial )?(?:net |operating )?loss",
             "exclude": r"litigation loss|impairment loss|loss contingenc|credit loss|"
                        r"loss on (?:the )?(?:sale|disposal|extinguish)",
             "confidence": 0.6, "tags": ["qoe", "profitability"],
             "impact": "Affects valuation basis and earn-out structuring.",
             "detail": "Reported losses; normalize and assess the path to profitability."},
            {"claim": "Asset impairment / write-down disclosed", "severity": Severity.MEDIUM,
             "pattern": r"impairment (?:charge|loss|of)|wrote down|write-?down|goodwill impair",
             "confidence": 0.6, "tags": ["qoe", "impairment"],
             "impact": "Non-cash hit; confirm one-off vs. recurring.",
             "detail": "Impairments may flag overstated asset values or weak performance."},
            {"claim": "Liquidity / cash-flow constraint disclosed", "severity": Severity.MEDIUM,
             "pattern": r"liquidity (?:risk|constraint|concern|shortfall)|insufficient (?:cash|"
                        r"liquidity|funds)|negative (?:operating )?cash flow|cash burn",
             "confidence": 0.6, "tags": ["qoe", "cash", "liquidity"],
             "impact": "Funding need; size the gap and runway.",
             "detail": "Liquidity strain affects deal funding and working-capital peg."},
            {"claim": "Revenue decline disclosed", "severity": Severity.MEDIUM,
             "pattern": r"revenue(?:s)? (?:declined|decreased|fell|dropped|down)|"
                        r"(?:decline|decrease|reduction) in (?:net )?(?:revenue|sales)",
             "confidence": 0.55, "tags": ["qoe", "revenue"],
             "impact": "Top-line trend; build a normalized run-rate.",
             "detail": "A top-line decline warrants a structural-vs-one-off analysis."},
        ]
        self.topic_scan(["report", "financials"], specs)
        self._concentration()
        if not self._findings:
            self.finding(
                "No acute financial red flags surfaced in the provided report",
                severity=Severity.INFO, confidence=0.4,
                detail="The uploaded document was scanned for going-concern, covenant, "
                       "restatement, loss, impairment and liquidity signals. Without "
                       "structured financials, a full QoE needs the underlying schedules.",
                tags=["qoe", "report"])
        summary = (f"Report-based QoE scan: "
                   f"{len([f for f in self._findings if f.severity.rank >= 2])} material "
                   f"financial flag(s) (no structured XBRL available).")
        narrative = self.narrate(
            role="Write the Quality-of-Earnings summary from the provided report.",
            instruction="Summarise the financial red flags found in the document. Note that "
                        "structured financials were not available. 140 words max.",
            evidence=self.evidence_digest(), fallback=self._fallback(summary), max_tokens=480)
        return self.result(summary=summary, narrative=narrative,
                           status="partial")

    # ----------------------------------------------------------- helpers
    def _ref(self, cik: str, series: dict, fy: int, value) -> SourceRef:
        return SourceRef(
            source_type=SourceType.EXTERNAL_API, source_id=series.get("concept", ""),
            title=f"SEC XBRL · {series.get('label', series.get('concept',''))} (FY{fy})",
            locator=f"FY{fy}={_fmt(value)}", url=_FACTS_URL.format(cik=cik),
            snippet=f"{series.get('concept','')} FY{fy} = {value} {series.get('unit','USD')}")

    def _last_two(self, series: dict):
        yrs = sorted(series.get("by_year", {}))
        if len(yrs) < 2:
            return (None, None, None, None)
        y1, y0 = yrs[-1], yrs[-2]
        return (y1, series["by_year"][y1], y0, series["by_year"][y0])

    def _revenue_trend(self, cik, rev) -> None:
        y1, v1, y0, v0 = self._last_two(rev)
        if y1 is None:
            return
        growth = (v1 - v0) / abs(v0) * 100 if v0 else 0.0
        ref1 = self._ref(cik, rev, y1, v1)
        ref0 = self._ref(cik, rev, y0, v0)
        if growth <= -10:
            self.finding(
                f"Revenue declined {growth:.0f}% in FY{y1} ({_fmt(v0)}→{_fmt(v1)})",
                severity=Severity.HIGH, confidence=0.85,
                detail="A double-digit top-line contraction warrants a normalized run-rate "
                       "and a hard look at one-off vs. structural drivers.",
                source_refs=[ref1, ref0], deal_impact="Purchase-price / earn-out sensitivity.",
                tags=["revenue", "qoe"])
        elif growth < 0:
            self.finding(
                f"Revenue down {growth:.0f}% in FY{y1} ({_fmt(v0)}→{_fmt(v1)})",
                severity=Severity.MEDIUM, confidence=0.8,
                detail="Modest top-line decline; confirm whether demand or pricing-led.",
                source_refs=[ref1, ref0], tags=["revenue", "qoe"])
        else:
            self.finding(
                f"Revenue grew {growth:.0f}% in FY{y1} ({_fmt(v0)}→{_fmt(v1)})",
                severity=Severity.INFO, confidence=0.85,
                detail="Top-line growth; assess quality (volume vs. price, one-offs, "
                       "channel) before crediting it to run-rate.",
                source_refs=[ref1, ref0], tags=["revenue", "qoe"])

    def _profitability(self, cik, rev, ni, op, gp) -> None:
        y1, v1, y0, v0 = self._last_two(rev)
        if y1 is None:
            return
        # net margin
        if ni.get("by_year", {}).get(y1) is not None and v1:
            n1 = ni["by_year"][y1]
            margin = n1 / v1 * 100
            if n1 < 0:
                self.finding(
                    f"Net loss of {_fmt(n1)} in FY{y1} (net margin {margin:.0f}%)",
                    severity=Severity.HIGH, confidence=0.85,
                    detail="Bottom-line loss; QoE must distinguish operating losses from "
                           "impairments and other non-cash items.",
                    source_refs=[self._ref(cik, ni, y1, n1)],
                    deal_impact="Affects valuation multiple basis and earn-out structuring.",
                    tags=["profitability", "qoe"])
            else:
                self.finding(
                    f"Net margin {margin:.0f}% in FY{y1} (net income {_fmt(n1)})",
                    severity=Severity.INFO, confidence=0.8,
                    detail="Reported profitability; normalize for owner add-backs and "
                           "non-recurring items in the EBITDA bridge.",
                    source_refs=[self._ref(cik, ni, y1, n1)], tags=["profitability", "qoe"])
        # operating-margin compression
        if op.get("by_year", {}).get(y1) is not None and op.get("by_year", {}).get(y0) is not None and v1 and v0:
            m1 = op["by_year"][y1] / v1 * 100
            m0 = op["by_year"][y0] / v0 * 100
            if m1 - m0 <= -3:
                self.finding(
                    f"Operating margin compressed {m0:.0f}%→{m1:.0f}% (FY{y0}→FY{y1})",
                    severity=Severity.MEDIUM, confidence=0.8,
                    detail="Margin erosion; identify cost inflation, mix shift or pricing "
                           "pressure and whether it is structural.",
                    source_refs=[self._ref(cik, op, y1, op["by_year"][y1]),
                                 self._ref(cik, op, y0, op["by_year"][y0])],
                    tags=["margin", "qoe"])

    def _cash_conversion(self, cik, ni, ocf) -> None:
        oy = sorted(ocf.get("by_year", {}))
        ny = sorted(ni.get("by_year", {}))
        if not oy or not ny:
            return
        y = oy[-1]
        if y not in ni.get("by_year", {}):
            return
        o, n = ocf["by_year"][y], ni["by_year"][y]
        if n and n > 0:
            conv = o / n
            if conv < 0.6:
                self.finding(
                    f"Weak cash conversion in FY{y}: operating cash {_fmt(o)} vs net income {_fmt(n)} ({conv:.0%})",
                    severity=Severity.MEDIUM, confidence=0.75,
                    detail="Earnings not converting to cash can signal aggressive revenue "
                           "recognition or working-capital build; key QoE check.",
                    source_refs=[self._ref(cik, ocf, y, o), self._ref(cik, ni, y, n)],
                    deal_impact="Net-working-capital peg and debt-like-items review.",
                    tags=["cash", "qoe", "working-capital"])

    def _leverage(self, cik, assets, liab) -> None:
        ay = sorted(assets.get("by_year", {}))
        if not ay:
            return
        y = ay[-1]
        a = assets["by_year"][y]
        l = liab.get("by_year", {}).get(y)
        if l is not None and a:
            ratio = l / a * 100
            sev = Severity.MEDIUM if ratio >= 70 else Severity.INFO
            self.finding(
                f"Total liabilities are {ratio:.0f}% of assets in FY{y} ({_fmt(l)} / {_fmt(a)})",
                severity=sev, confidence=0.75,
                detail="Balance-sheet gearing indicator; confirm debt-like items, leases "
                       "and off-balance-sheet commitments for the NWC peg.",
                source_refs=[self._ref(cik, liab, y, l), self._ref(cik, assets, y, a)],
                tags=["leverage", "balance-sheet"])

    def _concentration(self) -> None:
        import re
        for d in self.documents("risk_factors") + self.documents("commercial"):
            t = d.get("raw_text", "")
            m = re.search(r"([A-Za-z ,]{0,40}\b(?:customer|customers|client)\b[^.]{0,120}?"
                          r"(\d{1,2})%[^.]{0,80})", t, re.I)
            if m and int(m.group(2)) >= 10:
                self.finding(
                    f"Customer concentration disclosed (~{m.group(2)}% of revenue)",
                    severity=Severity.MEDIUM, confidence=0.65,
                    detail="Revenue concentration raises churn and pricing-power risk; "
                           "reconcile with AGORA's commercial view.",
                    source_refs=[self.doc_ref(d, locator="Risk Factors",
                                              snippet=m.group(1).strip()[:200])],
                    deal_impact="Concentration discount / retention CPs.",
                    tags=["concentration", "qoe", "revenue"])
                break

    def _summary(self, rev, ni) -> str:
        y1, v1, y0, v0 = self._last_two(rev)
        g = (v1 - v0) / abs(v0) * 100 if (y1 and v0) else 0.0
        ny = sorted(ni.get("by_year", {}))
        n = ni["by_year"][ny[-1]] if ny else None
        bits = [f"Latest revenue {_fmt(v1)} ({g:+.0f}% YoY)" if y1 else "revenue n/a"]
        if n is not None:
            bits.append(f"net {'loss' if n < 0 else 'income'} {_fmt(n)}")
        crit = len([f for f in self._findings if f.severity.rank >= 3])
        return f"QoE on reported financials: {', '.join(bits)}. {crit} high-severity QoE flag(s)."

    def _fallback(self, summary: str) -> str:
        lines = [f"## Quality-of-Earnings — {self.ctx.deal.target_name}", "", summary, "",
                 "### Findings"]
        for f in sorted(self._findings, key=lambda x: -x.priority):
            lines.append(f"- [{f.severity.value.upper()}] {f.claim}")
        return "\n".join(lines)
