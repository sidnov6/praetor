"""Build a real diligence engagement from a public company's SEC filings.

The hard project rule is *real data only*. A private target's data room is
confidential, so the runnable, honest stand-in for one is the genuine public
disclosure record of a real listed company: its latest 10-K (segmented into
items: Business, Risk Factors, Cybersecurity, Legal Proceedings, MD&A...), its
DEF 14A proxy, EX-21 subsidiary list, EX-10 material contracts, and XBRL
financials. Every document this loads is a legally-filed primary source, stored
to the bronze layer with its SEC URL, so every downstream finding can cite it.

This is framed as a capability demo on public filings — not investment advice.
"""
from __future__ import annotations

import hashlib
import re
from typing import Optional

from pathlib import Path

from .geo import geocode, us_state_to_country
from .ingestion.classifier import classify
from .ingestion.parser import parse_file
from .knowledge.graph import DealGraph
from .knowledge.index import HybridIndex
from .knowledge.lakehouse import Lakehouse
from .models import (
    Deal, Entity, EntityType, Relationship, SourceRef, SourceType, new_id,
)
from .sources.edgar import (
    EdgarSource, TENK_ITEMS, parse_ex21_subsidiaries, split_10k_items,
)
from .sources.base import slug
from .sources.gleif import GleifSource

_ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{fn}"
_EXEC_OFFICER_HDR = re.compile(
    r"(?is)information about (?:our |the )?executive officers.{0,40}?\n(.{200,6000}?)"
    r"(?:\n\s*item\s+\d|\bpart\s+i\b|\Z)")
# "Name, 54, has served as ..." / "Mark Widmar  58  Chief Executive Officer"
_OFFICER_ROW = re.compile(
    r"(?m)^([A-Z][a-zA-Z'.\-]+(?:\s+[A-Z][a-zA-Z'.\-]+){1,3})[\s,]+(\d{2})[\s,]+"
    r"([A-Za-z][A-Za-z ,&/\-]{4,80})")
# a captured "title" must actually read like an executive title — this is what
# rejects 10-K table-of-contents rows ("Risk Factors 23 Legal Proceedings")
_EXEC_TITLE = re.compile(
    r"chief|president|vice[- ]president|executive|officer|secretary|treasurer|"
    r"controller|general counsel|chair(?:man|woman|person)?|founder|principal|"
    r"\bC[EFOT]O\b|head of", re.I)


def _chunk(text: str, size: int = 900) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, buf = [], ""
    for p in paras:
        if len(buf) + len(p) + 2 <= size:
            buf = f"{buf}\n\n{p}" if buf else p
        else:
            if buf:
                chunks.append(buf)
            buf = p if len(p) <= size else p[:size]
    if buf:
        chunks.append(buf)
    return chunks or ([text[:size]] if text else [])


