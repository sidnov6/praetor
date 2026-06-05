"""A thin, provider-agnostic LLM client.

Defaults to Groq's free tier via the OpenAI-compatible endpoint. The same code
path serves OpenAI and Azure OpenAI by swapping base_url/credentials. When no
credentials are present (or PRAETOR_OFFLINE=1), it transparently falls back to a
deterministic mock so the entire pipeline still runs end-to-end with zero keys.

Design note: PRAETOR uses the LLM for *narrative synthesis and judgement*, never
as the source of factual claims. Findings are extracted deterministically from
real sources and always carry citations; the LLM explains and ranks them. That
is why the mock fallback degrades gracefully rather than fabricating evidence.
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Optional

from ..config import Config, get_config

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_MIN_INTERVAL_S = 2.1  # respect Groq free tier ~30 RPM


def _extract_json(text: str) -> Optional[Any]:
    """Best-effort: pull the first JSON object/array out of model output."""
    if not text:
        return None
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1)
    text = text.strip()
    # direct parse
    try:
        return json.loads(text)
    except Exception:
        pass
    # find first balanced {...} or [...]
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        if start == -1:
            continue
        depth = 0
        for i in range(start, len(text)):
            if text[i] == opener:
                depth += 1
            elif text[i] == closer:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except Exception:
                        break
    return None


_URL_RE = re.compile(r"https?://[^\s)\]\}\"'>]+")


def _extract_citations(msg: Any, text: str) -> list[dict]:
    """Pull source URLs out of a Groq compound response. Compound returns the
    tools it ran in `executed_tools`; we read any search results, then fall back
    to URLs embedded in the prose."""
    out: list[dict] = []
    seen: set[str] = set()

    def add(url: str, title: str = "") -> None:
        url = (url or "").strip().rstrip(".,);]")
        if not url or url in seen or not url.startswith("http"):
            return
        seen.add(url)
        out.append({"title": (title or url)[:160], "url": url})

    tools = getattr(msg, "executed_tools", None)
    if tools is None:
        try:
            tools = msg.model_dump().get("executed_tools")
        except Exception:
            tools = None
    for t in tools or []:
        try:
            output = t.get("output") if isinstance(t, dict) else getattr(t, "output", None)
            if isinstance(output, str):
                parsed = _extract_json(output)
                output = parsed if parsed is not None else output
            results = []
            if isinstance(output, dict):
                results = output.get("results") or output.get("organic") or []
            elif isinstance(output, list):
                results = output
            for r in results if isinstance(results, list) else []:
                if isinstance(r, dict):
                    add(r.get("url") or r.get("link") or "", r.get("title") or "")
            if isinstance(output, str):
                for u in _URL_RE.findall(output):
                    add(u)
        except Exception:
            continue
    for u in _URL_RE.findall(text or ""):
        add(u)
    return out[:8]


class LLMClient:
    def __init__(self, config: Optional[Config] = None):
        self.cfg = config or get_config()
        self._client = None
        self._lock = threading.Lock()
        self._last_call = 0.0
        self.live = self.cfg.llm_live
        self.provider = "mock" if not self.live else self.cfg.llm_provider
        if self.live:
            self._init_client()

    # ---------------------------------------------------------------- setup
    def _init_client(self) -> None:
        try:
            from openai import OpenAI
        except Exception:
            self.live = False
            self.provider = "mock"
            return
        try:
            if self.cfg.llm_provider == "groq":
                self._client = OpenAI(
                    api_key=self.cfg.groq_api_key,
                    base_url="https://api.groq.com/openai/v1",
                )
            elif self.cfg.llm_provider == "azure":
                from openai import AzureOpenAI
                self._client = AzureOpenAI(
                    api_key=self.cfg.azure_api_key,
                    azure_endpoint=self.cfg.azure_endpoint,
                    api_version=self.cfg.azure_api_version,
                )
            else:  # openai or compatible
                kwargs: dict[str, Any] = {"api_key": self.cfg.openai_api_key}
                if self.cfg.openai_base_url:
                    kwargs["base_url"] = self.cfg.openai_base_url
                self._client = OpenAI(**kwargs)
        except Exception:
            self.live = False
            self.provider = "mock"

    def _model(self, tier: str) -> str:
        return self.cfg.reasoning_model if tier == "reasoning" else self.cfg.fast_model

    def _throttle(self) -> None:
        with self._lock:
            elapsed = time.time() - self._last_call
            if elapsed < _MIN_INTERVAL_S:
                time.sleep(_MIN_INTERVAL_S - elapsed)
            self._last_call = time.time()

    # ---------------------------------------------------------------- calls
    def chat(
        self,
        system: str,
        user: str,
        *,
        tier: str = "reasoning",
        temperature: float = 0.2,
        max_tokens: int = 900,
        json_mode: bool = False,
    ) -> str:
        if not self.live:
            return _MockBackend.chat(system, user, json_mode=json_mode)

        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        kwargs: dict[str, Any] = {
            "model": self._model(tier),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        last_err: Optional[Exception] = None
        for attempt in range(4):
            try:
                self._throttle()
                resp = self._client.chat.completions.create(**kwargs)
                return (resp.choices[0].message.content or "").strip()
            except Exception as e:  # rate limits, transient 5xx, model name issues
                last_err = e
                msg = str(e).lower()
                if "json_object" in msg or "response_format" in msg:
                    kwargs.pop("response_format", None)  # model lacks JSON mode; retry plain
                    continue
                if any(t in msg for t in ("rate", "429", "timeout", "overload", "503", "502")):
                    time.sleep(2 ** attempt)
                    continue
                break
        # give up -> degrade to mock rather than crash the pipeline
        _ = last_err
        return _MockBackend.chat(system, user, json_mode=json_mode)

    @property
    def web_live(self) -> bool:
        return self.cfg.web_search_live and self._client is not None

    def web_research(self, query: str, *, max_tokens: int = 900) -> dict:
        """Live web search + synthesis via Groq's 'compound' system (built-in,
        Tavily-backed). Returns {"text": ..., "citations": [{title,url}], "live": bool}.

        Used for the PULSE current-standing factor. Degrades to an empty,
        clearly-flagged result when no Groq key is present — never fabricates."""
        if not self.web_live:
            return {"text": "", "citations": [], "live": False}
        system = (
            "You are a financial-news research analyst. Use web search to gather "
            "CURRENT, factual information and cite sources. Be objective and concise; "
            "do not speculate beyond what sources support.")
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": query}]
        last_err = None
        for attempt in range(3):
            try:
                self._throttle()
                resp = self._client.chat.completions.create(
                    model=self.cfg.web_model, messages=messages,
                    temperature=0.2, max_tokens=max_tokens)
                msg = resp.choices[0].message
                text = (msg.content or "").strip()
                return {"text": text, "citations": _extract_citations(msg, text),
                        "live": True}
            except Exception as e:
                last_err = e
                m = str(e).lower()
                if any(t in m for t in ("rate", "429", "timeout", "overload", "503", "502")):
                    time.sleep(2 ** attempt)
                    continue
                break
        _ = last_err
        return {"text": "", "citations": [], "live": False}

    def json(
        self,
        system: str,
        user: str,
        *,
        default: Any,
        tier: str = "fast",
        temperature: float = 0.0,
        max_tokens: int = 900,
    ) -> Any:
        """Return parsed JSON; fall back to `default` on any failure."""
        if not self.live:
            return _MockBackend.json(system, user, default)
        text = self.chat(
            system + "\nRespond ONLY with valid JSON. No prose, no code fences.",
            user, tier=tier, temperature=temperature, max_tokens=max_tokens, json_mode=True,
        )
        parsed = _extract_json(text)
        return parsed if parsed is not None else default


class _MockBackend:
    """Deterministic, offline stand-in. Produces benign, structurally-valid
    output so agents fall back to their deterministic extraction paths."""

    @staticmethod
    def chat(system: str, user: str, *, json_mode: bool = False) -> str:
        if json_mode:
            return "{}"
        # craft a short, deterministic narrative anchored to the request
        topic = ""
        for line in (system + "\n" + user).splitlines():
            line = line.strip()
            if line.lower().startswith(("you are", "role:", "task:")):
                topic = line
                break
        head = topic[:160] if topic else "diligence analysis"
        return (
            "[offline synthesis] PRAETOR is running without a live LLM, so this "
            "narrative is templated. The findings, severities and citations below "
            "were produced by deterministic extraction over the actual sources "
            f"({head}). Connect a Groq key to enrich the prose."
        )

    @staticmethod
    def json(system: str, user: str, default: Any) -> Any:
        return default


_singleton: Optional[LLMClient] = None


def get_llm() -> LLMClient:
    global _singleton
    if _singleton is None:
        _singleton = LLMClient()
    return _singleton
