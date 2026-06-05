"""OpenCorporates — company registry across jurisdictions. Most data needs a
paid API token; the public search works for light use. Also exposes a
fixture-backed hook for German registries (Handelsregister / Transparenzregister)
where UBO data is not freely API-accessible."""
from __future__ import annotations

from typing import Any

from .base import BaseSource

_URL = "https://api.opencorporates.com/v0.4/companies/search"


class OpenCorporatesSource(BaseSource):
    name = "opencorporates"
    base_url = _URL

    @property
    def keyless(self) -> bool:
        return not bool(self.cfg.opencorporates_token)

    def search(self, name: str, jurisdiction: str = "", deal_id: str = "") -> list[dict]:
        key = f"oc-{name}-{jurisdiction}"
        params: dict[str, Any] = {"q": name, "per_page": 5}
        if jurisdiction:
            params["jurisdiction_code"] = jurisdiction
        if self.cfg.opencorporates_token:
            params["api_token"] = self.cfg.opencorporates_token
        payload, prov = self.fetch(key, _URL, params=params)
        if deal_id and payload is not None:
            self.store_raw(deal_id, f"oc:{name}", payload)
        return self._normalize(payload, prov)

    def _normalize(self, payload: Any, prov: str) -> list[dict]:
        out: list[dict] = []
        if not payload:
            return out
        companies = (payload.get("results", {}) or {}).get("companies", [])
        for wrap in companies:
            c = wrap.get("company", {})
            out.append({
                "name": c.get("name", ""),
                "number": c.get("company_number", ""),
                "jurisdiction": c.get("jurisdiction_code", ""),
                "status": c.get("current_status", ""),
                "incorporation_date": c.get("incorporation_date", ""),
                "company_type": c.get("company_type", ""),
                "provenance": prov,
                "url": c.get("opencorporates_url", ""),
            })
        return out

    def german_ubo(self, name: str, deal_id: str = "") -> list[dict]:
        """Transparenzregister-style UBO records (fixture-backed; the German
        registers are not openly API-accessible). Returns beneficial owners."""
        payload = self._read_fixture(f"de-ubo-{name}")
        if payload is None:
            return []
        if deal_id:
            self.store_raw(deal_id, f"de-ubo:{name}", payload)
        return payload.get("beneficial_owners", []) if isinstance(payload, dict) else payload
