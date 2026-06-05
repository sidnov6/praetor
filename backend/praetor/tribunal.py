"""TRIBUNAL — the adjudication layer that renders the verdict.

Takes the cross-referenced register and valuation-impact layer and produces an
investment-committee-grade recommendation: GO / NO-GO / CONDITIONAL, with a
ranked rationale, the top deal-breakers, the protections to demand, conditions
precedent and residual open items. The decision rule is deterministic and
explainable; the LLM only writes the surrounding prose (and degrades to a
templated memo offline).

The verdict is a draft. Per the human-in-the-loop design, high-severity findings
force escalation gates and nothing goes final without sign-off.
"""
from __future__ import annotations

from .llm.client import LLMClient
from .models import (
    Deal, Finding, Recommendation, Severity, ValuationImpact, Verdict, Workstream,
)


class Tribunal:
    def __init__(self, deal: Deal, llm: LLMClient):
        self.deal = deal
        self.llm = llm

    # ------------------------------------------------------------------ run
    def render(self, findings: list[Finding],
               impacts: list[ValuationImpact]) -> Verdict:
        ranked = sorted(findings, key=lambda f: -f.priority)
        crit = [f for f in ranked if f.severity == Severity.CRITICAL]
        high = [f for f in ranked if f.severity == Severity.HIGH]
        med = [f for f in ranked if f.severity == Severity.MEDIUM]

        rec, headline, confidence = self._decide(crit, high, med)
        rationale = self._rationale(rec, crit, high, med)
        deal_breakers = [f.claim for f in crit] + [f.claim for f in high[:3]]
        conditions = self._conditions(crit + high + med)
        protections = self._protections(impacts)
        open_items = [f.claim for f in ranked
                      if f.confidence < 0.55 and f.severity.rank >= Severity.MEDIUM.rank][:6]

        verdict = Verdict(
            deal_id=self.deal.id, recommendation=rec, headline=headline,
            confidence=confidence, rationale=rationale, deal_breakers=deal_breakers,
            conditions_precedent=conditions, protections=protections,
            open_items=open_items, valuation_impacts=impacts)

        verdict.headline = self._narrate(verdict, crit, high, med) or headline
        return verdict

    # ------------------------------------------------------------- decision
    def _decide(self, crit, high, med) -> tuple[Recommendation, str, float]:
        if crit:
            return (Recommendation.NO_GO,
                    f"NO-GO (pending mitigation): {len(crit)} critical finding(s) — "
                    "including sanctions/integrity exposure — block the transaction as structured.",
                    0.8)
        if len(high) >= 3:
            return (Recommendation.CONDITIONAL,
                    f"CONDITIONAL: {len(high)} high-severity issues require protections, "
                    "price adjustment and conditions precedent before proceeding.",
                    0.7)
        if high or len(med) >= 3:
            return (Recommendation.CONDITIONAL,
                    f"CONDITIONAL: proceed subject to {len(high)} high and {len(med)} "
                    "medium findings being addressed through SPA protections.",
                    0.68)
        return (Recommendation.GO,
                "GO: no deal-breakers identified in the reviewed public record; "
                "proceed to confirmatory diligence and customary protections.",
                0.6)

    def _rationale(self, rec, crit, high, med) -> list[str]:
        out: list[str] = []
        if crit:
            out.append(f"{len(crit)} critical finding(s) demand resolution before any "
                       "further commitment.")
        if high:
            out.append(f"{len(high)} high-severity finding(s) drive the conditions and "
                       "price-protection package.")
        if med:
            out.append(f"{len(med)} medium finding(s) are manageable via reps, warranties "
                       "and confirmatory work.")
        if not (crit or high or med):
            out.append("The reviewed public filings surfaced no material deal-breakers; "
                       "residual risk is ordinary-course.")
        out.append("Scope note: this assessment covers the issuer's public filings; a full "
                   "engagement would extend to the private data room and management Q&A.")
        return out

    def _conditions(self, findings) -> list[str]:
        seen, out = set(), []
        for f in findings:
            if f.deal_impact and "condition precedent" in f.deal_impact.lower():
                if f.claim not in seen:
                    out.append(f"CP: {f.deal_impact} (re: {f.claim})")
                    seen.add(f.claim)
        return out[:6]

    def _protections(self, impacts: list[ValuationImpact]) -> list[str]:
        seen, out = set(), []
        for i in sorted(impacts, key=lambda x: -x.severity.rank):
            line = f"{i.mechanism}: {i.description}"
            key = i.mechanism
            if key not in seen:
                out.append(line)
                seen.add(key)
        return out[:8]

    # ------------------------------------------------------------- narration
    def _narrate(self, verdict: Verdict, crit, high, med) -> str:
        evidence = [f"TARGET: {self.deal.target_name}",
                    f"RECOMMENDATION: {verdict.recommendation.value}",
                    f"COUNTS: critical={len(crit)} high={len(high)} medium={len(med)}",
                    "TOP FINDINGS [SEV | claim | source]:"]
        for f in (crit + high)[:8]:
            cite = f.source_refs[0].short() if f.source_refs else "uncited"
            evidence.append(f"- [{f.severity.value.upper()}] {f.claim} | {cite}")
        system = (
            "You are TRIBUNAL, the adjudicator on an M&A diligence engagement. Write a "
            "single, sober investment-committee headline (max 60 words) for the verdict. "
            "Each finding line is '[SEVERITY] claim | SOURCE'. Use ONLY this evidence; do "
            "not invent facts. State the recommendation and the single biggest driver.")
        user = "\n".join(evidence)
        text = self.llm.chat(system, user, tier="reasoning", max_tokens=160)
        if text.startswith("[offline synthesis]"):
            return ""  # keep the deterministic headline
        return text.strip()
