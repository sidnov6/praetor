"""Offline geocoding for the world globe.

Resolves a (city, country) pair — as reported by GLEIF / SEC addresses — to a
latitude/longitude so the front-end globe can fly to a company's headquarters.

Backed by the free GeoNames `cities15000` gazetteer (~26k cities ≥15k people,
covering essentially every city a company is headquartered in). The dataset is
downloaded once and cached locally; everything after that is in-process and
offline. Falls back to a small country-centroid table when a city can't be
resolved, so the globe always has somewhere sensible to go.
"""
from __future__ import annotations

import csv
import io
import threading
import zipfile
from functools import lru_cache
from typing import Optional

from .config import get_config

_URL = "https://download.geonames.org/export/dump/cities15000.zip"

# US (and a few other) state codes that show up where a country code is expected
_US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL",
    "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT",
    "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI",
    "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
}

# rough country centroids (ISO-2) for fallback when a city isn't found
_CENTROIDS: dict[str, tuple[float, float]] = {
    "US": (39.8, -98.6), "GB": (54.0, -2.0), "DE": (51.2, 10.4), "FR": (46.6, 2.5),
    "JP": (36.2, 138.3), "CN": (35.9, 104.2), "IN": (22.4, 78.7), "CA": (56.1, -106.3),
    "AU": (-25.7, 134.5), "BR": (-14.2, -51.9), "CH": (46.8, 8.2), "NL": (52.1, 5.3),
    "IT": (41.9, 12.6), "ES": (40.2, -3.7), "SE": (60.1, 18.6), "KR": (36.5, 127.9),
    "SG": (1.35, 103.8), "HK": (22.3, 114.2), "IE": (53.4, -8.2), "LU": (49.8, 6.1),
    "RU": (61.5, 105.3), "MX": (23.6, -102.5), "ZA": (-30.6, 22.9), "AE": (23.4, 53.8),
    "IL": (31.0, 34.9), "DK": (56.3, 9.5), "NO": (60.5, 8.5), "FI": (61.9, 25.7),
    "BE": (50.5, 4.5), "AT": (47.5, 14.6), "PL": (51.9, 19.1), "TW": (23.7, 121.0),
    "TR": (38.9, 35.2), "SA": (23.9, 45.1), "ID": (-2.5, 118.0), "TH": (15.9, 100.9),
    "KY": (19.3, -81.2), "VG": (18.4, -64.6), "BM": (32.3, -64.8), "JE": (49.2, -2.1),
}


def us_state_to_country(code: str) -> str:
    """EDGAR reports a US filer's address as a state code (e.g. 'AZ'); GeoNames /
    GLEIF use ISO-2 country codes. Map a US state code to 'US', else pass through.
    (Only call this where you KNOW the code is a US state — never blanket-apply, as
    several US state codes collide with ISO country codes, e.g. DE, IN, CA.)"""
    c = (code or "").strip().upper()
    return "US" if c in _US_STATES else c


