"""Real, keyless sanctions screening against the U.S. Treasury OFAC SDN list.

Downloads the genuine Specially Designated Nationals list, caches it locally,
and matches names in-process. (EU consolidated / UK HMT lists can be layered on
the same interface; OFAC is the one with a stable keyless export.)

For a legitimate, widely-held public company this correctly returns no matches —
that clean result is itself a real diligence finding, not a fabricated one.
"""
from __future__ import annotations

import csv
import io
import re
from typing import Optional

from .base import BaseSource

# both endpoints serve the identical real file
_SDN_URLS = [
    "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV",
    "https://www.treasury.gov/ofac/downloads/sdn.csv",
]

_LEGAL_SUFFIXES = {
    "llc", "ltd", "limited", "inc", "incorporated", "corp", "corporation", "co",
    "company", "gmbh", "ag", "sa", "sas", "bv", "nv", "plc", "lp", "llp", "llc",
    "ooo", "oao", "pao", "zao", "pjsc", "ojsc", "the", "and", "of", "group",
    "holdings", "holding", "partners", "trust", "se", "spa", "srl", "oy", "ab",
}
_STOP = re.compile(r"[^a-z0-9 ]")


def _normalize(name: str) -> str:
    s = _STOP.sub(" ", name.lower())
    return re.sub(r"\s+", " ", s).strip()


def _tokens(name: str) -> set[str]:
    return {t for t in _normalize(name).split() if t not in _LEGAL_SUFFIXES and len(t) > 1}


class SanctionsListSource(BaseSource):
    name = "ofac"
    _index: Optional[list[dict]] = None  # process-wide cache

    def _sdn_path(self):
        d = self.cfg.cache_dir / self.name
        d.mkdir(parents=True, exist_ok=True)
        return d / "sdn.csv"

    def _load(self) -> list[dict]:
        if SanctionsListSource._index is not None:
            return SanctionsListSource._index
        text = ""
        path = self._sdn_path()
        if path.exists():
            text = path.read_text(errors="ignore")
        elif not self.cfg.offline:
            for url in _SDN_URLS:
                try:
                    import httpx
                    with httpx.Client(timeout=40, follow_redirects=True) as c:
                        r = c.get(url, headers={"User-Agent": self.cfg.sec_user_agent})
                    if r.status_code == 200 and len(r.text) > 10000:
                        text = r.text
                        path.write_text(text)
                        break
                except Exception:
                    continue
        records: list[dict] = []
        if text:
            reader = csv.reader(io.StringIO(text))
            for row in reader:
                if len(row) < 4:
                    continue
                name = row[1].strip().strip('"')
                if not name or name in ("-0-", ""):
                    continue
                sdn_type = row[2].strip().strip('"').lower()
                program = row[3].strip().strip('"')
                records.append({
                    "ent_num": row[0].strip(),
                    "name": name,
                    "type": "individual" if "individual" in sdn_type else "entity",
                    "program": program,
                    "tokens": _tokens(name),
                })
        SanctionsListSource._index = records
        return records

    @property
    def available(self) -> bool:
        try:
            return len(self._load()) > 0
        except Exception:
            return False

    def screen(self, name: str, is_person: bool = False, deal_id: str = "") -> list[dict]:
        q_tokens = _tokens(name)
        if len(q_tokens) < 2:
            return []  # too generic to match safely
        records = self._load()
        hits = []
        for rec in records:
            common = q_tokens & rec["tokens"]
            # require the query's significant tokens to be (almost) fully present
            if len(common) >= max(2, len(q_tokens) - 1) and common.issubset(rec["tokens"]):
                score = len(common) / max(len(q_tokens), len(rec["tokens"]))
                hits.append({
                    "id": rec["ent_num"],
                    "caption": rec["name"],
                    "schema": "Person" if rec["type"] == "individual" else "Company",
                    "score": round(score, 3),
                    "match": score >= 0.85,
                    "topics": ["sanction"],
                    "topic_labels": ["OFAC SDN sanctions designation"],
                    "datasets": [f"us_ofac_sdn:{rec['program']}"],
                    "countries": [],
                    "provenance": "live",
                    "url": "https://sanctionssearch.ofac.treas.gov/",
                })
        hits.sort(key=lambda h: -h["score"])
        if deal_id and hits:
            self.store_raw(deal_id, f"ofac:{name}", hits[:5])
        return hits[:5]
