"""GLEIF — Global Legal Entity Identifier Foundation. Free, keyless. Canonical
legal-entity identity (LEI), jurisdiction, registration status, parent links."""
from __future__ import annotations

from typing import Any, Optional

from .base import BaseSource

_URL = "https://api.gleif.org/api/v1/lei-records"


class GleifSource(BaseSource):
    name = "gleif"
    base_url = _URL

    def lookup(self, name: str, deal_id: str = "") -> list[dict]:
        key = f"name-{name}"
        params = {"filter[entity.legalName]": name, "page[size]": 5}
        payload, prov = self.fetch(key, _URL, params=params)
        if deal_id and payload is not None:
            self.store_raw(deal_id, f"lei:{name}", payload)
        return self._normalize(payload, prov)

    def search(self, query: str, limit: int = 8) -> list[dict]:
        """Global company search across the GLEIF universe (millions of legal
        entities), returning name + LEI + headquarters city/country for the
        world globe. Partial-name matching via the legalName filter."""
        q = (query or "").strip()
        if len(q) < 2:
            return []
        key = f"search-{q}-{limit}"
        params = {"filter[entity.legalName]": q, "page[size]": min(limit, 15)}
        payload, prov = self.fetch(key, _URL, params=params)
        return self._normalize(payload, prov)

    def by_lei(self, lei: str) -> Optional[dict]:
        key = f"lei-rec-{lei}"
        payload, prov = self.fetch(key, f"{_URL}/{lei}")
        if not payload:
            return None
        data = payload.get("data")
        recs = self._normalize({"data": [data] if isinstance(data, dict) else data}, prov)
        return recs[0] if recs else None

    def relationships(self, lei: str, deal_id: str = "") -> dict:
        """Real ownership structure: direct/ultimate parent and direct children."""
        out: dict[str, list[dict]] = {"direct_parent": [], "ultimate_parent": [], "children": []}
        for rel, url_part in (("direct_parent", "direct-parent"),
                              ("ultimate_parent", "ultimate-parent"),
                              ("children", "direct-children")):
            payload, _ = self.fetch(f"rel-{rel}-{lei}",
                                    f"https://api.gleif.org/api/v1/lei-records/{lei}/{url_part}")
            if not payload:
                continue
            data = payload.get("data", [])
            if isinstance(data, dict):
                data = [data]
            for rec in data:
                attr = rec.get("attributes", {})
                entity = attr.get("entity", {})
                out[rel].append({
                    "lei": attr.get("lei", rec.get("id", "")),
                    "legal_name": (entity.get("legalName") or {}).get("name", ""),
                    "jurisdiction": entity.get("jurisdiction", ""),
                })
            if deal_id and payload:
                self.store_raw(deal_id, f"gleif-{rel}:{lei}", payload)
        return out

    def _normalize(self, payload: Any, prov: str) -> list[dict]:
        out: list[dict] = []
        if not payload:
            return out
        for rec in payload.get("data", []):
            attr = rec.get("attributes", {})
            entity = attr.get("entity", {})
            legal_name = (entity.get("legalName") or {}).get("name", "")
            addr = entity.get("legalAddress", {}) or {}
            hq = entity.get("headquartersAddress", {}) or {}
            lei = attr.get("lei", rec.get("id", ""))
            out.append({
                "lei": lei,
                "legal_name": legal_name,
                "jurisdiction": entity.get("jurisdiction", ""),
                "status": entity.get("status", ""),
                "registration_status": (attr.get("registration", {}) or {}).get("status", ""),
                "country": addr.get("country", ""),
                "city": addr.get("city", ""),
                # headquarters address is the one we place on the globe (fall back to legal)
                "hq_country": hq.get("country", "") or addr.get("country", ""),
                "hq_city": hq.get("city", "") or addr.get("city", ""),
                "provenance": prov,
                "url": f"https://search.gleif.org/#/record/{lei}",
            })
        return out
