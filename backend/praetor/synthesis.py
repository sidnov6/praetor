"""Synthesis & adjudication (Layer 3).

The value of diligence is in the connections, not any single workstream. This
module takes the findings every agent wrote into the shared register and:

  1. cross-references them — links findings that share an entity or a theme, so a
     litigation matter (LEX) ties to the provision FISCUS should reflect and the
     disclosure the seller must make;
  2. derives the valuation-impact layer — the "so what": purchase-price
     adjustments, escrow/holdback, indemnities and conditions precedent;
  3. emits a small number of SYNTHESIS findings for genuinely cross-cutting risks.

It changes no facts — it only relates and ranks what extraction already cited.
"""
from __future__ import annotations

from collections import defaultdict

from .models import (
    Finding, Severity, SourceRef, SourceType, ValuationImpact, Workstream, new_id,
)

# themes that, when they co-occur across workstreams, are worth surfacing as a
# single cross-cutting risk
_THEME_TAGS = {
    "concentration": "Customer / revenue concentration",
    "litigation": "Litigation & legal exposure",
    "change-of-control": "Change-of-control triggers",
    "privacy": "Data-protection / privacy exposure",
    "tax": "Tax exposure",
    "environmental": "Environmental liability",
}

# map a finding's primary theme/tag to a deal mechanism for the valuation layer
_MECHANISM = [
    (("sanction",), "deal-breaker / regulatory licence", "Blocks closing absent OFAC/EU authorisation"),
    (("litigation", "audit", "incident"), "specific indemnity + escrow", "Holdback against quantified contingent liability"),
    (("change-of-control",), "condition precedent", "Obtain counterparty consents / quantify payouts pre-closing"),
    (("ubo", "aml", "transparency"), "condition precedent", "Full beneficial-ownership disclosure before signing"),
    (("tax", "etr", "nol", "transfer-pricing"), "tax indemnity / reps", "Specific tax indemnity + reps; quantify reserve and any §382 NOL limitation"),
    (("concentration",), "purchase-price adjustment", "Concentration discount to the multiple"),
    (("margin", "revenue", "cash", "qoe", "going-concern", "covenant", "liquidity", "restatement", "impairment"), "purchase-price adjustment", "Normalize earnings / adjust the basis"),
    (("pension", "leverage", "working-capital"), "debt-like item", "Treat as debt in the equity bridge"),
    (("privacy", "gdpr", "abac", "environmental", "supply-chain"), "reps & warranties", "Compliance reps + specific indemnity"),
    (("pulse", "rating:distressed", "rating:watch", "web"), "confirmatory diligence / MAC", "Confirm live-web current-standing concerns before reliance; consider a MAC condition"),
]


class SynthesisEngine:
    def __init__(self, deal_id: str):
        self.deal_id = deal_id

    # ------------------------------------------------------------------ run
    def run(self, findings: list[Finding]) -> dict:
        """Returns {findings (mutated with links), synthesis_findings,
        valuation_impacts, cross_refs}."""
        cross = self._cross_reference(findings)
        synth = self._synthesis_findings(findings)
        impacts = self._valuation_impacts(findings + synth)
        return {
            "findings": findings,
            "synthesis_findings": synth,
            "valuation_impacts": impacts,
            "cross_refs": cross,
        }

    # ----------------------------------------------------- cross-referencing
    def _cross_reference(self, findings: list[Finding]) -> list[dict]:
        """Link findings that share an entity or a theme tag. Mutates each
        Finding.links in place; returns a list of the links made (for audit)."""
        links: list[dict] = []
        by_entity: dict[str, list[Finding]] = defaultdict(list)
        by_theme: dict[str, list[Finding]] = defaultdict(list)
        for f in findings:
            for e in f.entities:
                by_entity[e].append(f)
            for t in f.tags:
                if t in _THEME_TAGS:
                    by_theme[t].append(f)

        def connect(group: list[Finding], reason: str) -> None:
            ids = [g.id for g in group]
            for f in group:
                others = [i for i in ids if i != f.id]
                for o in others:
                    if o not in f.links:
                        f.links.append(o)
            if len(group) >= 2:
                links.append({"reason": reason,
                              "findings": ids,
                              "workstreams": sorted({g.workstream.value for g in group})})

        for ent, group in by_entity.items():
            if len({g.workstream for g in group}) >= 2:
                connect(group, f"shared entity {ent}")
        for theme, group in by_theme.items():
            if len({g.workstream for g in group}) >= 2:
                connect(group, f"shared theme: {_THEME_TAGS[theme]}")
        return links

    # ------------------------------------------------------ synthesis findings
    def _synthesis_findings(self, findings: list[Finding]) -> list[Finding]:
        out: list[Finding] = []
        by_theme: dict[str, list[Finding]] = defaultdict(list)
        for f in findings:
            for t in f.tags:
                if t in _THEME_TAGS:
                    by_theme[t].append(f)
        for theme, group in by_theme.items():
            wss = sorted({g.workstream.value for g in group})
            if len(wss) < 2:
                continue
            max_sev = max((g.severity for g in group), key=lambda s: s.rank)
            refs = [r for g in group for r in g.source_refs[:1]][:4]
            refs.append(SourceRef(source_type=SourceType.DERIVED,
                                  title="Cross-workstream synthesis",
                                  locator=", ".join(wss),
                                  snippet=f"{len(group)} corroborating findings across {len(wss)} workstreams"))
            f = Finding(
                deal_id=self.deal_id, workstream=Workstream.SYNTHESIS,
                claim=f"Cross-cutting risk — {_THEME_TAGS[theme]} (corroborated across {', '.join(wss)})",
                severity=max_sev,  # report at observed max; ranking handled in tribunal
                confidence=min(0.9, 0.6 + 0.1 * len(group)),
                detail=f"{len(group)} findings across {len(wss)} workstreams point to the "
                       f"same theme ({_THEME_TAGS[theme]}). Corroboration raises confidence "
                       "and warrants a single, coordinated mitigation.",
                source_refs=refs, links=[g.id for g in group],
                tags=["synthesis", theme], created_by="SYNTHESIS",
                deal_impact="Coordinate one mitigation across the linked workstreams.")
            out.append(f)
        return out

    # ------------------------------------------------------ valuation impacts
    def _valuation_impacts(self, findings: list[Finding]) -> list[ValuationImpact]:
        impacts: list[ValuationImpact] = []
        seen: set[str] = set()
        for f in sorted(findings, key=lambda x: -x.priority):
            if f.severity.rank < Severity.MEDIUM.rank:
                continue
            mech, desc = self._mechanism_for(f)
            if not mech:
                continue
            if f.id in seen:           # one valuation impact per distinct finding
                continue
            seen.add(f.id)
            impacts.append(ValuationImpact(
                finding_id=f.id, mechanism=mech,
                description=f"{desc} — {f.deal_impact or f.claim}",
                severity=f.severity,
                quantum=self._quantum(f)))
        return impacts

    def _mechanism_for(self, f: Finding) -> tuple[str, str]:
        tagset = set(f.tags)
        for keys, mech, desc in _MECHANISM:
            if tagset & set(keys):
                return mech, desc
        if f.deal_impact:
            return "negotiated protection", "Address via SPA protections"
        return "", ""

    def _quantum(self, f: Finding) -> str:
        return {Severity.CRITICAL: "deal-breaker", Severity.HIGH: "material",
                Severity.MEDIUM: "moderate"}.get(f.severity, "n/a")
