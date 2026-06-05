"""INTEGRITAS — Integrity & Background workstream.

Screens the target, its subsidiaries, directors, ultimate beneficial owners
(UBOs) and key counterparties across:
  - sanctions (OFAC / EU consolidated / UN / UK HMT via OpenSanctions)
  - PEP screening
  - adverse media (GDELT)
  - UBO & ownership unwind (deal knowledge graph)
  - ABAC / anti-corruption exposure (high-risk jurisdictions)
  - legal-entity identity (GLEIF)

Output: an Integrity Due Diligence Memo with a per-entity risk rating and a hit
register — every hit cited back to its source record.
"""
from __future__ import annotations

from collections import defaultdict

from ..models import (
    Entity, EntityType, Severity, SourceRef, SourceType, Workstream, WorkstreamResult,
)
from ..sources import (
    CompaniesHouseSource, GdeltSource, GleifSource, OpenCorporatesSource,
    OpenSanctionsSource,
)
from .base import DiligenceAgent, register

# Transparency-International / FATF-informed illustrative high-risk set.
HIGH_RISK_JURISDICTIONS = {
    "RU": "Russia", "IR": "Iran", "KP": "North Korea", "SY": "Syria",
    "MM": "Myanmar", "AF": "Afghanistan", "BY": "Belarus", "VE": "Venezuela",
    "PA": "Panama (secrecy)", "KY": "Cayman Islands (secrecy)",
    "VG": "British Virgin Islands (secrecy)", "CY": "Cyprus (elevated)",
    "AE": "UAE (elevated)", "NG": "Nigeria", "LB": "Lebanon",
}


