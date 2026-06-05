"""Base class for external data adapters: live HTTP with graceful fallback to
on-disk cache, then bundled fixtures, then empty. All raw pulls are persisted
to the bronze layer for full provenance and replay."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from ..config import REPO_ROOT, Config, get_config
from ..models import new_id

try:
    import httpx
except Exception:  # pragma: no cover
    httpx = None  # type: ignore

_FIXTURE_ROOT = REPO_ROOT / "sample_data" / "fixtures"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:80] or "q"


class BaseSource:
    name: str = "source"
    base_url: str = ""

    def __init__(self, config: Optional[Config] = None, lake=None):
        self.cfg = config or get_config()
        self.lake = lake
        self._timeout = 8.0

    # ------------------------------------------------------------ capability
    @property
    def keyless(self) -> bool:
        return True

    @property
    def available(self) -> bool:
        """Whether the adapter can return data at all (live, cache, or fixture)."""
        return True

    # ------------------------------------------------------------ http + cache
    def _cache_file(self, key: str) -> Path:
        d = self.cfg.cache_dir / self.name
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{slug(key)}.json"

    def _fixture_file(self, key: str) -> Path:
        return _FIXTURE_ROOT / self.name / f"{slug(key)}.json"

    def _read_cache(self, key: str) -> Optional[Any]:
        f = self._cache_file(key)
        if f.exists():
            try:
                return json.loads(f.read_text())
            except Exception:
                return None
        return None

    def _write_cache(self, key: str, data: Any) -> None:
        # atomic write: temp file in the same dir + os.replace, so a concurrent
        # reader never sees a half-written cache file (no JSONDecodeError).
        try:
            import os
            target = self._cache_file(key)
            tmp = target.with_suffix(target.suffix + f".tmp{os.getpid()}")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, target)
        except Exception:
            pass

    def _read_fixture(self, key: str) -> Optional[Any]:
        f = self._fixture_file(key)
        if f.exists():
            try:
                return json.loads(f.read_text())
            except Exception:
                return None
        return None

    def fetch(self, key: str, url: str, *, params: Optional[dict] = None,
              headers: Optional[dict] = None, method: str = "GET",
              json_body: Optional[dict] = None) -> tuple[Optional[Any], str]:
        """Returns (payload, provenance) where provenance ∈ live|cache|fixture|none."""
        cached = self._read_cache(key)
        if cached is not None:
            return cached, "cache"
        if not self.cfg.offline and httpx is not None and url:
            import time
            for attempt in range(3):
                try:
                    with httpx.Client(timeout=self._timeout, follow_redirects=True) as client:
                        if method == "POST":
                            resp = client.post(url, params=params, headers=headers, json=json_body)
                        else:
                            resp = client.get(url, params=params, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        self._write_cache(key, data)
                        return data, "live"
                    if resp.status_code in (429, 503, 502):
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    break
                except Exception:
                    time.sleep(0.5 * (attempt + 1))
        fixture = self._read_fixture(key)
        if fixture is not None:
            return fixture, "fixture"
        return None, "none"

    def store_raw(self, deal_id: str, query: str, payload: Any) -> None:
        if self.lake is not None and payload is not None:
            self.lake.put_external(id=new_id("ext"), deal_id=deal_id,
                                   source_name=self.name, query=query, payload=payload)
