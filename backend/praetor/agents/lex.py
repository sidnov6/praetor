"""LEX — Legal & Contracts.

Contract abstraction at scale plus the litigation docket. Reads the issuer's
EX-10 material contracts for change-of-control / assignment / indemnity / cap
clauses, and the 10-K Item 3 (Legal Proceedings) for material litigation. Every
issue cites the document and the verbatim clause text it was found in.

Precision matters here: clause hits are de-duplicated by type across contracts;
change-of-control in equity-award FORMS is treated as a compensation payout (not
a commercial consent trigger); litigation where the issuer is the PLAINTIFF is an
asset, not a liability; and free-form uploaded reports require strong, un-negated
pending-matter language before a litigation flag is raised.
"""
from __future__ import annotations

import re

from ..models import Severity, Workstream, WorkstreamResult
from .base import DiligenceAgent, register
from .scanning import clause_snippet, locate_line

# clause -> (regex, severity, deal_impact, note)
_CLAUSES = {
    "change_of_control": (
        r"change[ ]of[ ]control|change in control",
        Severity.HIGH,
        "Deal may trip consents / acceleration; map to closing conditions.",
        "Change-of-control provision: the transaction may require counterparty consent "
        "or trigger termination/acceleration."),
    "assignment": (
        r"anti-?assignment|may not (?:be )?assign|consent to (?:any )?assignment|"
        r"shall not assign",
        Severity.MEDIUM,
        "Assignment may require third-party consent before closing.",
        "Anti-assignment / consent-to-assign restriction affecting transferability."),
    "termination_convenience": (
        r"terminate[^.]{0,40}for convenience|termination for convenience",
        Severity.MEDIUM,
        "Revenue durability risk; counterparty can exit at will.",
        "Termination-for-convenience right undermines contract durability."),
    "indemnity": (
        r"indemnif|hold harmless",
        Severity.LOW,
        "Confirm indemnity caps, baskets and survival in the SPA.",
        "Indemnification obligation present; size the cap/basket/survival."),
    "liability_cap": (
        r"limitation of liability|aggregate liability shall not exceed|"
        r"liability (?:is )?(?:limited|capped)",
        Severity.LOW,
        "Liability cap may limit recourse; assess adequacy.",
        "Limitation-of-liability clause caps recoverable damages."),
    # commercial exclusivity/MFN only — not 'exclusive discretion/remedy/benefit'
    "exclusivity_mfn": (
        r"exclusiv(?:e|ity)\s+(?:right|licen|suppl|distribut|arrangement|dealing|"
        r"territor|negotiat|provider|vendor|reseller)|"
        r"most[ -]favou?red[ -](?:nation|customer)|\bMFN\b",
        Severity.MEDIUM,
        "Exclusivity / MFN can constrain post-deal commercial freedom.",
        "Exclusivity or most-favoured-customer term constrains pricing/commercial latitude."),
}

# equity-award / compensation form exhibits — CoC here = vesting acceleration
_COMP_FORM = re.compile(
    r"award|rsu|option|incentive|performance|restricted|share award|equity plan|"
    r"\bplan\b|compensation|severance|deferred", re.I)

# Item 3 docket: broad surface scan (kind='litigation')
_LITIGATION_TERMS = (
    r"lawsuit|litigation|class action|complaint|arbitration|investigation|"
    r"subpoena|enforcement|settlement|damages|injunction|alleg")
# uploaded free-form report: require an ACTUAL pending matter, not a keyword
_REPORT_LITIG = (
    r"(?:is|are|was|were|named)\s+(?:a\s+)?(?:defendant|party to)\b|"
    r"pending (?:litigation|lawsuit|legal proceeding|claim|action)|"
    r"filed (?:a|an)\s+(?:lawsuit|complaint|claim|suit)\s+against|"
    r"subject to (?:an?\s+)?(?:investigation|enforcement action|regulatory action)|"
    r"class action (?:lawsuit|complaint|against)|"
    r"settlement of\s+(?:the\s+)?(?:litigation|claim|lawsuit)")
