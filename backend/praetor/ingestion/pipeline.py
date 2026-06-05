"""The ingestion pipeline: VDR folder -> bronze documents -> silver chunks +
hybrid index -> entity extraction into the deal knowledge graph."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional

from ..config import REPO_ROOT
from ..models import Deal, Entity, EntityType, Relationship, SourceRef, SourceType, new_id
from .classifier import classify
from .parser import parse_file

_SKIP = {".ds_store", ".gitkeep"}
_LITIGATION_RE = re.compile(r"(litigation|lawsuit|claim|dispute|proceeding|v\.)", re.I)
_CHUNK_CHARS = 900


def _chunk(text: str, size: int = _CHUNK_CHARS) -> list[str]:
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


def ingest_dataroom(lake, deal: Deal, index, graph, audit=None) -> dict:
    """Walk the deal's data room, populate bronze/silver, index chunks, and
    extract entities/relationships into the graph. Returns ingestion stats."""
    room = deal.dataroom_path or ""
    base = Path(room)
    if not base.is_absolute():
        base = REPO_ROOT / room
    if not base.exists():
        return {"documents": 0, "chunks": 0, "by_kind": {}, "note": f"no data room at {base}"}

    # known entity names for in-document resolution
    known = {data.get("label", "").lower(): nid for nid, data in graph.g.nodes(data=True)
             if data.get("label")}

    by_kind: dict[str, int] = {}
    total_chunks = 0
    doc_count = 0
    all_chunks: list[dict] = []

    for path in sorted(base.rglob("*")):
        if not path.is_file() or path.name.lower() in _SKIP:
            continue
        parsed = parse_file(path)
        text = parsed["text"]
        if not text.strip():
            continue
        rel = str(path.relative_to(base))
        kind = classify(path.relative_to(base), text)
        doc_id = "doc_" + hashlib.sha1(rel.encode()).hexdigest()[:10]
        sha = hashlib.sha1(text.encode()).hexdigest()[:12]
        title = path.stem.replace("_", " ").title()

        lake.put_document(id=doc_id, deal_id=deal.id, source="vdr", kind=kind,
                          title=title, raw_text=text, path=rel, meta=parsed["meta"], sha=sha)
        by_kind[kind] = by_kind.get(kind, 0) + 1
        doc_count += 1

        chunks = _chunk(text)
        for i, c in enumerate(chunks):
            all_chunks.append({"id": f"{doc_id}_{i}", "document_id": doc_id,
                               "ordinal": i, "text": c,
                               "meta": {"kind": kind, "title": title, "path": rel}})
        total_chunks += len(chunks)

        _extract_entities(lake, deal, graph, doc_id, title, kind, text, known, rel)
        if audit:
            audit("ingest", doc_id, {"kind": kind, "title": title, "chunks": len(chunks)})

    if all_chunks:
        lake.add_chunks(deal.id, all_chunks)
        index.add(all_chunks)

    return {"documents": doc_count, "chunks": total_chunks, "by_kind": by_kind,
            "dataroom": str(base)}


def _extract_entities(lake, deal, graph, doc_id, title, kind, text, known, rel) -> None:
    """Lightweight, deterministic entity extraction with provenance."""
    low = text.lower()
    ref = SourceRef(source_type=SourceType.DOCUMENT, source_id=doc_id, title=title,
                    locator=rel)
    target_id = graph.find_by_name(deal.target_name)

    if kind == "contract":
        # one Contract node per contract; PARTY_TO edges to any known entity in the text
        cent = Entity(type=EntityType.CONTRACT, name=title,
                      attributes={"kind": "contract", "document_id": doc_id}, source_refs=[ref])
        lake.save_entity(deal.id, cent)
        graph.add_entity(cent)
        for name_l, nid in known.items():
            if name_l and name_l in low and graph.node(nid).get("etype") != EntityType.CONTRACT.value:
                rl = Relationship(src=cent.id, dst=nid, type="PARTY_TO", source_refs=[ref])
                lake.save_relationship(deal.id, rl)
                graph.add_relationship(rl)

    if kind == "board_minutes" and _LITIGATION_RE.search(text):
        snippet = _first_match_context(text, _LITIGATION_RE)
        lit = Entity(type=EntityType.LITIGATION, name=f"Litigation noted in {title}",
                     attributes={"document_id": doc_id, "snippet": snippet[:200]},
                     source_refs=[ref])
        lake.save_entity(deal.id, lit)
        graph.add_entity(lit)
        if target_id:
            rl = Relationship(src=lit.id, dst=target_id, type="SUBJECT_OF", source_refs=[ref])
            lake.save_relationship(deal.id, rl)
            graph.add_relationship(rl)


def _first_match_context(text: str, rx, window: int = 160) -> str:
    m = rx.search(text)
    if not m:
        return ""
    start = max(0, m.start() - window // 2)
    return text[start:start + window].replace("\n", " ").strip()
