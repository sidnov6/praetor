"""Core domain model for PRAETOR.

Everything an agent emits is a `Finding`, and no `Finding` is valid without at
least one `SourceRef`. That single invariant is the backbone of the system's
two headline properties: provenance on every claim, and traceability from the
final verdict all the way back to a document page / clause / API record.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


# --------------------------------------------------------------------------- #
# enums
# --------------------------------------------------------------------------- #
class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}[self.value]

    @classmethod
    def coerce(cls, value: Any) -> "Severity":
        if isinstance(value, Severity):
            return value
        s = str(value).strip().lower()
        aliases = {
            "informational": "info", "minor": "low", "moderate": "medium",
            "major": "high", "severe": "critical", "blocker": "critical",
            "": "info", "none": "info",
        }
        s = aliases.get(s, s)
        try:
            return cls(s)
        except ValueError:
            return cls.MEDIUM


class Workstream(str, Enum):
    INTEGRITAS = "INTEGRITAS"   # integrity & background
    FISCUS = "FISCUS"           # financial / quality of earnings
    LEX = "LEX"                 # legal & contracts
    AGORA = "AGORA"             # commercial
    CENSUS = "CENSUS"           # tax
    PEOPLE = "PEOPLE"           # HR
    CYBER = "CYBER"             # IT / tech / privacy
    ESG = "ESG"                 # environmental, social, governance
    PULSE = "PULSE"             # live web-search current-standing factor
    SYNTHESIS = "SYNTHESIS"     # cross-workstream synthesis layer

    @property
    def title(self) -> str:
        return {
            "INTEGRITAS": "Integrity & Background",
            "FISCUS": "Financial (Quality of Earnings)",
            "LEX": "Legal & Contracts",
            "AGORA": "Commercial",
            "CENSUS": "Tax",
            "PEOPLE": "Human Resources",
            "CYBER": "IT / Technology / Privacy",
            "ESG": "Environmental, Social & Governance",
            "PULSE": "Live Web Pulse (current standing)",
            "SYNTHESIS": "Synthesis & Adjudication",
        }[self.value]


class EntityType(str, Enum):
    LEGAL_ENTITY = "LegalEntity"
    PERSON = "Person"
    CONTRACT = "Contract"
    COUNTERPARTY = "Counterparty"
    LITIGATION = "Litigation"


class SourceType(str, Enum):
    DOCUMENT = "document"        # a data-room document
    EXTERNAL_API = "external_api"
    REGISTRY = "registry"        # company / beneficial-ownership registry
    SANCTIONS_LIST = "sanctions_list"
    NEWS = "news"
    DERIVED = "derived"          # synthesised from other findings (carries parent refs)


class FindingStatus(str, Enum):
    OPEN = "open"
    ESCALATED = "escalated"      # tripped a human gate
    ACCEPTED = "accepted"        # human signed off
    DISMISSED = "dismissed"
    MITIGATED = "mitigated"


class Recommendation(str, Enum):
    GO = "GO"
    NO_GO = "NO_GO"
    CONDITIONAL = "CONDITIONAL"


# --------------------------------------------------------------------------- #
# provenance
# --------------------------------------------------------------------------- #
class SourceRef(BaseModel):
    """A pointer back to where a claim originated. The anti-hallucination unit."""
    source_type: SourceType = SourceType.DOCUMENT
    source_id: str = ""                      # document id / dataset name / api id
    title: str = ""                          # human label
    locator: str = ""                        # "p.14" / "clause 8.2" / record id
    url: Optional[str] = None
    snippet: str = ""                        # verbatim supporting text
    retrieved_at: datetime = Field(default_factory=_now)

    def short(self) -> str:
        bits = [b for b in (self.title, self.locator) if b]
        return " · ".join(bits) or self.source_id or self.source_type.value


# --------------------------------------------------------------------------- #
# entities & relationships (feed the knowledge graph)
# --------------------------------------------------------------------------- #
class Entity(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ent"))
    type: EntityType
    name: str
    canonical_name: str = ""
    jurisdiction: Optional[str] = None
    identifiers: dict[str, str] = Field(default_factory=dict)   # {"lei": "...", "ch": "..."}
    aliases: list[str] = Field(default_factory=list)
    attributes: dict[str, Any] = Field(default_factory=dict)
    source_refs: list[SourceRef] = Field(default_factory=list)

    @field_validator("canonical_name", mode="before")
    @classmethod
    def _default_canonical(cls, v, info):
        return v or (info.data.get("name") or "")


class Relationship(BaseModel):
    id: str = Field(default_factory=lambda: new_id("rel"))
    src: str                                  # entity id
    dst: str                                  # entity id
    type: str                                 # OWNS / DIRECTOR_OF / PARTY_TO / SUBJECT_OF ...
    attributes: dict[str, Any] = Field(default_factory=dict)   # e.g. {"pct": 51.0}
    source_refs: list[SourceRef] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# findings (the atom of diligence)
# --------------------------------------------------------------------------- #
class Finding(BaseModel):
    id: str = Field(default_factory=lambda: new_id("fnd"))
    deal_id: str = ""
    workstream: Workstream
    claim: str                                # the headline assertion
    detail: str = ""                          # supporting reasoning
    severity: Severity = Severity.MEDIUM
    confidence: float = 0.6                   # 0..1
    source_refs: list[SourceRef] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)          # entity ids referenced
    tags: list[str] = Field(default_factory=list)
    deal_impact: str = ""                     # the "so what" (PPA, escrow, indemnity, CP ...)
    status: FindingStatus = FindingStatus.OPEN
    links: list[str] = Field(default_factory=list)             # cross-referenced finding ids
    created_by: str = ""                      # agent name
    created_at: datetime = Field(default_factory=_now)

    @field_validator("severity", mode="before")
    @classmethod
    def _coerce_sev(cls, v):
        return Severity.coerce(v)

    @field_validator("confidence", mode="before")
    @classmethod
    def _clamp_conf(cls, v):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 0.5
        return max(0.0, min(1.0, f))

    @property
    def confidence_band(self) -> str:
        c = self.confidence
        return "high" if c >= 0.75 else "medium" if c >= 0.5 else "low"

    @property
    def well_sourced(self) -> bool:
        return any((r.snippet or r.locator or r.url or r.source_id) for r in self.source_refs)

    @property
    def priority(self) -> float:
        """Deal-impact ranking key: severity weighted by confidence."""
        return self.severity.rank + self.confidence


# --------------------------------------------------------------------------- #
# workstream + deal level
# --------------------------------------------------------------------------- #
class WorkstreamResult(BaseModel):
    workstream: Workstream
    summary: str = ""
    narrative: str = ""                       # the agent lead's reasoning memo
    findings: list[Finding] = Field(default_factory=list)
    status: str = "complete"                  # complete | partial | error | skipped
    error: Optional[str] = None
    started_at: datetime = Field(default_factory=_now)
    finished_at: Optional[datetime] = None

    @property
    def max_severity(self) -> Severity:
        if not self.findings:
            return Severity.INFO
        return max((f.severity for f in self.findings), key=lambda s: s.rank)


class Deal(BaseModel):
    id: str
    code_name: str                            # e.g. "Project Helios"
    target_name: str
    jurisdiction: str = ""
    sector: str = ""
    description: str = ""
    rationale: str = ""                       # buyer's deal thesis
    parties: dict[str, str] = Field(default_factory=dict)      # {"buyer": "...", "advisor": "..."}
    source_kind: str = "edgar"                # edgar | report | gleif — how the deal was built
    # headquarters geo, for the world globe (resolved via GLEIF/EDGAR + GeoNames)
    hq_city: str = ""
    hq_country: str = ""                       # ISO-2 where available
    hq_lat: Optional[float] = None
    hq_lng: Optional[float] = None
    lei: str = ""
    dataroom_path: Optional[str] = None
    seed_entities: list[dict[str, Any]] = Field(default_factory=list)  # known directors/owners to screen
    # Pre-known relational structure used to seed the deal knowledge graph:
    #   entities:      [{name, type, jurisdiction, attributes}]
    #   ownership:     [{owner, owned, pct}]
    #   directorships: [{person, company}]
    #   counterparties:[{name, relationship}]
    known_structure: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# verdict (TRIBUNAL output)
# --------------------------------------------------------------------------- #
class ValuationImpact(BaseModel):
    finding_id: str
    mechanism: str                            # "purchase price adjustment" / "escrow" / "indemnity" ...
    description: str
    quantum: str = ""                         # "€2-4m" / "10% holdback" / "n/a"
    severity: Severity = Severity.MEDIUM


class Verdict(BaseModel):
    deal_id: str
    recommendation: Recommendation
    headline: str
    confidence: float = 0.6
    rationale: list[str] = Field(default_factory=list)
    deal_breakers: list[str] = Field(default_factory=list)
    conditions_precedent: list[str] = Field(default_factory=list)
    protections: list[str] = Field(default_factory=list)        # reps, warranties, indemnities, escrow
    open_items: list[str] = Field(default_factory=list)
    valuation_impacts: list[ValuationImpact] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_now)


# --------------------------------------------------------------------------- #
# audit
# --------------------------------------------------------------------------- #
class AuditEvent(BaseModel):
    id: str = Field(default_factory=lambda: new_id("evt"))
    deal_id: str = ""
    ts: datetime = Field(default_factory=_now)
    actor: str = ""                           # PRAETOR / agent name / human
    action: str = ""                          # plan | dispatch | finding | gate | sign-off ...
    target: str = ""
    detail: dict[str, Any] = Field(default_factory=dict)


class HumanGate(BaseModel):
    id: str = Field(default_factory=lambda: new_id("gate"))
    deal_id: str = ""
    reason: str = ""
    finding_ids: list[str] = Field(default_factory=list)
    severity: Severity = Severity.HIGH
    status: str = "pending"                   # pending | approved | rejected
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None
    note: str = ""