@register
class IntegritasAgent(DiligenceAgent):
    workstream = Workstream.INTEGRITAS
    name = "INTEGRITAS"
    mandate = ("Integrity & background: sanctions, PEP, adverse media, UBO unwind, "
               "ABAC exposure and enforcement history on the target and its principals.")

    def __init__(self, ctx):
        super().__init__(ctx)
        self.sanctions = OpenSanctionsSource(lake=self.ctx.lake)
        self.gleif = GleifSource(lake=self.ctx.lake)
        self.gdelt = GdeltSource(lake=self.ctx.lake)
        self.ch = CompaniesHouseSource(lake=self.ctx.lake)
        self.oc = OpenCorporatesSource(lake=self.ctx.lake)
        self._entity_risk: dict[str, list] = defaultdict(list)

    # ------------------------------------------------------------------ run
    def run(self) -> WorkstreamResult:
        deal = self.ctx.deal
        g = self.ctx.graph

        target_id = g.find_by_name(deal.target_name)
        if target_id is None:
            tgt = Entity(type=EntityType.LEGAL_ENTITY, name=deal.target_name,
                         jurisdiction=deal.jurisdiction or None, attributes={"role": "target"})
            self.ctx.lake.save_entity(deal.id, tgt)
            g.add_entity(tgt)
            target_id = tgt.id

        self._identity_resolution(target_id)
        self._ubo_unwind(target_id)
        self._screen_all()
        self._adverse_media()
        self._abac_exposure()
        self._related_party_conflicts(target_id)

        ratings = self._rate_entities()
        summary, narrative = self._memo(ratings)
        return self.result(summary=summary, narrative=narrative)

    # ------------------------------------------------------- identity (GLEIF)
    def _identity_resolution(self, target_id: str) -> None:
        g = self.ctx.graph
        for nid, data in list(g.g.nodes(data=True)):
            if data.get("etype") not in (EntityType.LEGAL_ENTITY.value,
                                          EntityType.COUNTERPARTY.value):
                continue
            name = data.get("label", "")
            recs = self.gleif.lookup(name, deal_id=self.ctx.deal.id)
            if not recs:
                continue
            rec = recs[0]
            data.setdefault("identifiers", {})["lei"] = rec["lei"]
            ref = SourceRef(source_type=SourceType.REGISTRY, source_id=rec["lei"],
                            title=f"GLEIF LEI · {rec['legal_name']}",
                            locator=rec["lei"], url=rec["url"],
                            snippet=f"Status {rec.get('registration_status','?')}, "
                                    f"jurisdiction {rec.get('jurisdiction','?')}")
            if (rec.get("registration_status") or "").upper() in ("LAPSED", "RETIRED", "ANNULLED"):
                f = self.finding(
                    f"LEI registration for {name} is {rec['registration_status']}",
                    severity=Severity.LOW, confidence=0.8,
                    detail="A lapsed LEI can indicate weak corporate housekeeping; confirm "
                           "the entity remains in good standing.",
                    source_refs=[ref], tags=["identity", "housekeeping"], entities=[nid])
                self._entity_risk[nid].append(f)

    # ----------------------------------------------------------- UBO unwind
    def _ubo_unwind(self, target_id: str) -> None:
        # enrich with German Transparenzregister-style UBO fixture if present
        for bo in self.oc.german_ubo(self.ctx.deal.target_name, deal_id=self.ctx.deal.id):
            pid = self.ctx.graph.find_by_name(bo["name"])
            if pid is None:
                ent = Entity(type=EntityType.PERSON, name=bo["name"],
                             attributes={"source": "transparenzregister"})
                self.ctx.lake.save_entity(self.ctx.deal.id, ent)
                self.ctx.graph.add_entity(ent)

        # any upward (owner -> target) ownership edges? A widely-held public
        # issuer has none — in that case UBO unwind is N/A, not a red flag.
        has_owners = any(k == "OWNS"
                         for *_e, k in self.ctx.graph.g.in_edges(target_id, keys=True))
        if not has_owners:
            if self.ctx.deal.source_kind == "edgar":
                claim = (f"{self.ctx.deal.target_name} is a widely-held public issuer; no "
                         "concentrated beneficial owner from the corporate structure")
                detail = ("No upward ownership edges were seeded (public float). UBO "
                          "unwind is not applicable; ownership transparency rests on SEC "
                          "beneficial-ownership filings (SC 13D/G, Forms 3/4).")
                tags = ["ubo", "public-issuer"]
                sev = Severity.INFO
            else:
                claim = (f"Ownership structure for {self.ctx.deal.target_name} not provided; "
                         "UBO unwind could not be performed")
                detail = ("No cap table / ownership data was available from the report or "
                          "registries. Full beneficial-ownership disclosure is a standard "
                          "pre-signing requirement.")
                tags = ["ubo", "transparency", "incomplete"]
                sev = Severity.LOW
            self.finding(
                claim, severity=sev, confidence=0.6, detail=detail,
                source_refs=[SourceRef(source_type=SourceType.DERIVED,
                                       title="Ownership-structure screen (deal graph)",
                                       locator=f"root={self.ctx.deal.target_name}")],
                deal_impact=("Condition precedent: full UBO disclosure pre-signing."
                             if sev.rank >= 1 else ""),
                tags=tags, entities=[target_id])
            return

        ubos = self.ctx.graph.ubo_unwind(target_id, min_pct=25.0)
        owners_pct = sum(u["effective_pct"] for u in ubos if u["is_person"])
        ref = SourceRef(source_type=SourceType.REGISTRY, title="UBO unwind (deal graph)",
                        locator=f"root={self.ctx.deal.target_name}",
                        snippet=f"{len(ubos)} owners traced; {round(owners_pct,1)}% to natural persons")

        identified = [u for u in ubos if u["is_person"]]
        if owners_pct < 75.0:
            self.finding(
                f"Ownership only {round(owners_pct,1)}% traceable to natural persons",
                severity=Severity.HIGH, confidence=0.7,
                detail="A material share of the cap table does not resolve to identified "
                       "beneficial owners. Opaque ownership is an AML/ABAC red flag and a "
                       "diligence blocker until pierced.",
                source_refs=[ref], deal_impact="Condition precedent: full UBO disclosure pre-signing.",
                tags=["ubo", "aml", "transparency"], entities=[target_id])
        for u in ubos:
            if u.get("circular"):
                self.finding(
                    f"Circular ownership detected involving {u['name']}",
                    severity=Severity.HIGH, confidence=0.75,
                    detail="Circular shareholdings obscure true control and can mask a "
                           "concealed beneficial owner.",
                    source_refs=[ref], tags=["ubo", "circular"], entities=[u["entity_id"]])
            if u["is_person"] and u["above_threshold"]:
                nid = u["entity_id"]
                f = self.finding(
                    f"Beneficial owner {u['name']} holds ~{u['effective_pct']}% (effective)",
                    severity=Severity.INFO, confidence=0.8,
                    detail=f"Ownership path: {' → '.join(self._path_names(u['path']))}.",
                    source_refs=[ref], tags=["ubo"], entities=[nid])
                self._entity_risk[nid].append(f)

    def _path_names(self, path: list[str]) -> list[str]:
        return [self.ctx.graph.node(p).get("label", p) for p in path]

    # ------------------------------------------------- sanctions + PEP screen
    def _screen_all(self) -> None:
        g = self.ctx.graph
        for nid, data in list(g.g.nodes(data=True)):
            etype = data.get("etype")
            name = data.get("label", "")
            if not name:
                continue
            schema = "Person" if etype == EntityType.PERSON.value else "Company"
            country = ""
            for code, _ in HIGH_RISK_JURISDICTIONS.items():
                if data.get("jurisdiction", "").upper() == code:
                    country = code
            hits = self.sanctions.screen(name, schema=schema,
                                         country=data.get("jurisdiction", ""),
                                         deal_id=self.ctx.deal.id)
            for h in hits:
                self._emit_screen_hit(nid, name, h)

    def _emit_screen_hit(self, nid: str, name: str, hit: dict) -> None:
        topics = set(hit.get("topics", []))
        labels = ", ".join(hit.get("topic_labels", [])) or "listed"
        datasets = ", ".join(hit.get("datasets", [])[:4])
        ref = SourceRef(
            source_type=SourceType.SANCTIONS_LIST, source_id=hit.get("id", ""),
            title=f"OpenSanctions · {hit.get('caption', name)}",
            locator=f"score {hit.get('score')}", url=hit.get("url"),
            snippet=f"{labels} — datasets: {datasets}")

        if any(t.startswith("sanction") for t in topics):
            sev, conf = Severity.CRITICAL, max(0.7, hit.get("score", 0.7))
            impact = "Deal-breaker absent OFAC/EU licence; triggers immediate escalation."
            claim = f"SANCTIONS MATCH: {name} matches a sanctions designation ({hit.get('caption')})"
        elif "crime" in topics or any(t.startswith("crime") for t in topics):
            sev, conf = Severity.HIGH, max(0.6, hit.get("score", 0.6))
            impact = "Enhanced due diligence; potential rep & warranty and indemnity asks."
            claim = f"ENFORCEMENT/CRIME MATCH: {name} appears in criminal/enforcement data"
        elif "role.pep" in topics or "role.rca" in topics:
            sev, conf = Severity.MEDIUM, max(0.55, hit.get("score", 0.55))
            impact = "EDD on source of wealth/funds; document the PEP relationship."
            claim = f"PEP MATCH: {name} is a politically exposed person (or close associate)"
        else:
            sev, conf = Severity.LOW, 0.5
            impact = "Confirm whether this is a true match or a name collision."
            claim = f"WATCHLIST MATCH: {name} appears on a screening list ({labels})"

        f = self.finding(claim, severity=sev, confidence=conf,
                         detail=f"OpenSanctions match score {hit.get('score')}. "
                                f"Topics: {labels}. Confirm identity to rule out a false positive.",
                         source_refs=[ref], deal_impact=impact,
                         tags=["screening"] + sorted(topics), entities=[nid])
        self._entity_risk[nid].append(f)

    # ----------------------------------------------------------- adverse media
    def _adverse_media(self) -> None:
        g = self.ctx.graph
        targets = [(nid, d.get("label", "")) for nid, d in g.g.nodes(data=True)
                   if d.get("attributes", {}).get("role") == "target"
                   or d.get("etype") == EntityType.PERSON.value]
        seen = set()
        for nid, name in targets:
            if not name or name in seen:
                continue
            seen.add(name)
            articles = self.gdelt.adverse_media(name, deal_id=self.ctx.deal.id)
            adverse = [a for a in articles if a.get("adverse")]
            if not adverse:
                continue
            top = adverse[:5]
            terms = sorted({t for a in top for t in a["adverse_terms"]})
            refs = [SourceRef(source_type=SourceType.NEWS, source_id=a.get("domain", ""),
                              title=a.get("title", "")[:160], url=a.get("url"),
                              locator=a.get("seendate", ""),
                              snippet=", ".join(a["adverse_terms"])) for a in top]
            sev = Severity.HIGH if len(adverse) >= 4 else Severity.MEDIUM if len(adverse) >= 2 else Severity.LOW
            f = self.finding(
                f"Adverse media on {name}: {len(adverse)} item(s) ({', '.join(terms[:5])})",
                severity=sev, confidence=0.55,
                detail="Negative coverage identified via GDELT. Triage for substance vs. "
                       "noise; corroborate material allegations against primary sources.",
                source_refs=refs, deal_impact="Reputational and potential disclosure exposure.",
                tags=["adverse-media"] + terms[:5], entities=[nid])
            self._entity_risk[nid].append(f)

    # ----------------------------------------------------------- ABAC exposure
    def _abac_exposure(self) -> None:
        g = self.ctx.graph
        for nid, data in g.g.nodes(data=True):
            juris = (data.get("jurisdiction") or "").upper()
            if juris in HIGH_RISK_JURISDICTIONS:
                name = data.get("label", "")
                ref = SourceRef(source_type=SourceType.DERIVED,
                                title="High-risk jurisdiction screen",
                                locator=juris,
                                snippet=f"{HIGH_RISK_JURISDICTIONS[juris]} — elevated "
                                        "corruption/secrecy risk")
                f = self.finding(
                    f"{name} is connected to a high-risk jurisdiction ({HIGH_RISK_JURISDICTIONS[juris]})",
                    severity=Severity.MEDIUM, confidence=0.7,
                    detail="FCPA / UK Bribery Act exposure. Assess local agents, facilitation "
                           "payments and the strength of the ABAC compliance programme.",
                    source_refs=[ref], deal_impact="ABAC reps & warranties; compliance-programme CP.",
                    tags=["abac", "jurisdiction"], entities=[nid])
                self._entity_risk[nid].append(f)

    # ------------------------------------------------- related-party conflicts
    def _related_party_conflicts(self, target_id: str) -> None:
        for c in self.ctx.graph.related_parties(target_id):
            ref = SourceRef(source_type=SourceType.DERIVED,
                            title="Related-party / conflict screen (deal graph)",
                            snippet=f"Shared individuals: {', '.join(c['shared_individuals'])}")
            self.finding(
                f"Related-party link: {c['name']} shares principals with the target "
                f"({', '.join(c['shared_individuals'])})",
                severity=Severity.MEDIUM, confidence=0.65,
                detail="Shared directors/owners between the target and a counterparty indicate "
                       "potential related-party transactions and conflicts of interest.",
                source_refs=[ref], deal_impact="Scrutinise related-party contracts for arm's-length terms.",
                tags=["conflict", "related-party"], entities=[c["entity_id"], target_id])

    # ----------------------------------------------------------- risk rating
    def _rate_entities(self) -> list[dict]:
        ratings = []
        for nid, data in self.ctx.graph.g.nodes(data=True):
            findings = self._entity_risk.get(nid, [])
            if not findings and data.get("attributes", {}).get("role") != "target":
                continue
            max_sev = max((f.severity for f in findings), key=lambda s: s.rank,
                          default=Severity.INFO)
            rating = {
                Severity.CRITICAL: "PROHIBITED", Severity.HIGH: "HIGH",
                Severity.MEDIUM: "ELEVATED", Severity.LOW: "LOW", Severity.INFO: "CLEARED",
            }[max_sev]
            ratings.append({
                "entity_id": nid, "name": data.get("label", nid),
                "type": data.get("etype", ""), "rating": rating,
                "hits": len(findings),
                "max_severity": max_sev.value,
            })
        order = {"PROHIBITED": 0, "HIGH": 1, "ELEVATED": 2, "LOW": 3, "CLEARED": 4}
        ratings.sort(key=lambda r: order.get(r["rating"], 9))
        return ratings

    # ----------------------------------------------------------- memo
    def _memo(self, ratings: list[dict]) -> tuple[str, str]:
        crit = [f for f in self._findings if f.severity == Severity.CRITICAL]
        high = [f for f in self._findings if f.severity == Severity.HIGH]
        prohibited = [r for r in ratings if r["rating"] == "PROHIBITED"]
        summary = (
            f"Screened {len(ratings)} entities/individuals: "
            f"{len(prohibited)} PROHIBITED, "
            f"{len([r for r in ratings if r['rating']=='HIGH'])} HIGH, "
            f"{len([r for r in ratings if r['rating']=='ELEVATED'])} ELEVATED. "
            f"{len(crit)} critical and {len(high)} high-severity integrity findings."
        )
        live = "live data" if not self.ctx.lake.cfg.offline else "cached/fixture data"
        ratings_line = "ENTITY RATINGS: " + "; ".join(
            f"{r['name']}={r['rating']}" for r in ratings[:12])
        evidence = self.evidence_digest(header=[ratings_line], limit=15)
        fallback = (
            f"## Integrity Due Diligence Memo — {self.ctx.deal.target_name}\n\n"
            f"{summary}\n\n"
            + ("**Sanctions exposure identified — immediate escalation required.**\n\n" if crit else "")
            + "### Per-entity risk ratings\n"
            + "\n".join(f"- **{r['name']}** ({r['type']}): {r['rating']} ({r['hits']} hit(s))"
                        for r in ratings)
            + "\n\n### Material integrity findings\n"
            + "\n".join(f"- [{f.severity.value.upper()}] {f.claim}" for f in (crit + high)[:12])
        )
        narrative = self.narrate(
            role="Write the executive summary of an Integrity Due Diligence Memo for the "
                 "investment committee.",
            instruction=f"Summarise integrity risk on {self.ctx.deal.target_name} based on "
                        f"{live}. Lead with any sanctions/PEP exposure, then UBO transparency, "
                        "adverse media and ABAC. Be decisive about escalation. 180 words max.",
            evidence=evidence, fallback=fallback, max_tokens=600)
        return summary, narrative
