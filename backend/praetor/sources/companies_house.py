"""Companies House (UK) — free registry. Company profile, officers (directors),
and persons-with-significant-control (the UK beneficial-ownership register).
Needs a free API key; falls back to fixtures/cache when absent."""
from __future__ import annotations

from typing import Any, Optional

from .base import BaseSource

_BASE = "https://api.company-information.service.gov.uk"


class CompaniesHouseSource(BaseSource):
    name = "companies_house"
    base_url = _BASE

    @property
    def keyless(self) -> bool:
        return False

    @property
    def available(self) -> bool:
        # available if we have a key OR a fixture/cache can answer
        return bool(self.cfg.companies_house_api_key) or True

    def _auth(self) -> Optional[tuple[str, str]]:
        # CH uses HTTP basic auth: key as username, empty password.
        return (self.cfg.companies_house_api_key, "") if self.cfg.companies_house_api_key else None

    def _get(self, key: str, path: str, params: Optional[dict] = None) -> tuple[Any, str]:
        # BaseSource.fetch handles cache/fixture; we add basic-auth via httpx here.
        cached = self._read_cache(key)
        if cached is not None:
            return cached, "cache"
        auth = self._auth()
        if auth and not self.cfg.offline:
            try:
                import httpx
                with httpx.Client(timeout=self._timeout, auth=auth) as client:
                    resp = client.get(_BASE + path, params=params)
                if resp.status_code == 200:
                    data = resp.json()
                    self._write_cache(key, data)
                    return data, "live"
            except Exception:
                pass
        fx = self._read_fixture(key)
        return (fx, "fixture") if fx is not None else (None, "none")

    def profile(self, name: str, deal_id: str = "") -> dict:
        """Search for a company and pull officers + PSC. Returns a bundle."""
        search, prov = self._get(f"search-{name}", "/search/companies", {"q": name, "items_per_page": 1})
        if deal_id and search is not None:
            self.store_raw(deal_id, f"ch-search:{name}", search)
        items = (search or {}).get("items", [])
        if not items:
            return {"found": False, "provenance": prov}
        top = items[0]
        number = top.get("company_number", "")
        officers, _ = self._get(f"officers-{number}", f"/company/{number}/officers", {"items_per_page": 35})
        psc, _ = self._get(f"psc-{number}", f"/company/{number}/persons-with-significant-control",
                           {"items_per_page": 35})
        if deal_id:
            if officers is not None:
                self.store_raw(deal_id, f"ch-officers:{number}", officers)
            if psc is not None:
                self.store_raw(deal_id, f"ch-psc:{number}", psc)
        return {
            "found": True,
            "company_number": number,
            "title": top.get("title", name),
            "status": top.get("company_status", ""),
            "address": top.get("address_snippet", ""),
            "incorporated": top.get("date_of_creation", ""),
            "officers": self._officers(officers),
            "psc": self._psc(psc),
            "provenance": prov,
            "url": f"https://find-and-update.company-information.service.gov.uk/company/{number}",
        }

    def _officers(self, payload: Any) -> list[dict]:
        if not payload:
            return []
        return [{
            "name": o.get("name", ""),
            "role": o.get("officer_role", ""),
            "appointed": o.get("appointed_on", ""),
            "resigned": o.get("resigned_on", ""),
            "nationality": o.get("nationality", ""),
            "occupation": o.get("occupation", ""),
        } for o in payload.get("items", [])]

    def _psc(self, payload: Any) -> list[dict]:
        if not payload:
            return []
        out = []
        for p in payload.get("items", []):
            out.append({
                "name": p.get("name", ""),
                "kind": p.get("kind", ""),
                "nature_of_control": p.get("natures_of_control", []),
                "nationality": p.get("nationality", ""),
            })
        return out
