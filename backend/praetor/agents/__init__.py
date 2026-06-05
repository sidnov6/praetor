"""Layer 2 — specialist diligence agents.

Each specialist is a small team: a lead that reasons over the workstream and
tool-callers that fetch documents / query external data / run extractions.
Every finding carries {claim, severity, confidence, source_refs[]}.
"""
from .base import AgentContext, DiligenceAgent, ALL_AGENTS, get_agent_classes

__all__ = ["AgentContext", "DiligenceAgent", "ALL_AGENTS", "get_agent_classes"]
