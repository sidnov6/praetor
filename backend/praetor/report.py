"""Render the diligence run into a defensible, fully-cited Markdown memo.

The deliverable reads like a real deal memo because it is structured like one:
verdict up top, then the red-flag register ranked by deal impact, the valuation-
impact layer, per-workstream detail, the cross-references that make synthesis
worth something, the human gates, and an audit footer. Every finding line carries
its source citation — the property the whole system is built around.
"""
from __future__ import annotations

from .models import Finding, Recommendation, Severity, Verdict

_SEV_BADGE = {
    Severity.CRITICAL: "🔴 CRITICAL", Severity.HIGH: "🟠 HIGH",
    Severity.MEDIUM: "🟡 MEDIUM", Severity.LOW: "🔵 LOW", Severity.INFO: "⚪ INFO",
}
_REC_BADGE = {
    Recommendation.GO: "✅ GO", Recommendation.NO_GO: "⛔ NO-GO",
    Recommendation.CONDITIONAL: "⚠️ CONDITIONAL",
}


def _cite(f: Finding) -> str:
    if not f.source_refs:
        return "_(uncited)_"
    bits = []
    for r in f.source_refs[:2]:
        label = r.short()
        bits.append(f"[{label}]({r.url})" if r.url else label)
    extra = f" +{len(f.source_refs) - 2}" if len(f.source_refs) > 2 else ""
    return "; ".join(bits) + extra


def render_memo(result: dict) -> str:
    deal = result["deal"]
    verdict: Verdict = result["verdict"]
    findings: list[Finding] = result["findings"]
    out: list[str] = []

    # ---- header / verdict ------------------------------------------------
    out.append(f"# Due-Diligence Memorandum — {deal.code_name}")
    out.append(f"### Target: **{deal.target_name}**  ·  {deal.sector}  ·  {deal.jurisdiction}")
    out.append("")
    out.append(f"> {deal.description}")
    out.append("")
    out.append(f"## Verdict: {_REC_BADGE.get(verdict.recommendation, verdict.recommendation.value)}")
    out.append(f"**{verdict.headline}**")
    out.append("")
    out.append(f"_Confidence: {verdict.confidence:.0%}_")
    out.append("")
    if verdict.rationale:
        out.append("**Rationale**")
        for r in verdict.rationale:
            out.append(f"- {r}")
        out.append("")
    if verdict.deal_breakers:
        out.append("**Top deal-breakers / drivers**")
        for d in verdict.deal_breakers:
            out.append(f"- {d}")
        out.append("")
    if verdict.conditions_precedent:
        out.append("**Conditions precedent**")
        for c in verdict.conditions_precedent:
            out.append(f"- {c}")
        out.append("")
    if verdict.protections:
        out.append("**Protections to demand**")
        for p in verdict.protections:
            out.append(f"- {p}")
        out.append("")
    if verdict.open_items:
        out.append("**Residual open items (low-confidence / to confirm)**")
        for o in verdict.open_items:
            out.append(f"- {o}")
        out.append("")

    # ---- severity dashboard ---------------------------------------------
    counts = {s: len([f for f in findings if f.severity == s]) for s in Severity}
    out.append("## Red-flag register")
    out.append("")
    out.append(f"`{counts[Severity.CRITICAL]} critical · {counts[Severity.HIGH]} high · "
               f"{counts[Severity.MEDIUM]} medium · {counts[Severity.LOW]} low · "
               f"{counts[Severity.INFO]} info`  —  **{len(findings)} findings total**")
    out.append("")
    out.append("| Severity | Workstream | Finding | Deal impact | Source |")
    out.append("|---|---|---|---|---|")
    for f in findings:
        if f.severity == Severity.INFO and f.workstream.value != "SYNTHESIS":
            continue
        claim = f.claim.replace("|", "\\|")
        impact = (f.deal_impact or "—").replace("|", "\\|")
        cite = _cite(f).replace("|", "\\|")
        out.append(f"| {_SEV_BADGE[f.severity]} | {f.workstream.value} | {claim} | "
                   f"{impact} | {cite} |")
    out.append("")

    # ---- valuation impact ------------------------------------------------
    if result.get("valuation_impacts"):
        out.append("## Valuation-impact layer")
        out.append("")
        out.append("| Mechanism | Severity | Description | Quantum |")
        out.append("|---|---|---|---|")
        for i in result["valuation_impacts"]:
            desc = i.description.replace("|", "\\|")
            out.append(f"| {i.mechanism} | {_SEV_BADGE[i.severity]} | "
                       f"{desc} | {i.quantum} |")
        out.append("")

    # ---- cross-references ------------------------------------------------
    if result.get("cross_refs"):
        out.append("## Cross-workstream links")
        out.append("")
        for x in result["cross_refs"]:
            out.append(f"- **{x['reason']}** — links {', '.join(x['workstreams'])} "
                       f"({len(x['findings'])} findings)")
        out.append("")

    # ---- per-workstream detail ------------------------------------------
    out.append("## Workstream detail")
    out.append("")
    for r in result["results"]:
        out.append(f"### {r.workstream.value} — {r.workstream.title}")
        out.append(f"_{r.status.upper()} · {len(r.findings)} finding(s) · "
                   f"max severity {r.max_severity.value}_")
        out.append("")
        if r.summary:
            out.append(f"**{r.summary}**")
            out.append("")
        if r.narrative:
            out.append(r.narrative)
            out.append("")

    # ---- human gates -----------------------------------------------------
    if result.get("gates"):
        out.append("## Human-in-the-loop gates")
        out.append("")
        for g in result["gates"]:
            out.append(f"- **[{g.severity.value.upper()}] {g.status.upper()}** — {g.reason} "
                       f"({len(g.finding_ids)} finding(s), gate `{g.id}`)")
        out.append("")

    # ---- footer ----------------------------------------------------------
    out.append("---")
    out.append(f"_Audit trail: {len(result.get('audit', []))} events recorded. "
               "Generated by PRAETOR. This is a capability demonstration over public SEC "
               "filings, not investment advice. PRAETOR drafts; humans decide._")
    return "\n".join(out)
