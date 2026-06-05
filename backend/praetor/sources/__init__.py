"""INTEGRITAS + data-room external adapters — all real, public data.

  SEC EDGAR  — the real data room (10-K, DEF 14A, EX-10 contracts, EX-21 subs, XBRL)
  GLEIF      — legal-entity identity + ownership relationships
  GDELT      — adverse-media mining
  OFAC SDN   — real, keyless sanctions screening (matched locally)
  Companies House / OpenCorporates — optional keyed registry + UBO data

Every adapter degrades gracefully: live HTTP -> on-disk cache -> empty, with all
raw pulls persisted to the bronze layer for provenance and offline replay.
"""
from .edgar import EdgarSource
from .sanctions_lists import SanctionsListSource
from .opensanctions import OpenSanctionsSource
from .gleif import GleifSource
from .gdelt import GdeltSource
from .companies_house import CompaniesHouseSource
from .opencorporates import OpenCorporatesSource

__all__ = [
    "EdgarSource", "SanctionsListSource", "OpenSanctionsSource", "GleifSource",
    "GdeltSource", "CompaniesHouseSource", "OpenCorporatesSource",
]