class DealFactory:
    """Resolves a ticker to a real issuer and materialises a diligence engagement."""

    def __init__(self, lake: Lakehouse, *, edgar: Optional[EdgarSource] = None):
        self.lake = lake
        self.edgar = edgar or EdgarSource(lake=lake)

    # ------------------------------------------------------------------ deal
    def build(self, ticker: str, *, code_name: str = "", buyer: str = "") -> Deal:
        res = self.edgar.resolve(ticker)
        if not res:
            raise ValueError(
                f"Could not resolve ticker/name '{ticker}' against SEC EDGAR. "
                "Check connectivity or use a valid US-listed ticker.")
        cik, name = res["cik"], res["name"]
        meta = self.edgar.company_meta(cik)
        sector = meta.get("sic", "") or "Public company"
        juris = meta.get("country", "") or meta.get("state", "") or "US"
        code = code_name or f"Project {res['ticker'].title()}"
        deal = Deal(
            id=res["ticker"].lower(),
            code_name=code,
            target_name=name.title() if name.isupper() else name,
            jurisdiction=juris,
            sector=sector,
            description=(
                f"Capability assessment of {name.title()} ({res['ticker']}, "
                f"CIK {cik}) using its public SEC disclosure record as a proxy "
                f"data room. Sector: {sector}."),
            rationale=(
                "Illustrative buy-side diligence over a real issuer's primary "
                "filings — every finding traces to a legally-filed source document."),
            parties={"buyer": buyer or "Illustrative Acquirer",
                     "advisor": "PRAETOR Diligence",
                     "target": name.title()},
            seed_entities=[{"name": name.title(), "role": "target"}],
            known_structure={"cik": cik, "ticker": res["ticker"]},
            source_kind="edgar",
        )
        state = meta.get("state_code", "")
        self._resolve_geo(deal, name=deal.target_name, city=meta.get("city", ""),
                          country=us_state_to_country(state), region=state)
        self.lake.save_deal(deal)
        return deal

    # --------------------------------------------------- build from a report
    def build_from_report(self, file_path: str, company_name: str, *,
                          buyer: str = "", code_name: str = "") -> Deal:
        """Build a diligence engagement around a user-supplied company report
        (any PDF/DOCX/TXT/MD/CSV). Diligence will run over the document plus live
        web search and sanctions/registry screening on the named company."""
        name = (company_name or Path(file_path).stem).strip()
        deal_id = (slug(name) or "deal") + "-" + new_id("r").split("_")[1][:6]
        deal = Deal(
            id=deal_id,
            code_name=code_name or f"Project {name.split()[0].title()}",
            target_name=name,
            description=(f"Diligence on {name} from a user-supplied report "
                         f"({Path(file_path).name}), enriched with live web search and "
                         "sanctions/registry screening."),
            rationale="Buy-side diligence on a user-provided company report.",
            parties={"buyer": buyer or "Illustrative Acquirer", "advisor": "PRAETOR Diligence",
                     "target": name},
            seed_entities=[{"name": name, "role": "target"}],
            known_structure={"upload_path": str(file_path)},
            source_kind="report",
        )
        self._resolve_geo(deal, name=name)
        self.lake.save_deal(deal)
        return deal

    # ----------------------------------------- build from a globe selection
    def build_from_gleif(self, name: str, *, lei: str = "", city: str = "",
                         country: str = "", buyer: str = "") -> Deal:
        """Build a diligence engagement for any company picked on the world globe.
        With no filings or report, diligence runs on live web search + sanctions /
        registry screening of the named entity."""
        name = (name or "").strip()
        deal_id = (slug(name) or "deal") + "-" + new_id("g").split("_")[1][:6]
        deal = Deal(
            id=deal_id, code_name=f"Project {name.split()[0].title() if name else 'Target'}",
            target_name=name, jurisdiction=country or "",
            description=(f"Diligence on {name} — selected from the global company map. "
                         "Assessed via live web search and sanctions / registry screening "
                         "(no data room provided)."),
            rationale="Screening-led diligence on a globally-listed entity.",
            parties={"buyer": buyer or "Illustrative Acquirer", "advisor": "PRAETOR Diligence",
                     "target": name},
            seed_entities=[{"name": name, "role": "target"}],
            known_structure={"lei": lei} if lei else {},
            source_kind="gleif", lei=lei,
        )
        self._resolve_geo(deal, name=name, city=city, country=country)
        self.lake.save_deal(deal)
        return deal

    def seed_target(self, deal: Deal, graph: DealGraph) -> None:
        """Seed just the target entity for a document-less (globe) engagement."""
        target = Entity(type=EntityType.LEGAL_ENTITY, name=deal.target_name,
                        jurisdiction=deal.hq_country or None,
                        identifiers={"lei": deal.lei} if deal.lei else {},
                        attributes={"role": "target", "source": "gleif"})
        self.lake.save_entity(deal.id, target)
        graph.add_entity(target)

    def ingest_report(self, deal: Deal, graph: DealGraph, index: HybridIndex,
                      *, audit=None) -> dict:
        """Parse the uploaded report into bronze (kind='report' so every doc-agent
        reads it), seed the target entity, and index every chunk."""
        path = Path((deal.known_structure or {}).get("upload_path", ""))
        target = Entity(type=EntityType.LEGAL_ENTITY, name=deal.target_name,
                        jurisdiction=deal.hq_country or None,
                        attributes={"role": "target", "source": "report"})
        self.lake.save_entity(deal.id, target)
        graph.add_entity(target)
        if not path.exists():
            return {"documents": 0, "chunks": 0, "note": f"upload not found: {path}"}

        parsed = parse_file(path)
        text = parsed.get("text", "")
        if not text.strip() or text.startswith("[pdf parse failed") or text.startswith("[unpar"):
            return {"documents": 0, "chunks": 0, "note": "could not extract text from report"}

        detected = classify(Path(path.name), text)
        title = f"Company report · {path.name}"
        doc_id = self._doc(deal, "upload", "report", title, text, "",
                           meta={"filename": path.name, "detected_kind": detected,
                                 "bytes": parsed.get("meta", {}).get("bytes", 0)})
        chunks = self._chunks(doc_id, "report", title, "", text)
        self.lake.add_chunks(deal.id, chunks)
        index.add(chunks)
        if audit:
            audit("ingest", doc_id, {"kind": "report", "title": title,
                                     "detected": detected, "chunks": len(chunks)})
        return {"documents": 1, "chunks": len(chunks), "by_kind": {"report": 1},
                "detected_kind": detected, "entities": graph.g.number_of_nodes()}

    # ----------------------------------------------------------- geo
    def _resolve_geo(self, deal: Deal, *, name: str, city: str = "",
                     country: str = "", region: str = "") -> None:
        """Resolve the target's HQ to a city/country and lat/lng for the globe.
        Uses explicit address when known (EDGAR, incl. US state), else GLEIF;
        geocodes via GeoNames."""
        # best-effort GLEIF identity (also gives LEI + HQ address for non-EDGAR deals)
        try:
            hits = GleifSource(lake=self.lake).search(name, limit=1)
        except Exception:
            hits = []
        if hits:
            deal.lei = hits[0].get("lei", "") or deal.lei
            if not city:
                city = hits[0].get("hq_city", "")
            if not country:
                country = hits[0].get("hq_country", "")
        deal.hq_city = city or deal.hq_city
        deal.hq_country = country or deal.hq_country
        loc = geocode(deal.hq_city, deal.hq_country, region=region)
        if loc:
            deal.hq_lat, deal.hq_lng = loc["lat"], loc["lng"]

    # --------------------------------------------------------------- ingest
    def ingest(self, deal: Deal, graph: DealGraph, index: HybridIndex,
               *, audit=None) -> dict:
        """Pull the issuer's filings into bronze + silver, seed the graph, and
        index every chunk. Returns ingestion stats."""
        cik = deal.known_structure.get("cik", "")
        if not cik:
            return {"documents": 0, "note": "deal is not EDGAR-backed"}

        # the target node (canonical, with the LEI slot ready for INTEGRITAS)
        target = Entity(type=EntityType.LEGAL_ENTITY, name=deal.target_name,
                        jurisdiction=deal.jurisdiction or None,
                        attributes={"role": "target", "cik": cik,
                                    "ticker": deal.known_structure.get("ticker", "")})
        self.lake.save_entity(deal.id, target)
        graph.add_entity(target)

        by_kind: dict[str, int] = {}
        all_chunks: list[dict] = []
        doc_count = 0

        # ---- the 10-K, segmented into item-level "documents" --------------
        tenks = self.edgar.latest_filings(cik, ["10-K"], limit_each=1)
        if tenks:
            f = tenks[0]
            url = _ARCHIVE.format(cik=int(cik), acc=f["accession_nodash"],
                                  fn=f["primary_doc"])
            text = self.edgar.document_text(cik, f["accession_nodash"], f["primary_doc"])
            items = split_10k_items(text)
            for item, (label, kind) in TENK_ITEMS.items():
                body = items.get(item, "")
                if len(body) < 200:
                    continue
                title = f"FY 10-K · Item {item}. {label}"
                doc_id = self._doc(deal, "edgar", kind, title, body, url,
                                   meta={"form": "10-K", "item": item,
                                         "filing_date": f["filing_date"], "cik": cik})
                by_kind[kind] = by_kind.get(kind, 0) + 1
                doc_count += 1
                all_chunks += self._chunks(doc_id, kind, title, url, body)
                if audit:
                    audit("ingest", doc_id, {"kind": kind, "title": title})
            # whole-10-K fallback if segmentation found nothing usable
            if doc_count == 0 and len(text) > 1000:
                doc_id = self._doc(deal, "edgar", "risk_factors", "FY 10-K (full text)",
                                   text, url, meta={"form": "10-K", "cik": cik})
                doc_count += 1
                all_chunks += self._chunks(doc_id, "risk_factors", "FY 10-K", url, text)

            # executive officers -> graph (real people, screened by INTEGRITAS)
            self._seed_officers(deal, graph, text, url)
            # EX-21 subsidiaries + EX-10 contracts from the same filing's exhibits
            self._ingest_exhibits(deal, graph, index, cik, f, by_kind, all_chunks, audit)

        # ---- the DEF 14A proxy (governance / comp / change-of-control) -----
        proxies = self.edgar.latest_filings(cik, ["DEF 14A"], limit_each=1)
        if proxies:
            p = proxies[0]
            url = _ARCHIVE.format(cik=int(cik), acc=p["accession_nodash"],
                                  fn=p["primary_doc"])
            ptext = self.edgar.document_text(cik, p["accession_nodash"], p["primary_doc"])
            if len(ptext) > 1000:
                doc_id = self._doc(deal, "edgar", "proxy",
                                   "DEF 14A · Proxy Statement (governance & compensation)",
                                   ptext, url,
                                   meta={"form": "DEF 14A", "filing_date": p["filing_date"],
                                         "cik": cik})
                by_kind["proxy"] = by_kind.get("proxy", 0) + 1
                doc_count += 1
                all_chunks += self._chunks(doc_id, "proxy",
                                           "DEF 14A Proxy Statement", url, ptext)
                if audit:
                    audit("ingest", doc_id, {"kind": "proxy", "title": "DEF 14A"})

        if all_chunks:
            self.lake.add_chunks(deal.id, all_chunks)
            index.add(all_chunks)

        return {"documents": doc_count, "chunks": len(all_chunks),
                "by_kind": by_kind, "cik": cik,
                "entities": graph.g.number_of_nodes()}

    # ----------------------------------------------------------- exhibits
    def _ingest_exhibits(self, deal, graph, index, cik, filing, by_kind,
                         all_chunks, audit) -> None:
        try:
            exhibits = self.edgar.exhibits(cik, filing["accession"])
        except Exception:
            exhibits = []
        for ex in exhibits:
            typ, fn = ex.get("type", ""), ex.get("filename", "")
            if not fn:
                continue
            url = _ARCHIVE.format(cik=int(cik), acc=filing["accession_nodash"], fn=fn)
            if re.match(r"EX-21(\.|$)", typ):
                text = self.edgar.document_text(cik, filing["accession_nodash"], fn)
                subs = parse_ex21_subsidiaries(text)
                self._seed_subsidiaries(deal, graph, subs, url)
                if text.strip():
                    doc_id = self._doc(deal, "edgar", "other",
                                       "EX-21 · Subsidiaries of the Registrant",
                                       text, url, meta={"type": typ, "cik": cik})
                    by_kind["other"] = by_kind.get("other", 0) + 1
                    if audit:
                        audit("ingest", doc_id, {"kind": "subsidiaries", "count": len(subs)})
            # EX-10 / EX-10.x material contracts — but NOT EX-101.* (XBRL taxonomy)
            elif re.match(r"EX-10(\.\d|$)", typ):
                text = self.edgar.document_text(cik, filing["accession_nodash"], fn)
                if len(text) < 400:
                    continue
                title = f"{typ} · Material Contract"
                doc_id = self._doc(deal, "edgar", "contract", title, text, url,
                                   meta={"type": typ, "filename": fn, "cik": cik})
                by_kind["contract"] = by_kind.get("contract", 0) + 1
                all_chunks += self._chunks(doc_id, "contract", title, url, text)
                # a Contract node for LEX / the knowledge graph
                cent = Entity(type=EntityType.CONTRACT, name=title,
                              attributes={"kind": "contract", "document_id": doc_id,
                                          "filename": fn},
                              source_refs=[SourceRef(
                                  source_type=SourceType.DOCUMENT, source_id=doc_id,
                                  title=title, locator=fn, url=url)])
                self.lake.save_entity(deal.id, cent)
                graph.add_entity(cent)
                if audit:
                    audit("ingest", doc_id, {"kind": "contract", "title": title})

    # ----------------------------------------------------------- graph seed
    def _seed_subsidiaries(self, deal, graph, subs: list[dict], url: str) -> None:
        target_id = graph.find_by_name(deal.target_name)
        ref = SourceRef(source_type=SourceType.DOCUMENT,
                        title="EX-21 Subsidiaries of the Registrant",
                        locator="EX-21", url=url,
                        snippet="Wholly-owned/controlled subsidiary per EX-21 exhibit")
        for s in subs:
            if graph.find_by_name(s["name"]) is not None:
                continue
            ent = Entity(type=EntityType.LEGAL_ENTITY, name=s["name"],
                         jurisdiction=s.get("jurisdiction") or None,
                         attributes={"role": "subsidiary"}, source_refs=[ref])
            self.lake.save_entity(deal.id, ent)
            graph.add_entity(ent)
            if target_id:
                rl = Relationship(src=target_id, dst=ent.id, type="OWNS",
                                  attributes={"pct": None, "note": "subsidiary (EX-21)"},
                                  source_refs=[ref])
                self.lake.save_relationship(deal.id, rl)
                graph.add_relationship(rl)

    def _seed_officers(self, deal, graph, tenk_text: str, url: str) -> None:
        block = _EXEC_OFFICER_HDR.search(tenk_text or "")
        if not block:
            return
        target_id = graph.find_by_name(deal.target_name)
        ref = SourceRef(source_type=SourceType.DOCUMENT,
                        title="10-K · Information about Executive Officers",
                        locator="Part I", url=url)
        seen: set[str] = set()
        for m in _OFFICER_ROW.finditer(block.group(1)):
            name = re.sub(r"\s+", " ", m.group(1)).strip()
            age = int(m.group(2))
            title = re.sub(r"\s+", " ", m.group(3)).strip(" ,")
            # reject TOC rows / page numbers: real officers have a real title and
            # a plausible age, not "Risk Factors 23 Legal Proceedings"
            if not _EXEC_TITLE.search(title) or not (30 <= age <= 85):
                continue
            if name.lower() in seen or len(name.split()) < 2:
                continue
            seen.add(name.lower())
            if graph.find_by_name(name) is not None:
                continue
            ent = Entity(type=EntityType.PERSON, name=name,
                         attributes={"role": "executive officer", "title": title},
                         source_refs=[ref])
            self.lake.save_entity(deal.id, ent)
            graph.add_entity(ent)
            if target_id:
                rl = Relationship(src=ent.id, dst=target_id, type="DIRECTOR_OF",
                                  attributes={"title": title}, source_refs=[ref])
                self.lake.save_relationship(deal.id, rl)
                graph.add_relationship(rl)
            if len(seen) >= 12:
                break

    # ----------------------------------------------------------- helpers
    def _doc(self, deal, source, kind, title, text, url, *, meta=None) -> str:
        doc_id = "doc_" + hashlib.sha1(f"{deal.id}:{title}".encode()).hexdigest()[:10]
        sha = hashlib.sha1(text.encode()).hexdigest()[:12]
        self.lake.put_document(id=doc_id, deal_id=deal.id, source=source, kind=kind,
                               title=title, raw_text=text, url=url,
                               meta=meta or {}, sha=sha)
        return doc_id

    def _chunks(self, doc_id, kind, title, url, text) -> list[dict]:
        return [{"id": f"{doc_id}_{i}", "document_id": doc_id, "ordinal": i,
                 "text": c, "meta": {"kind": kind, "title": title, "url": url}}
                for i, c in enumerate(_chunk(text))]
