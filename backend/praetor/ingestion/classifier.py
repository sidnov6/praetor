"""Document classifier — routes each VDR document to a workstream-relevant kind.

Rule-based on folder + filename + content signals (robust and offline). An LLM
tie-breaker can be layered on for ambiguous documents, but rules carry the demo.
"""
from __future__ import annotations

from pathlib import Path

# canonical document kinds and the keyword signals that route to them
_KEYWORDS = {
    "contract": ["agreement", "contract", "msa", "terms and conditions", "indemnif",
                 "change of control", "this agreement is made", "by and between"],
    "financials": ["income statement", "balance sheet", "ebitda", "revenue", "p&l",
                   "working capital", "cash flow", "deferred revenue"],
    "cap_table": ["cap table", "capitalization", "shareholding", "shares issued", "ownership %"],
    "board_minutes": ["board of directors", "minutes of", "resolved that", "quorum",
                      "board meeting"],
    "employment": ["employment agreement", "severance", "golden parachute", "pension",
                   "salary", "termination of employment", "key employee"],
    "tax": ["tax", "vat", "transfer pricing", "loss carryforward", "nol", "deferred tax"],
    "it_security": ["information security", "penetration test", "infrastructure", "tech stack",
                    "vulnerability", "end-of-life", "mfa", "backup"],
    "privacy": ["gdpr", "data protection", "personal data", "data processing agreement",
                "data subject", "privacy"],
    "esg": ["esg", "environmental", "emissions", "csrd", "lksg", "supply chain due diligence",
            "governance", "sustainability"],
    "commercial": ["market", "tam", "pipeline", "customers", "churn", "retention", "competitor"],
}

# folder name -> kind (highest priority signal)
_FOLDER_KIND = {
    "contracts": "contract", "legal": "contract", "financials": "financials",
    "finance": "financials", "board": "board_minutes", "minutes": "board_minutes",
    "hr": "employment", "people": "employment", "tax": "tax", "it": "it_security",
    "tech": "it_security", "privacy": "privacy", "esg": "esg",
    "commercial": "commercial",
}


def classify(path: Path, text: str) -> str:
    # 1) folder signal
    for part in path.parts:
        k = _FOLDER_KIND.get(part.lower())
        if k:
            # refine it/privacy split by content
            if k == "it_security" and any(w in text.lower() for w in _KEYWORDS["privacy"]):
                if "gdpr" in text.lower() or "personal data" in text.lower():
                    return "privacy"
            if k == "financials" and "cap table" in text.lower():
                return "cap_table"
            return k
    # 2) filename signal
    name = path.stem.lower()
    for kind, words in _KEYWORDS.items():
        if any(w.replace(" ", "_") in name or w.replace(" ", "") in name for w in words[:3]):
            return kind
    # 3) content signal (score by keyword hits) — require a meaningful margin before
    # committing to a content-based kind, else fall back to 'other' (best-effort only)
    low = text.lower()
    scores = {kind: sum(low.count(w) for w in words) for kind, words in _KEYWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] >= 3 else "other"
