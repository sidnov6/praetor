"""Central configuration. Everything is environment-driven with safe defaults
so the system runs fully offline when no keys are present."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

try:  # python-dotenv is optional at import time
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    def load_dotenv(*_a, **_k):  # type: ignore
        return False


# Repo root = two levels up from this file: backend/praetor/config.py -> repo/
REPO_ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "1" if default else "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass
class Config:
    # --- LLM ---
    llm_provider: str = "groq"
    groq_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""
    azure_endpoint: str = ""
    azure_api_key: str = ""
    azure_api_version: str = "2024-06-01"
    reasoning_model: str = "llama-3.3-70b-versatile"
    fast_model: str = "llama-3.1-8b-instant"
    # Groq "compound" system with built-in web search (Tavily-backed) — same key
    web_model: str = "groq/compound-mini"

    # --- external data sources ---
    opensanctions_api_key: str = ""
    companies_house_api_key: str = ""
    opencorporates_token: str = ""
    # SEC EDGAR requires a descriptive User-Agent with contact info.
    sec_user_agent: str = "PRAETOR-diligence/0.1 (contact@example.com)"

    # --- runtime ---
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "backend" / ".praetor_data")
    offline: bool = False

    # ---------- derived paths ----------
    @property
    def db_path(self) -> Path:
        return self.data_dir / "praetor.sqlite"

    @property
    def index_dir(self) -> Path:
        return self.data_dir / "index"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def sample_dataroom(self) -> Path:
        return REPO_ROOT / "sample_data" / "dataroom"

    @property
    def deals_file(self) -> Path:
        return REPO_ROOT / "sample_data" / "deals.json"

    # ---------- capability checks ----------
    @property
    def llm_live(self) -> bool:
        """True when a real LLM provider is reachable (else mock is used)."""
        if self.offline or self.llm_provider == "mock":
            return False
        if self.llm_provider == "groq":
            return bool(self.groq_api_key)
        if self.llm_provider == "openai":
            return bool(self.openai_api_key)
        if self.llm_provider == "azure":
            return bool(self.azure_api_key and self.azure_endpoint)
        return False

    @property
    def web_search_live(self) -> bool:
        """Groq 'compound' built-in web search needs a live Groq key specifically."""
        return self.llm_live and self.llm_provider == "groq"

    def ensure_dirs(self) -> None:
        for p in (self.data_dir, self.index_dir, self.cache_dir):
            p.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_config() -> Config:
    load_dotenv(REPO_ROOT / ".env")
    data_dir_raw = _env("PRAETOR_DATA_DIR", "backend/.praetor_data")
    data_dir = Path(data_dir_raw)
    if not data_dir.is_absolute():
        data_dir = REPO_ROOT / data_dir

    cfg = Config(
        llm_provider=_env("PRAETOR_LLM_PROVIDER", "groq").lower() or "groq",
        groq_api_key=_env("GROQ_API_KEY"),
        openai_api_key=_env("OPENAI_API_KEY"),
        openai_base_url=_env("OPENAI_BASE_URL"),
        azure_endpoint=_env("AZURE_OPENAI_ENDPOINT"),
        azure_api_key=_env("AZURE_OPENAI_API_KEY"),
        azure_api_version=_env("AZURE_OPENAI_API_VERSION", "2024-06-01"),
        reasoning_model=_env("PRAETOR_REASONING_MODEL", "llama-3.3-70b-versatile"),
        fast_model=_env("PRAETOR_FAST_MODEL", "llama-3.1-8b-instant"),
        web_model=_env("PRAETOR_WEB_MODEL", "groq/compound-mini"),
        opensanctions_api_key=_env("OPENSANCTIONS_API_KEY"),
        companies_house_api_key=_env("COMPANIES_HOUSE_API_KEY"),
        opencorporates_token=_env("OPENCORPORATES_API_TOKEN"),
        sec_user_agent=_env("SEC_USER_AGENT", "PRAETOR-diligence/0.1 (contact@example.com)"),
        data_dir=data_dir,
        offline=_flag("PRAETOR_OFFLINE", False),
    )
    cfg.ensure_dirs()
    return cfg
