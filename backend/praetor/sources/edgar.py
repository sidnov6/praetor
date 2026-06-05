"""SEC EDGAR — the real data room.

Pulls genuinely public, legally-filed documents for a real company:
  - 10-K  : business, risk factors, legal proceedings, MD&A, cybersecurity,
            human capital (the richest diligence text there is)
  - DEF 14A: executive compensation, change-of-control, related-party deals
  - EX-10.*: material contracts / compensation agreements
  - EX-21.*: list of subsidiaries (real legal entities for the graph)
  - XBRL  : real reported financials (companyfacts)

Everything is cached to disk and the bronze layer, so reruns are offline.
EDGAR requires a descriptive User-Agent and ~10 req/s politeness.
"""
from __future__ import annotations

import re
import time
from typing import Optional

from .base import BaseSource, slug

_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
_FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}"


class EdgarSource(BaseSource):
    name = "edgar"

    def __init__(self, config=None, lake=None):
        super().__init__(config, lake)
        self._timeout = 30.0
        self._ua = {"User-Agent": self.cfg.sec_user_agent,
                    "Accept-Encoding": "gzip, deflate"}
        self._last = 0.0

    # ----------------------------------------------------------- raw http
    def _get(self, url: str, key: str, *, as_json: bool = True):
        cached = self._read_cache(key)
        if cached is not None:
            return cached, "cache"
        if self.cfg.offline:
            fx = self._read_fixture(key)
            return (fx, "fixture") if fx is not None else (None, "none")
        try:
            import httpx
            # politeness throttle (~6 req/s)
            dt = time.time() - self._last
            if dt < 0.16:
                time.sleep(0.16 - dt)
            with httpx.Client(timeout=self._timeout, headers=self._ua,
                              follow_redirects=True) as client:
                resp = client.get(url)
            self._last = time.time()
            if resp.status_code == 200:
                data = resp.json() if as_json else resp.text
                self._write_cache(key, data)
                return data, "live"
        except Exception:
            pass
        return None, "none"

    # ----------------------------------------------------------- resolve
    def resolve(self, query: str) -> Optional[dict]:
        """Resolve a ticker or company name to {cik, name, ticker}."""
        data, _ = self._get(_TICKERS_URL, "company_tickers")
        if not data:
            return None
        q = query.strip().lower()
        rows = list(data.values())
        for row in rows:  # exact ticker
            if row["ticker"].lower() == q:
                return {"cik": str(row["cik_str"]).zfill(10),
                        "name": row["title"], "ticker": row["ticker"]}
        for row in rows:  # name contains
            if q in row["title"].lower():
                return {"cik": str(row["cik_str"]).zfill(10),
                        "name": row["title"], "ticker": row["ticker"]}
        return None

    # ----------------------------------------------------------- filings
    def submissions(self, cik: str) -> Optional[dict]:
        data, _ = self._get(_SUBMISSIONS.format(cik=cik), f"submissions-{cik}")
        return data

    def company_meta(self, cik: str) -> dict:
        sub = self.submissions(cik) or {}
        addr = (sub.get("addresses", {}) or {}).get("business", {}) or {}
        return {
            "name": sub.get("name", ""),
            "sic": sub.get("sicDescription", ""),
            "ein": sub.get("ein", ""),
            "exchanges": sub.get("exchanges", []),
            "city": addr.get("city", ""),
            "state": addr.get("stateOrCountry", ""),
            "country": addr.get("stateOrCountryDescription", addr.get("stateOrCountry", "")),
            "state_code": addr.get("stateOrCountry", ""),
            "tickers": sub.get("tickers", []),
            "category": sub.get("category", ""),
        }

    def latest_filings(self, cik: str, forms: list[str], limit_each: int = 1) -> list[dict]:
        sub = self.submissions(cik)
        if not sub:
            return []
        rec = sub["filings"]["recent"]
        out, counts = [], {f: 0 for f in forms}
        for i in range(len(rec["form"])):
            form = rec["form"][i]
            if form in forms and counts[form] < limit_each:
                counts[form] += 1
                out.append({
                    "form": form,
                    "accession": rec["accessionNumber"][i],
                    "accession_nodash": rec["accessionNumber"][i].replace("-", ""),
                    "primary_doc": rec["primaryDocument"][i],
                    "filing_date": rec["filingDate"][i],
                    "primary_desc": rec.get("primaryDocDescription", [""] * len(rec["form"]))[i],
                })
        return out

    def filing_dir(self, cik: str, accession_nodash: str) -> str:
        return _ARCHIVE.format(cik=str(int(cik)), acc=accession_nodash)

    def document_text(self, cik: str, accession_nodash: str, filename: str) -> str:
        url = f"{self.filing_dir(cik, accession_nodash)}/{filename}"
        raw, _ = self._get(url, f"doc-{accession_nodash}-{slug(filename)}", as_json=False)
        return clean_html(raw) if raw else ""

    def exhibits(self, cik: str, accession: str) -> list[dict]:
        """Return [{type, filename}] for a filing by parsing its index page."""
        nodash = accession.replace("-", "")
        idx_url = f"{self.filing_dir(cik, nodash)}/{accession}-index.htm"
        html, _ = self._get(idx_url, f"index-{nodash}", as_json=False)
        if not html:
            return []
        out = []
        # table rows: ... <a href="...file">file</a></td><td>TYPE</td>
        for m in re.finditer(
                r'href="([^"]+?)"[^>]*>([^<]+?)</a>\s*</td>\s*<td[^>]*>\s*([A-Z0-9.\-]+)?',
                html):
            href, docname, typ = m.group(1), m.group(2).strip(), (m.group(3) or "").strip()
            if typ and (typ.startswith("EX-") or typ in ("10-K", "DEF 14A")):
                out.append({"type": typ, "filename": href.split("/")[-1]})
        return out

    # ----------------------------------------------------------- financials
    def company_facts(self, cik: str) -> Optional[dict]:
        data, _ = self._get(_FACTS.format(cik=cik), f"facts-{cik}")
        return data

    def financial_series(self, cik: str, concepts: list[str], unit: str = "USD") -> dict:
        """Pull annual (10-K, FY) values for the first matching concept name."""
        facts = self.company_facts(cik)
        if not facts:
            return {}
        usg = facts.get("facts", {}).get("us-gaap", {})
        for concept in concepts:
            node = usg.get(concept)
            if not node:
                continue
            series = node.get("units", {}).get(unit, [])
            annual = {}
            for v in series:
                if v.get("form") == "10-K" and v.get("fp") == "FY" and v.get("fy"):
                    annual[int(v["fy"])] = v["val"]
            if annual:
                return {"concept": concept, "label": node.get("label", concept),
                        "unit": unit, "by_year": dict(sorted(annual.items()))}
        return {}


