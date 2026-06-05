"""Medallion lakehouse on SQLite.

  bronze — raw, immutable, timestamped: VDR documents + raw external pulls.
  silver — parsed / normalized / entity-resolved records, chunks, relationships.
  gold   — the issues register, workstream results, verdict, audit, gates.

In production this maps onto Delta Lake (bronze/silver/gold tables) on
Databricks. SQLite gives the identical logical model with zero infrastructure.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

from ..config import get_config
from ..models import (
    AuditEvent, Deal, Entity, Finding, HumanGate, Relationship, Verdict,
    WorkstreamResult, Workstream,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS deals (
    id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bronze_documents (
    id TEXT PRIMARY KEY, deal_id TEXT, source TEXT, kind TEXT, title TEXT,
    path TEXT, url TEXT, raw_text TEXT, meta TEXT, sha TEXT,
    ingested_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bronze_external (
    id TEXT PRIMARY KEY, deal_id TEXT, source_name TEXT, query TEXT,
    payload TEXT, retrieved_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS silver_entities (
    id TEXT PRIMARY KEY, deal_id TEXT, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS silver_relationships (
    id TEXT PRIMARY KEY, deal_id TEXT, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS silver_chunks (
    id TEXT PRIMARY KEY, deal_id TEXT, document_id TEXT, ordinal INTEGER,
    text TEXT, meta TEXT
);
CREATE TABLE IF NOT EXISTS gold_findings (
    id TEXT PRIMARY KEY, deal_id TEXT, workstream TEXT, payload TEXT NOT NULL,
    severity_rank INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS gold_workstreams (
    deal_id TEXT, workstream TEXT, payload TEXT NOT NULL,
    PRIMARY KEY (deal_id, workstream)
);
CREATE TABLE IF NOT EXISTS gold_verdict (
    deal_id TEXT PRIMARY KEY, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY, deal_id TEXT, ts TEXT, actor TEXT, action TEXT,
    target TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS human_gates (
    id TEXT PRIMARY KEY, deal_id TEXT, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_findings_deal ON gold_findings(deal_id);
CREATE INDEX IF NOT EXISTS ix_chunks_deal ON silver_chunks(deal_id);
CREATE INDEX IF NOT EXISTS ix_docs_deal ON bronze_documents(deal_id);
CREATE INDEX IF NOT EXISTS ix_audit_deal ON audit_events(deal_id);
"""


def _dump(model) -> str:
    return json.dumps(model.model_dump(mode="json"))


