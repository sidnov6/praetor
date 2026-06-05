"""Layer 1 ingestion spine: VDR connector -> classifier -> parser ->
chunk+embed -> entity extraction into the deal knowledge graph."""
from .pipeline import ingest_dataroom
from .classifier import classify
from .parser import parse_file

__all__ = ["ingest_dataroom", "classify", "parse_file"]