# --------------------------------------------------------------------------- #
# minimal HTML -> text (no extra deps); good enough for filing prose extraction
# --------------------------------------------------------------------------- #
from html.parser import HTMLParser
import html as _html


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in ("p", "br", "div", "tr", "li", "h1", "h2", "h3", "table"):
            self.parts.append("\n")
        if tag == "td":
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag in ("p", "div", "tr", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def clean_html(raw: str) -> str:
    if not raw:
        return ""
    if "<" not in raw:
        return raw
    p = _Text()
    try:
        p.feed(raw)
        text = "".join(p.parts)
    except Exception:
        text = re.sub(r"<[^>]+>", " ", raw)
    text = _html.unescape(text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


# --------------------------------------------------------------------------- #
# 10-K item segmentation — the "documents" of the EDGAR data room
# --------------------------------------------------------------------------- #
# Canonical Form 10-K item map (the diligence-relevant ones), with the workstream
# kind each maps to so the classifier/agents can target them directly.
TENK_ITEMS: dict[str, tuple[str, str]] = {
    "1":  ("Business", "commercial"),
    "1A": ("Risk Factors", "risk_factors"),
    "1C": ("Cybersecurity", "it_security"),
    "2":  ("Properties", "other"),
    "3":  ("Legal Proceedings", "litigation"),
    "5":  ("Market for Registrant's Common Equity", "financials"),
    "7":  ("Management's Discussion and Analysis", "financials"),
    "7A": ("Quantitative and Qualitative Disclosures About Market Risk", "financials"),
    "8":  ("Financial Statements and Supplementary Data", "financials"),
    "9A": ("Controls and Procedures", "controls"),
    # Many 10-Ks incorporate the financial statements + notes (income-tax/NOL/§382,
    # impairments, debt covenants, contingencies) by reference into Item 15 — ingest
    # it as 'financials' so the prose scans (CENSUS/FISCUS/ESG) actually see the notes.
    "15": ("Exhibits, Financial Statement Schedules and Notes", "financials"),
}

_ITEM_HEADER = re.compile(r"(?im)^\s*item\s+(\d{1,2}[A-C]?)[\.\):—\-\s]")


def split_10k_items(text: str) -> dict[str, str]:
    """Segment a 10-K into {item_number: body_text}.

    A 10-K names every item twice (table of contents + the section itself). We
    collect all header positions, slice the text between consecutive headers, and
    keep the LONGEST slice per item — the TOC entries are short, the real bodies
    are long. Robust, dependency-free, and good enough for prose extraction."""
    if not text:
        return {}
    matches = list(_ITEM_HEADER.finditer(text))
    if not matches:
        return {}
    segments: dict[str, list[str]] = {}
    for i, m in enumerate(matches):
        item = m.group(1).upper()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        segments.setdefault(item, []).append(body)
    return {item: max(bodies, key=len) for item, bodies in segments.items()}


# subsidiary-line heuristic for EX-21: a corporate-form suffix marks a real entity
_CORP_SUFFIX = re.compile(
    r"\b(inc|inc\.|incorporated|llc|l\.l\.c\.|ltd|limited|corp|corporation|co|company"
    r"|gmbh|ag|sarl|s\.a\.|sa|s\.a\.s|sas|bv|b\.v\.|nv|n\.v\.|plc|lp|llp|pte|pty"
    r"|spa|s\.p\.a|srl|s\.r\.l|oy|ab|kg|kgaa|sdn|bhd|holdings?|k\.k\.)\b", re.I)
_JURIS_HINT = re.compile(
    r"\b(delaware|nevada|california|texas|germany|france|japan|china|india|canada"
    r"|netherlands|luxembourg|ireland|singapore|malaysia|vietnam|chile|australia"
    r"|united states|u\.s\.|uk|united kingdom|switzerland|spain|italy|mexico|brazil"
    r"|cayman|bermuda|jersey|guernsey|hong kong|korea|taiwan|arizona|ohio)\b", re.I)


def parse_ex21_subsidiaries(text: str, max_rows: int = 60) -> list[dict]:
    """Best-effort parse of an EX-21 'Subsidiaries of the Registrant' exhibit into
    [{name, jurisdiction}]. Formats vary wildly; we keep lines that carry a
    corporate-form suffix and pull a jurisdiction hint when one is present."""
    out: list[dict] = []
    seen: set[str] = set()
    # header / boilerplate lines that carry a corporate suffix but aren't subsidiaries
    _HDR = re.compile(r"subsidiar(?:y|ies) of|exhibit\s*21|name of (?:the )?(?:entity|"
                      r"subsidiary|company)|jurisdiction of|state or (?:other )?"
                      r"(?:country|jurisdiction)|registrant", re.I)
    for raw_line in text.splitlines():
        line = re.sub(r"\s{2,}", "  ", raw_line.strip())
        if not line or len(line) > 160:
            continue
        if not _CORP_SUFFIX.search(line):
            continue
        if _HDR.search(line):
            continue
        # split name / jurisdiction on a 2+-space gap or trailing jurisdiction hint
        jm = _JURIS_HINT.search(line)
        if "  " in line:
            parts = [p.strip(" \t|·-") for p in line.split("  ") if p.strip(" \t|·-")]
            name = parts[0]
            juris = parts[-1] if len(parts) > 1 and _JURIS_HINT.search(parts[-1]) else (
                jm.group(0) if jm else "")
        else:
            name = line[:jm.start()].strip() if jm else line
            juris = jm.group(0) if jm else ""
        name = re.sub(r"^[\d.\)\(\-•\s]+", "", name).strip(" .,-|")
        if len(name) < 3 or not _CORP_SUFFIX.search(name):
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "jurisdiction": juris.title() if juris else ""})
        if len(out) >= max_rows:
            break
    return out