class _Geocoder:
    def __init__(self):
        self._lock = threading.Lock()
        self._by_city_country: dict[tuple, tuple] = {}
        self._by_city_state: dict[tuple, tuple] = {}  # (city, US-state) -> (lat,lng,pop)
        self._by_city: dict[str, tuple] = {}
        self._country_top: dict[str, tuple] = {}   # cc -> (lat,lng,pop) biggest city
        self._loaded = False

    def _data_path(self):
        d = get_config().cache_dir / "geonames"
        d.mkdir(parents=True, exist_ok=True)
        return d / "cities15000.txt"

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            text = self._read_or_download()
            if text:
                self._parse(text)
            self._loaded = True  # even if empty, don't retry every call

    def _read_or_download(self) -> str:
        path = self._data_path()
        if path.exists():
            try:
                return path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                return ""
        cfg = get_config()
        if cfg.offline:
            return ""
        try:
            import httpx
            with httpx.Client(timeout=60, follow_redirects=True) as c:
                r = c.get(_URL)
            if r.status_code == 200:
                zf = zipfile.ZipFile(io.BytesIO(r.content))
                text = zf.read("cities15000.txt").decode("utf-8", errors="ignore")
                try:
                    path.write_text(text, encoding="utf-8")
                except Exception:
                    pass
                return text
        except Exception:
            pass
        return ""

    def _parse(self, text: str) -> None:
        reader = csv.reader(io.StringIO(text), delimiter="\t")
        for row in reader:
            if len(row) < 15:
                continue
            try:
                ascii_name = row[2].strip().lower()
                lat, lng = float(row[4]), float(row[5])
                cc = row[8].strip().upper()
                admin1 = row[10].strip().upper()
                pop = int(row[14] or 0)
            except (ValueError, IndexError):
                continue
            if not ascii_name:
                continue
            key = (ascii_name, cc)
            cur = self._by_city_country.get(key)
            if cur is None or pop > cur[2]:
                self._by_city_country[key] = (lat, lng, pop)
            # US state-level index so same-named cities resolve by state (admin1)
            if cc == "US" and admin1:
                skey = (ascii_name, admin1)
                cs = self._by_city_state.get(skey)
                if cs is None or pop > cs[2]:
                    self._by_city_state[skey] = (lat, lng, pop)
            curc = self._by_city.get(ascii_name)
            if curc is None or pop > curc[2]:
                self._by_city[ascii_name] = (lat, lng, pop)
            # biggest city per country = a real, data-driven country fallback point
            top = self._country_top.get(cc)
            if cc and (top is None or pop > top[2]):
                self._country_top[cc] = (lat, lng, pop)

    # ------------------------------------------------------------ public
    def resolve(self, city: str = "", country: str = "", region: str = "") -> Optional[dict]:
        """Return {lat, lng, precision} for a city/country, or None.
        precision ∈ city | country. The country code is treated as ISO-2 (GLEIF /
        GeoNames convention); `region` is an optional US state code (admin1) used to
        disambiguate same-named US cities. Callers pre-normalise US state codes via
        us_state_to_country()."""
        country = (country or "").strip().upper()
        region = (region or "").strip().upper()
        city_l = (city or "").strip().lower()
        self._ensure_loaded()

        def hit(rec, prec):
            return {"lat": rec[0], "lng": rec[1], "precision": prec}

        # 1. state-accurate US match (admin1) — fixes same-named cities (Springfield)
        if city_l and region and (city_l, region) in self._by_city_state:
            return hit(self._by_city_state[(city_l, region)], "city")
        # 2. exact city within the stated country
        if city_l and country and (city_l, country) in self._by_city_country:
            return hit(self._by_city_country[(city_l, country)], "city")
        # 3. country given as a US state code → retry under US
        if city_l and country in _US_STATES and (city_l, "US") in self._by_city_country:
            return hit(self._by_city_country[(city_l, "US")], "city")
        # 4. NO country supplied → safe to take the worldwide highest-population city
        if city_l and not country and city_l in self._by_city:
            return hit(self._by_city[city_l], "city")
        # 5. country fallback (real biggest-city, then centroid) — an explicit country
        #    must win over a same-named foreign city, so this precedes the global city-only.
        if country and country in self._country_top:
            return hit(self._country_top[country], "country")
        if country in _US_STATES and "US" in self._country_top:
            return hit(self._country_top["US"], "country")
        if country and country in _CENTROIDS:
            return {"lat": _CENTROIDS[country][0], "lng": _CENTROIDS[country][1],
                    "precision": "country"}
        # 6. last resort: a worldwide city match even though a country was given
        if city_l and city_l in self._by_city:
            return hit(self._by_city[city_l], "city")
        return None


@lru_cache(maxsize=1)
def get_geocoder() -> _Geocoder:
    return _Geocoder()


def geocode(city: str = "", country: str = "", region: str = "") -> Optional[dict]:
    return get_geocoder().resolve(city, country, region)