_NEG_GUARD = re.compile(
    r"\bno\b|\bnot\b|\bnever\b|without|free (?:from|of)|no material", re.I)
# issuer is the plaintiff (offensive) — an asset, not a liability
_PLAINTIFF = re.compile(
    r"\balleges?\b|\bwe (?:filed|brought|initiated|seek)\b|seeks?\s+(?:both\s+)?"
    r"(?:monetary\s+)?damages|injunctive relief|infring(?:es|ed|ement) (?:a|the|its|our)|"
    r"filed (?:a |an )?(?:suit|complaint|action) against|"
    r"brought (?:a |an )?(?:suit|action) against", re.I)


@register
class LexAgent(DiligenceAgent):
    workstream = Workstream.LEX
    name = "LEX"
    mandate = ("Legal & contracts: change-of-control, assignment, indemnity, caps, "
               "exclusivity, and the material-litigation docket.")

    def run(self) -> WorkstreamResult:
        self._contracts()
        self._litigation()
        if not self._findings:
            self.finding(
                "No material contract or litigation issues surfaced in the reviewed documents",
                severity=Severity.INFO, confidence=0.5,
                detail="EX-10 exhibits / report and Item 3 Legal Proceedings were scanned; a "
                       "full data-room review would extend to non-filed agreements.",
                tags=["legal", "clean"])
        summary = self._summary()
        narrative = self.narrate(
            role="Write the legal due-diligence summary (contracts + litigation).",
            instruction="Summarise the material contract issues (change-of-control, "
                        "assignment, caps, exclusivity) and litigation exposure, noting "
                        "plaintiff vs defendant posture. 150 words max.",
            evidence=self.evidence_digest(), fallback=self._fallback(summary), max_tokens=550)
        return self.result(summary=summary, narrative=narrative)

    # ---------------------------------------------------------- contracts
    def _is_comp_form(self, doc: dict) -> bool:
        s = (doc.get("title", "") + " " + doc.get("meta", {}).get("filename", ""))
        return bool(_COMP_FORM.search(s))

    def _contracts(self) -> None:
        docs = self.documents("contract") + self.documents("report")
        # de-duplicate by clause type across all contracts → one finding each
        agg: dict[str, dict] = {}
        for d in docs:
            text = d.get("raw_text", "")
            comp = self._is_comp_form(d)
            for key, (pat, sev, impact, note) in _CLAUSES.items():
                snip = clause_snippet(text, pat)
                if not snip:
                    continue
                loc = locate_line(text, pat) or d.get("meta", {}).get("filename", "contract")
                e = agg.setdefault(key, {"spec": (sev, impact, note), "refs": [],
                                         "docs": [], "comp_only": True})
                e["refs"].append(self.doc_ref(d, locator=loc, snippet=snip))
                e["docs"].append(d.get("title", "contract"))
                if not comp:
                    e["comp_only"] = False
        for key, e in agg.items():
            sev, impact, note = e["spec"]
            n = len(e["docs"])
            where = e["docs"][0] + (f" (+{n - 1} more)" if n > 1 else "")
            tags = ["contract", key]
            # CoC across equity-award FORMS = comp acceleration, not a consent trigger
            if key == "change_of_control" and e["comp_only"]:
                sev = Severity.MEDIUM
                note = ("Change-of-control / vesting-acceleration in equity-award forms — a "
                        "compensation payout on the transaction (golden-parachute), not a "
                        "commercial consent trigger. Cross-check with PEOPLE.")
                impact = "Quantify change-of-control equity acceleration; treat as a deal cost."
                tags = ["contract", key, "change-of-control", "comp"]
            self.finding(
                f"{key.replace('_', ' ').title()} clause in {where}",
                severity=sev, confidence=0.7, detail=note,
                source_refs=e["refs"][:4], deal_impact=impact, tags=tags)

    # ---------------------------------------------------------- litigation
    def _litigation(self) -> None:
        for d in self.documents("litigation"):
            self._scan_item3(d)
        for d in self.documents("report"):
            self._scan_report_litigation(d)

    def _scan_item3(self, d: dict) -> None:
        text = d.get("raw_text", "")
        snip = clause_snippet(text, _LITIGATION_TERMS, window=320)
        if not snip:
            return
        low = text.lower()
        benign = any(p in low for p in (
            "no material", "not currently a party", "not party to any material",
            "from time to time", "ordinary course"))
        if benign and len(text) < 1200:
            self.finding(
                "Legal Proceedings disclosed as immaterial / ordinary course",
                severity=Severity.INFO, confidence=0.6,
                detail="Item 3 reports no material pending proceedings beyond the ordinary "
                       "course — a clean (but disclosed-scope-limited) result.",
                source_refs=[self.doc_ref(d, locator="Item 3", snippet=snip)],
                tags=["litigation", "clean"])
            return
        if _PLAINTIFF.search(text):  # issuer is the plaintiff → asset, not liability
            self.finding(
                "Offensive litigation disclosed (issuer as plaintiff) — potential asset, not exposure",
                severity=Severity.LOW, confidence=0.6,
                detail="Item 3 describes the issuer pursuing claims (e.g. IP enforcement). "
                       "This is a potential asset / cost-of-pursuit, not a liability exposure. "
                       "Confirm there are no material counterclaims.",
                source_refs=[self.doc_ref(d, locator="Item 3", snippet=snip)],
                deal_impact="Assess upside / cost of pursuing; check for counterclaims.",
                tags=["litigation", "offensive"])
            return
        self.finding(
            f"Legal proceedings disclosed in {d.get('title', '10-K Item 3')}",
            severity=Severity.MEDIUM if benign else Severity.HIGH, confidence=0.7,
            detail="Item 3 discloses litigation/regulatory matters where the issuer faces "
                   "exposure. Triage materiality; reconcile to FISCUS provisions and seller "
                   "disclosures.",
            source_refs=[self.doc_ref(d, locator="Item 3", snippet=snip)],
            deal_impact="Provision adequacy, R&W and specific indemnity.",
            tags=["litigation", "legal"])

    def _scan_report_litigation(self, d: dict) -> None:
        text = d.get("raw_text", "")
        snip = clause_snippet(text, _REPORT_LITIG, window=300)
        if not snip or _NEG_GUARD.search(snip):   # require a real, un-negated matter
            return
        offensive = bool(_PLAINTIFF.search(snip))
        self.finding(
            "Litigation / legal matter referenced in the provided report",
            severity=Severity.LOW if offensive else Severity.MEDIUM, confidence=0.55,
            detail="The uploaded document references a pending legal matter. Confirm posture "
                   "(plaintiff/defendant), materiality and status against primary sources.",
            source_refs=[self.doc_ref(d, locator="report", snippet=snip)],
            deal_impact="Provision / specific indemnity if material.",
            tags=["litigation", "report"])

    # ---------------------------------------------------------- memo
    def _summary(self) -> str:
        h = len([f for f in self._findings if f.severity.rank >= 3])
        c = len([f for f in self._findings if "contract" in f.tags])
        return (f"Abstracted {c} contract clause issue(s) and reviewed the litigation "
                f"docket: {h} high-severity legal flag(s).")

    def _fallback(self, summary: str) -> str:
        lines = [f"## Legal & Contracts — {self.ctx.deal.target_name}", "", summary,
                 "", "### Material issues"]
        for f in sorted(self._findings, key=lambda x: -x.priority):
            cite = f.source_refs[0].short() if f.source_refs else ""
            lines.append(f"- [{f.severity.value.upper()}] {f.claim} ({cite})")
        return "\n".join(lines)
