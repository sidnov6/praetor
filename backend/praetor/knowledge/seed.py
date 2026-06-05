"""Seed the deal knowledge graph from a deal's pre-known structure.

In a real engagement this structure comes from the cap table, the corporate
register and the data room. Here it is declared on the Deal and enriched by the
INTEGRITAS registry pulls. Entity resolution is name-based and case-insensitive
(one canonical 'Acme GmbH' across sources)."""
from __future__ import annotations

from typing import Optional

from ..models import Deal, Entity, EntityType, Relationship, SourceRef, SourceType


def _etype(raw: str) -> EntityType:
    raw = (raw or "").lower()
    mapping = {
        "person": EntityType.PERSON, "individual": EntityType.PERSON,
        "company": EntityType.LEGAL_ENTITY, "legalentity": EntityType.LEGAL_ENTITY,
        "entity": EntityType.LEGAL_ENTITY, "counterparty": EntityType.COUNTERPARTY,
        "contract": EntityType.CONTRACT, "litigation": EntityType.LITIGATION,
    }
    return mapping.get(raw, EntityType.LEGAL_ENTITY)


def seed_deal_graph(lake, deal: Deal) -> dict[str, str]:
    """Materialise declared entities/edges into silver tables. Returns a
    name->entity_id map for downstream resolution."""
    ks = deal.known_structure or {}
    ref = SourceRef(source_type=SourceType.REGISTRY, source_id="deal_setup",
                    title="Deal structure (cap table / register)", locator="setup")
    by_name: dict[str, str] = {}

    def ensure(name: str, etype: EntityType, jurisdiction: str = "",
               attributes: Optional[dict] = None) -> str:
        keyn = name.strip().lower()
        if keyn in by_name:
            return by_name[keyn]
        ent = Entity(type=etype, name=name.strip(), jurisdiction=jurisdiction or None,
                     attributes=attributes or {}, source_refs=[ref])
        lake.save_entity(deal.id, ent)
        by_name[keyn] = ent.id
        return ent.id

    # target first
    ensure(deal.target_name, EntityType.LEGAL_ENTITY, deal.jurisdiction,
           {"role": "target"})

    for e in ks.get("entities", []):
        ensure(e["name"], _etype(e.get("type", "")), e.get("jurisdiction", ""),
               e.get("attributes", {}))
    for cp in ks.get("counterparties", []):
        ensure(cp["name"], EntityType.COUNTERPARTY, cp.get("jurisdiction", ""),
               {"relationship": cp.get("relationship", "")})

    # ownership edges (owner OWNS owned, pct)
    for o in ks.get("ownership", []):
        src = ensure(o["owner"], _etype(o.get("owner_type", "")))
        dst = ensure(o["owned"], _etype(o.get("owned_type", "")))
        lake.save_relationship(deal.id, Relationship(
            src=src, dst=dst, type="OWNS",
            attributes={"pct": o.get("pct")}, source_refs=[ref]))

    # directorships (person DIRECTOR_OF company)
    for d in ks.get("directorships", []):
        p = ensure(d["person"], EntityType.PERSON)
        c = ensure(d["company"], EntityType.LEGAL_ENTITY)
        lake.save_relationship(deal.id, Relationship(
            src=p, dst=c, type="DIRECTOR_OF", source_refs=[ref]))

    return by_name
