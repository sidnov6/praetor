"""OpenSanctions — the open-source backbone for sanctions, PEP and enforcement
screening (OFAC, EU consolidated, UN, UK HMT, and PEP/crime datasets)."""
from __future__ import annotations

from typing import Any

from .base import BaseSource

_MATCH_URL = "https://api.opensanctions.org/match/default"

_TOPIC_LABELS = {
    "sanction": "Sanctions designation",
    "sanction.linked": "Sanctions-linked",
    "role.pep": "Politically Exposed Person",
    "role.rca": "Relative/Close Associate of a PEP",
    "crime": "Criminal / enforcement record",
    "crime.fraud": "Fraud",
    "crime.financial": "Financial crime",
    "crime.bribery": "Bribery / corruption",
    "wanted": "Wanted / law enforcement",
    "debarment": "Debarment",
}


class OpenSanctionsSource(BaseSource):
    name = "opensanctions"
    base_url = _MATCH_URL

    @property
    def keyless(self) -> bool:
        return not bool(self.cfg.opensanctions_api_key)

    def _headers(self) -> dict:
        if self.cfg.opensanctions_api_key:
            return {"Authorization": f"ApiKey {self.cfg.opensanctions_api_key}"}
        return {}

    def screen(self, name: str, schema: str = "Person", country: str = "",
               deal_id: str = "") -> list[dict]:
        key = f"{schema}-{name}-{country}"
        props: dict[str, Any] = {"name": [name]}
        if country:
            props["country"] = [country]
        body = {"queries": {"q": {"schema": schema, "properties": props}}}
        payload, prov = self.fetch(key, _MATCH_URL, method="POST", json_body=body,
                                   headers=self._headers())
        if deal_id and payload is not None:
            self.store_raw(deal_id, f"screen:{key}", payload)
        return self._normalize(payload, prov)

    def _normalize(self, payload: Any, prov: str) -> list[dict]:
        out: list[dict] = []
        if not payload:
            return out
        results = (payload.get("responses", {}).get("q", {}) or {}).get("results", [])
        for r in results:
            score = float(r.get("score", 0) or 0)
            if score < 0.5 and r.get("match") is not True:
                continue
            topics = (r.get("properties", {}) or {}).get("topics", []) or r.get("topics", [])
            countries = (r.get("properties", {}) or {}).get("country", []) or r.get("countries", [])
            datasets = r.get("datasets", [])
            out.append({
                "id": r.get("id", ""),
                "caption": r.get("caption", ""),
                "schema": r.get("schema", ""),
                "score": round(score, 3),
                "match": bool(r.get("match")),
                "topics": topics,
                "topic_labels": [_TOPIC_LABELS.get(t, t) for t in topics],
                "datasets": datasets,
                "countries": countries,
                "provenance": prov,
                "url": f"https://www.opensanctions.org/entities/{r.get('id','')}/",
            })
        out.sort(key=lambda x: -x["score"])
        return out
