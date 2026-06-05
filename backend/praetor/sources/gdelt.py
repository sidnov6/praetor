"""GDELT — global news index, free and keyless. Used for adverse-media mining:
litigation, fraud, corruption, environmental and regulatory coverage."""
from __future__ import annotations

from typing import Any

from .base import BaseSource

_URL = "https://api.gdeltproject.org/api/v2/doc/doc"

_ADVERSE_TERMS = [
    "fraud", "lawsuit", "sue", "sued", "litigation", "investigation", "probe",
    "sanction", "sanctions", "corruption", "bribery", "bribe", "money laundering",
    "fine", "fined", "penalty", "settlement", "indicted", "indictment",
    "misconduct", "scandal", "breach", "violation", "regulator", "recall",
    "pollution", "spill", "contamination", "insolvency", "bankruptcy",
]


class GdeltSource(BaseSource):
    name = "gdelt"
    base_url = _URL

    def adverse_media(self, name: str, max_records: int = 25, deal_id: str = "") -> list[dict]:
        key = f"adverse-{name}"
        query = f'"{name}" (fraud OR lawsuit OR investigation OR sanctions OR ' \
                f'corruption OR bribery OR fine OR penalty OR misconduct OR scandal)'
        params = {"query": query, "mode": "ArtList", "format": "json",
                  "maxrecords": max_records, "sort": "DateDesc"}
        payload, prov = self.fetch(key, _URL, params=params)
        if deal_id and payload is not None:
            self.store_raw(deal_id, f"adverse:{name}", payload)
        return self._normalize(payload, prov)

    def _normalize(self, payload: Any, prov: str) -> list[dict]:
        out: list[dict] = []
        if not payload:
            return out
        for art in payload.get("articles", []):
            title = art.get("title", "")
            hay = (title + " " + art.get("url", "")).lower()
            hits = sorted({t for t in _ADVERSE_TERMS if t in hay})
            out.append({
                "title": title,
                "url": art.get("url", ""),
                "domain": art.get("domain", ""),
                "seendate": art.get("seendate", ""),
                "country": art.get("sourcecountry", ""),
                "language": art.get("language", ""),
                "adverse_terms": hits,
                "adverse": bool(hits),
                "provenance": prov,
            })
        # surface the genuinely adverse coverage first
        out.sort(key=lambda a: (-len(a["adverse_terms"]), a.get("seendate", "")), reverse=False)
        out.sort(key=lambda a: -len(a["adverse_terms"]))
        return out