class Lakehouse:
    def __init__(self, db_path: Optional[Path] = None):
        cfg = get_config()
        self.cfg = cfg
        self.db_path = db_path or cfg.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # ---------------------------------------------------------------- low-level
    def _exec(self, sql: str, params: Iterable[Any] = ()) -> None:
        with self._lock:
            self._conn.execute(sql, tuple(params))
            self._conn.commit()

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, tuple(params)).fetchall())

    # ---------------------------------------------------------------- deals
    def save_deal(self, deal: Deal) -> None:
        self._exec("INSERT OR REPLACE INTO deals(id, payload) VALUES (?,?)",
                   (deal.id, _dump(deal)))

    def get_deal(self, deal_id: str) -> Optional[Deal]:
        rows = self._query("SELECT payload FROM deals WHERE id=?", (deal_id,))
        return Deal.model_validate_json(rows[0]["payload"]) if rows else None

    def list_deals(self) -> list[Deal]:
        return [Deal.model_validate_json(r["payload"])
                for r in self._query("SELECT payload FROM deals ORDER BY created_at")]

    # ---------------------------------------------------------------- bronze
    def put_document(self, *, id: str, deal_id: str, source: str, kind: str,
                     title: str, raw_text: str, path: str = "", url: str = "",
                     meta: Optional[dict] = None, sha: str = "") -> None:
        self._exec(
            "INSERT OR REPLACE INTO bronze_documents"
            "(id, deal_id, source, kind, title, path, url, raw_text, meta, sha)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (id, deal_id, source, kind, title, path, url, raw_text,
             json.dumps(meta or {}), sha),
        )

    def get_document(self, doc_id: str) -> Optional[dict]:
        rows = self._query("SELECT * FROM bronze_documents WHERE id=?", (doc_id,))
        if not rows:
            return None
        d = dict(rows[0])
        d["meta"] = json.loads(d.get("meta") or "{}")
        return d

    def list_documents(self, deal_id: str) -> list[dict]:
        out = []
        for r in self._query("SELECT * FROM bronze_documents WHERE deal_id=? ORDER BY kind, title",
                             (deal_id,)):
            d = dict(r)
            d["meta"] = json.loads(d.get("meta") or "{}")
            out.append(d)
        return out

    def put_external(self, *, id: str, deal_id: str, source_name: str,
                     query: str, payload: Any) -> None:
        self._exec(
            "INSERT OR REPLACE INTO bronze_external(id, deal_id, source_name, query, payload)"
            " VALUES (?,?,?,?,?)",
            (id, deal_id, source_name, query, json.dumps(payload)),
        )

    # ---------------------------------------------------------------- silver
    def save_entity(self, deal_id: str, entity: Entity) -> None:
        self._exec("INSERT OR REPLACE INTO silver_entities(id, deal_id, payload) VALUES (?,?,?)",
                   (entity.id, deal_id, _dump(entity)))

    def list_entities(self, deal_id: str) -> list[Entity]:
        return [Entity.model_validate_json(r["payload"])
                for r in self._query("SELECT payload FROM silver_entities WHERE deal_id=?", (deal_id,))]

    def save_relationship(self, deal_id: str, rel: Relationship) -> None:
        self._exec("INSERT OR REPLACE INTO silver_relationships(id, deal_id, payload) VALUES (?,?,?)",
                   (rel.id, deal_id, _dump(rel)))

    def list_relationships(self, deal_id: str) -> list[Relationship]:
        return [Relationship.model_validate_json(r["payload"])
                for r in self._query("SELECT payload FROM silver_relationships WHERE deal_id=?", (deal_id,))]

    def add_chunks(self, deal_id: str, chunks: list[dict]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO silver_chunks(id, deal_id, document_id, ordinal, text, meta)"
                " VALUES (?,?,?,?,?,?)",
                [(c["id"], deal_id, c.get("document_id", ""), c.get("ordinal", 0),
                  c["text"], json.dumps(c.get("meta", {}))) for c in chunks],
            )
            self._conn.commit()

    def list_chunks(self, deal_id: str) -> list[dict]:
        out = []
        for r in self._query("SELECT * FROM silver_chunks WHERE deal_id=? ORDER BY document_id, ordinal",
                             (deal_id,)):
            d = dict(r)
            d["meta"] = json.loads(d.get("meta") or "{}")
            out.append(d)
        return out

    # ---------------------------------------------------------------- gold
    def save_finding(self, finding: Finding) -> None:
        self._exec(
            "INSERT OR REPLACE INTO gold_findings"
            "(id, deal_id, workstream, payload, severity_rank, created_at) VALUES (?,?,?,?,?,?)",
            (finding.id, finding.deal_id, finding.workstream.value, _dump(finding),
             finding.severity.rank, finding.created_at.isoformat()),
        )

    def save_findings(self, findings: list[Finding]) -> None:
        for f in findings:
            self.save_finding(f)

    def list_findings(self, deal_id: str, workstream: Optional[Workstream] = None) -> list[Finding]:
        if workstream:
            rows = self._query(
                "SELECT payload FROM gold_findings WHERE deal_id=? AND workstream=?"
                " ORDER BY severity_rank DESC", (deal_id, workstream.value))
        else:
            rows = self._query(
                "SELECT payload FROM gold_findings WHERE deal_id=? ORDER BY severity_rank DESC",
                (deal_id,))
        return [Finding.model_validate_json(r["payload"]) for r in rows]

    def save_workstream_result(self, deal_id: str, result: WorkstreamResult) -> None:
        self._exec(
            "INSERT OR REPLACE INTO gold_workstreams(deal_id, workstream, payload) VALUES (?,?,?)",
            (deal_id, result.workstream.value, _dump(result)))
        self.save_findings(result.findings)

    def get_workstream_result(self, deal_id: str, workstream: Workstream) -> Optional[WorkstreamResult]:
        rows = self._query("SELECT payload FROM gold_workstreams WHERE deal_id=? AND workstream=?",
                           (deal_id, workstream.value))
        return WorkstreamResult.model_validate_json(rows[0]["payload"]) if rows else None

    def list_workstream_results(self, deal_id: str) -> list[WorkstreamResult]:
        return [WorkstreamResult.model_validate_json(r["payload"])
                for r in self._query("SELECT payload FROM gold_workstreams WHERE deal_id=?", (deal_id,))]

    def save_verdict(self, verdict: Verdict) -> None:
        self._exec("INSERT OR REPLACE INTO gold_verdict(deal_id, payload) VALUES (?,?)",
                   (verdict.deal_id, _dump(verdict)))

    def get_verdict(self, deal_id: str) -> Optional[Verdict]:
        rows = self._query("SELECT payload FROM gold_verdict WHERE deal_id=?", (deal_id,))
        return Verdict.model_validate_json(rows[0]["payload"]) if rows else None

    # ---------------------------------------------------------------- audit / gates
    def log_audit(self, event: AuditEvent) -> None:
        self._exec(
            "INSERT OR REPLACE INTO audit_events(id, deal_id, ts, actor, action, target, payload)"
            " VALUES (?,?,?,?,?,?,?)",
            (event.id, event.deal_id, event.ts.isoformat(), event.actor, event.action,
             event.target, json.dumps(event.detail)),
        )

    def list_audit(self, deal_id: str) -> list[AuditEvent]:
        rows = self._query("SELECT * FROM audit_events WHERE deal_id=? ORDER BY ts", (deal_id,))
        out = []
        for r in rows:
            out.append(AuditEvent(id=r["id"], deal_id=r["deal_id"], actor=r["actor"],
                                  action=r["action"], target=r["target"],
                                  detail=json.loads(r["payload"] or "{}")))
        return out

    def save_gate(self, gate: HumanGate) -> None:
        self._exec("INSERT OR REPLACE INTO human_gates(id, deal_id, payload) VALUES (?,?,?)",
                   (gate.id, gate.deal_id, _dump(gate)))

    def list_gates(self, deal_id: str) -> list[HumanGate]:
        return [HumanGate.model_validate_json(r["payload"])
                for r in self._query("SELECT payload FROM human_gates WHERE deal_id=?", (deal_id,))]

    def get_gate(self, gate_id: str) -> Optional[HumanGate]:
        rows = self._query("SELECT payload FROM human_gates WHERE id=?", (gate_id,))
        return HumanGate.model_validate_json(rows[0]["payload"]) if rows else None

    # ---------------------------------------------------------------- maintenance
    def reset_deal(self, deal_id: str) -> None:
        """Clear all derived artifacts for a deal (keeps the deal definition)."""
        for tbl in ("bronze_documents", "bronze_external", "silver_entities",
                    "silver_relationships", "silver_chunks", "gold_findings",
                    "gold_workstreams", "audit_events", "human_gates"):
            self._exec(f"DELETE FROM {tbl} WHERE deal_id=?", (deal_id,))
        self._exec("DELETE FROM gold_verdict WHERE deal_id=?", (deal_id,))


_singleton: Optional[Lakehouse] = None


def get_lakehouse() -> Lakehouse:
    global _singleton
    if _singleton is None:
        _singleton = Lakehouse()
    return _singleton
