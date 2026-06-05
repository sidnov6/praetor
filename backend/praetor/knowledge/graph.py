"""The deal knowledge graph.

A graph of LegalEntity / Person / Contract / Counterparty / Litigation nodes
with OWNS% / DIRECTOR_OF / PARTY_TO / SUBJECT_OF edges. This is what makes UBO
unwind, conflict detection, and "this counterparty is also a sanctioned
director's other company" reasoning possible — relational questions a vector
store alone cannot answer.

Backed by networkx in-process (production swap: Neo4j / Cosmos Gremlin).
"""
from __future__ import annotations

from typing import Optional

import networkx as nx

from ..models import Entity, EntityType, Relationship


class DealGraph:
    def __init__(self):
        self.g = nx.MultiDiGraph()

    # ---------------------------------------------------------------- build
    def add_entity(self, e: Entity) -> None:
        self.g.add_node(
            e.id, label=e.name, etype=e.type.value, canonical=e.canonical_name,
            jurisdiction=e.jurisdiction or "", identifiers=e.identifiers,
            attributes=e.attributes,
        )

    def add_relationship(self, r: Relationship) -> None:
        if r.src not in self.g or r.dst not in self.g:
            return
        self.g.add_edge(r.src, r.dst, key=r.type, rtype=r.type, **r.attributes)

    @classmethod
    def load(cls, lakehouse, deal_id: str) -> "DealGraph":
        dg = cls()
        for e in lakehouse.list_entities(deal_id):
            dg.add_entity(e)
        for r in lakehouse.list_relationships(deal_id):
            dg.add_relationship(r)
        return dg

    # ---------------------------------------------------------------- queries
    def node(self, nid: str) -> dict:
        return dict(self.g.nodes.get(nid, {}))

    def find_by_name(self, name: str) -> Optional[str]:
        name_l = name.lower()
        for nid, data in self.g.nodes(data=True):
            if data.get("label", "").lower() == name_l or data.get("canonical", "").lower() == name_l:
                return nid
        return None

    def ubo_unwind(self, root_id: str, min_pct: float = 25.0) -> list[dict]:
        """Pierce the ownership structure to ultimate beneficial owners.

        Walks OWNS in-edges (owner -> owned) upward from `root_id`, multiplying
        percentages along each path. Returns ultimate owners (people, or entities
        with no further owner), flagging circular and opaque ownership.
        """
        results: dict[str, dict] = {}

        def walk(node_id: str, eff: float, path: list[str], visited: set[str]) -> None:
            owners = [(u, data.get("pct"))
                      for u, _v, k, data in self.g.in_edges(node_id, keys=True, data=True)
                      if k == "OWNS"]
            if not owners:
                # an ultimate owner (top of the chain)
                if node_id != root_id:
                    self._record_ubo(results, node_id, eff, path)
                return
            for owner, pct in owners:
                p = float(pct) if pct is not None else None
                new_eff = eff * (p / 100.0) if p is not None else eff
                if owner in visited:  # circular ownership
                    self._record_ubo(results, owner, new_eff, path + [owner], circular=True)
                    continue
                ndata = self.g.nodes[owner]
                # a natural person is always a terminal beneficial owner
                if ndata.get("etype") == EntityType.PERSON.value:
                    self._record_ubo(results, owner, new_eff, path + [owner])
                walk(owner, new_eff, path + [owner], visited | {owner})

        walk(root_id, 1.0, [root_id], {root_id})
        out = sorted(results.values(), key=lambda d: -d["effective_pct"])
        for r in out:
            r["above_threshold"] = r["effective_pct"] >= min_pct
        return out

    def _record_ubo(self, results, node_id, eff, path, circular=False) -> None:
        data = self.g.nodes[node_id]
        pct = round(eff * 100.0, 2)
        rec = results.get(node_id)
        if rec is None or pct > rec["effective_pct"]:
            results[node_id] = {
                "entity_id": node_id,
                "name": data.get("label", node_id),
                "type": data.get("etype", ""),
                "is_person": data.get("etype") == EntityType.PERSON.value,
                "effective_pct": pct,
                "path": path,
                "circular": circular,
                "opaque": data.get("attributes", {}).get("opaque", False),
            }

    def related_parties(self, target_id: str) -> list[dict]:
        """Counterparties / entities that share an owner or director with the
        target — classic related-party and conflict-of-interest signal."""
        target_people = self._connected_people(target_id)
        conflicts = []
        for nid, data in self.g.nodes(data=True):
            if nid == target_id or data.get("etype") not in (
                EntityType.LEGAL_ENTITY.value, EntityType.COUNTERPARTY.value):
                continue
            shared = target_people & self._connected_people(nid)
            if shared:
                conflicts.append({
                    "entity_id": nid,
                    "name": data.get("label", nid),
                    "type": data.get("etype"),
                    "shared_individuals": [self.g.nodes[p].get("label", p) for p in shared],
                })
        return conflicts

    def _connected_people(self, node_id: str) -> set[str]:
        people = set()
        for u, _v, k in self.g.in_edges(node_id, keys=True):
            if k in ("OWNS", "DIRECTOR_OF") and \
               self.g.nodes[u].get("etype") == EntityType.PERSON.value:
                people.add(u)
        return people

    def neighbors(self, node_id: str) -> list[dict]:
        out = []
        for _u, v, k in self.g.out_edges(node_id, keys=True):
            out.append({"id": v, "name": self.g.nodes[v].get("label", v), "rel": k, "dir": "out"})
        for u, _v, k in self.g.in_edges(node_id, keys=True):
            out.append({"id": u, "name": self.g.nodes[u].get("label", u), "rel": k, "dir": "in"})
        return out

    # ---------------------------------------------------------------- export
    def to_d3(self) -> dict:
        nodes = [{
            "id": nid, "label": data.get("label", nid), "type": data.get("etype", ""),
            "jurisdiction": data.get("jurisdiction", ""),
            "flags": data.get("attributes", {}).get("flags", []),
        } for nid, data in self.g.nodes(data=True)]
        links = [{
            "source": u, "target": v, "type": k,
            "pct": data.get("pct"),
        } for u, v, k, data in self.g.edges(keys=True, data=True)]
        return {"nodes": nodes, "links": links}

    @property
    def stats(self) -> dict:
        from collections import Counter
        types = Counter(d.get("etype", "?") for _, d in self.g.nodes(data=True))
        rels = Counter(k for _, _, k in self.g.edges(keys=True))
        return {"nodes": self.g.number_of_nodes(), "edges": self.g.number_of_edges(),
                "by_type": dict(types), "by_rel": dict(rels)}
