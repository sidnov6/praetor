"""PULSE — Live Web Pulse (current standing).

The other workstreams read filings and registries — a point-in-time, often
months-old view. PULSE asks the live web, right now: is this company healthy
today? It uses Groq's `compound` system (built-in web search) to gather current
news on financial performance, controversies, litigation, leadership and market
sentiment, distils a STRONG / STABLE / WATCH / DISTRESSED rating with a 0–100
score, and cites the sources it found.

It never fabricates: with no Groq key the web search is unavailable, and PULSE
falls back to a GDELT adverse-media baseline and says so plainly.
"""
from __future__ import annotations

import re

from ..models import Severity, SourceRef, SourceType, Workstream, WorkstreamResult
from ..sources import GdeltSource
from .base import DiligenceAgent, register

_RATING_SEV = {
    "DISTRESSED": Severity.HIGH,
    "WATCH": Severity.MEDIUM,
    "STABLE": Severity.LOW,
    "STRONG": Severity.INFO,
}
# tolerate markdown/punctuation the model adds, e.g. "RATING: **WATCH**  SCORE: **68**"
_RATING_RE = re.compile(r"RATING\b[\s:*_\-]*?(STRONG|STABLE|WATCH|DISTRESSED)", re.I)
_SCORE_RE = re.compile(r"SCORE\b[\s:*_\-]*?(\d{1,3})", re.I)


@register
class PulseAgent(DiligenceAgent):
    workstream = Workstream.PULSE
    name = "PULSE"
    mandate = ("Live web pulse: current financial health, recent news, controversies "
               "and market sentiment — is the company in good shape right now?")

    def run(self) -> WorkstreamResult:
        company = self.ctx.deal.target_name
        if self.ctx.llm.web_live:
            return self._web_pulse(company)
        return self._offline_pulse(company)

    # ------------------------------------------------------------ live web
    def _web_pulse(self, company: str) -> WorkstreamResult:
        query = (
            f'Research the CURRENT business health and reputation of "{company}" '
            f"(headquarters {self.ctx.deal.hq_city or ''} {self.ctx.deal.hq_country or ''}). "
            "Using up-to-date web sources, assess: recent financial performance and "
            "guidance; any recent litigation, regulatory action, fraud or controversy; "
            "leadership/board changes; analyst and market sentiment; and the overall "
            "near-term outlook. Cite sources. Then, on the FINAL line, output exactly:\n"
            "RATING: <STRONG|STABLE|WATCH|DISTRESSED> SCORE: <0-100>\n"
            "where 100 = excellent current standing and 0 = severe distress.")
        res = self.ctx.llm.web_research(query, max_tokens=1100)
        text = res.get("text", "")
        if not text:
            return self._offline_pulse(company)

        m = _RATING_RE.search(text)
        rating = m.group(1).upper() if m else None
        s = _SCORE_RE.search(text)
        score = max(0, min(100, int(s.group(1)))) if s else None    # clamp to 0..100
        citations = res.get("citations", [])[:6]
        has_cites = bool(citations)

        # severity from rating; an unparsed rating must NOT default to MEDIUM/WATCH
        sev = _RATING_SEV.get(rating, Severity.INFO) if rating else Severity.INFO
        # an uncited LLM judgement can't be a deal-breaker — cap it at MEDIUM
        if not has_cites and sev.rank > Severity.MEDIUM.rank:
            sev = Severity.MEDIUM

        if has_cites:
            refs = [SourceRef(source_type=SourceType.NEWS, source_id=c.get("url", ""),
                              title=c.get("title", "")[:160], url=c.get("url"),
                              locator="web", snippet="Web source (Groq compound search)")
                    for c in citations]
        else:
            refs = [SourceRef(source_type=SourceType.DERIVED,
                              title="Groq compound web-search judgement",
                              locator=self.ctx.llm.cfg.web_model,
                              snippet="LLM web-search synthesis — no external citations "
                                      "returned; treat as judgement, not a cited fact.")]
        tags = ["pulse", "web"] + ([f"rating:{rating.lower()}"] if rating else ["rating:unparsed"])
        if not has_cites:
            tags.append("llm-judgement")

        score_txt = f", score {score}/100" if score is not None else ""
        claim = (f"Live web pulse on {company}: {rating}{score_txt}" if rating
                 else f"Live web pulse on {company}: assessment compiled (rating unparsed)")
        self.finding(
            claim, severity=sev, confidence=0.6 if has_cites else 0.45,
            detail=_clean_body(text), source_refs=refs,
            deal_impact=("Current-standing risk — corroborate against the filing-based "
                         "workstreams before relying on it." if sev.rank >= 2
                         else "Current standing appears sound on live web evidence."),
            tags=tags)
        summary = (f"Live web pulse: {rating or 'assessed'}{score_txt} on current standing "
                   f"({len(refs)} source{'s' if len(refs) != 1 else ''}"
                   f"{'' if has_cites else ', uncited'}).")
        return self.result(summary=summary, narrative=_clean_body(text))

    # ------------------------------------------------------------ offline
    def _offline_pulse(self, company: str) -> WorkstreamResult:
        # baseline from GDELT adverse-media (keyless) so there is still a signal
        gdelt = GdeltSource(lake=self.ctx.lake)
        try:
            articles = gdelt.adverse_media(company, deal_id=self.ctx.deal.id)
        except Exception:
            articles = []
        adverse = [a for a in articles if a.get("adverse")]
        if adverse:
            terms = sorted({t for a in adverse[:6] for t in a["adverse_terms"]})[:6]
            refs = [SourceRef(source_type=SourceType.NEWS, source_id=a.get("domain", ""),
                              title=a.get("title", "")[:160], url=a.get("url"),
                              locator=a.get("seendate", ""),
                              snippet=", ".join(a["adverse_terms"])) for a in adverse[:5]]
            sev = Severity.MEDIUM if len(adverse) >= 3 else Severity.LOW
            self.finding(
                f"Web pulse (GDELT baseline) on {company}: {len(adverse)} adverse item(s) "
                f"({', '.join(terms)})",
                severity=sev, confidence=0.45,
                detail="Live LLM web search is unavailable (no Groq key); this is a "
                       "keyless GDELT adverse-media baseline. Set GROQ_API_KEY to enable "
                       "the full current-standing assessment.",
                source_refs=refs, deal_impact="Reputational signal; corroborate.",
                tags=["pulse", "gdelt", "baseline"])
            summary = f"Web pulse (GDELT baseline): {len(adverse)} adverse item(s)."
        else:
            self.finding(
                f"Live web pulse unavailable for {company}",
                severity=Severity.INFO, confidence=0.4,
                detail="Set GROQ_API_KEY to enable the live web-search current-standing "
                       "factor (Groq compound). No keyless adverse media surfaced as a baseline.",
                source_refs=[SourceRef(source_type=SourceType.DERIVED,
                                       title="Web pulse (disabled)", locator="no-groq-key")],
                tags=["pulse", "disabled"])
            summary = "Live web pulse unavailable (no Groq key); no GDELT baseline signal."
        return self.result(summary=summary,
                           narrative="Connect a Groq API key to enable PULSE's live "
                                     "web-search current-standing assessment.")


def _clean_body(text: str) -> str:
    """Drop the machine-readable RATING/SCORE line(s) from the human narrative."""
    lines = [ln for ln in text.splitlines()
             if not (_RATING_RE.search(ln) or _SCORE_RE.search(ln))]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
