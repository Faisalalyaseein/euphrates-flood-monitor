"""A small STAC client for the Microsoft Planetary Computer, using only the Python standard library.

It replaces pystac-client and planetary-computer so the tool needs no extra Python packages: those pull in compiled packages (pydantic)
that differ between QGIS versions. Only what the engine uses is here: search with an area and dates, and signing of the file
addresses (the Planetary Computer gives a short-lived access token per collection).

    cat = Catalog("https://planetarycomputer.microsoft.com/api/stac/v1", timeout=60)
    items = list(cat.search(collections=["sentinel-2-l2a"], intersects=geojson, datetime="2026-10-10/2026-10-20").items())
    items[0].assets["B04"].href      # signed
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

SAS_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/token/{collection}"
BLOB_HOST = "blob.core.windows.net"
USER_AGENT = "EuphratesFloodMonitor/1.0 (+https://github.com/Faisalalyaseein/euphrates-flood-monitor)"


class StacError(RuntimeError):
    pass


def _request(url: str, body: dict | None = None, timeout: float = 60.0, retries: int = 3) -> bytes:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code < 500 and e.code != 429:      # a client error will not get better by waiting
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
        time.sleep(2 ** attempt)
    raise StacError(f"{url}: {last}")


def get_text(url: str, timeout: float = 60.0) -> str:
    """Plain GET (used for the Sentinel-2 product metadata)."""
    return _request(url, None, timeout).decode("utf-8", "replace")


def expand_datetime(dt: str) -> str:
    """A date-only interval 'A/B' covers whole days: B means the end of day B (the API reads a bare date as midnight and would drop that day)."""
    if not dt or "/" not in dt:
        return dt
    a, b = dt.split("/", 1)
    if len(a) == 10:
        a += "T00:00:00Z"
    if len(b) == 10:
        b += "T23:59:59Z"
    return f"{a}/{b}"


class Asset:
    def __init__(self, href: str, raw: dict | None = None):
        self.href = href
        self.raw = raw or {}


class Item:
    def __init__(self, d: dict, signer=None):
        self.id = d["id"]
        self.properties = d.get("properties", {})
        self.geometry = d.get("geometry")
        self.bbox = d.get("bbox")
        self.collection = d.get("collection")
        self.assets = {}
        for name, a in (d.get("assets") or {}).items():
            href = a.get("href", "")
            if signer is not None:
                href = signer(href, self.collection)
            self.assets[name] = Asset(href, a)


class Search:
    def __init__(self, catalog: "Catalog", body: dict, max_items: int | None):
        self.catalog, self.body, self.max_items = catalog, body, max_items

    def items(self):
        url = self.catalog.url + "/search"
        body = dict(self.body)
        n = 0
        while True:
            page = json.loads(_request(url, body, self.catalog.timeout).decode("utf-8"))
            for f in page.get("features", []):
                yield Item(f, self.catalog.sign)
                n += 1
                if self.max_items and n >= self.max_items:
                    return
            nxt = next((l for l in page.get("links", []) if l.get("rel") == "next"), None)
            if not nxt or not page.get("features"):
                return
            if nxt.get("method", "GET").upper() == "POST":
                url = nxt.get("href", url)
                body = nxt.get("body") or body
                if nxt.get("merge"):
                    body = {**self.body, **(nxt.get("body") or {})}
            else:                                   # a GET next link: follow it as is
                page = json.loads(_request(nxt["href"], None, self.catalog.timeout).decode("utf-8"))
                for f in page.get("features", []):
                    yield Item(f, self.catalog.sign)
                    n += 1
                    if self.max_items and n >= self.max_items:
                        return
                return


class Catalog:
    def __init__(self, url: str, timeout: float = 60.0):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self._tokens: dict[str, tuple[str, float]] = {}

    def search(self, collections=None, intersects=None, datetime=None, limit: int = 100, max_items: int | None = None, **extra) -> Search:
        body = {"limit": limit}
        if collections:
            body["collections"] = list(collections)
        if intersects is not None:
            body["intersects"] = intersects
        if datetime:
            body["datetime"] = expand_datetime(datetime)
        body.update(extra)
        return Search(self, body, max_items)

    def token(self, collection: str) -> str:
        tok, exp = self._tokens.get(collection, ("", 0.0))
        if tok and exp - time.time() > 120:
            return tok
        d = json.loads(_request(SAS_URL.format(collection=collection), None, self.timeout).decode("utf-8"))
        tok = d["token"]
        exp = time.time() + 600
        try:
            from datetime import datetime as _dt
            exp = _dt.fromisoformat(str(d.get("msft:expiry", "")).replace("Z", "+00:00")).timestamp()
        except Exception:
            pass
        self._tokens[collection] = (tok, exp)
        return tok

    def sign(self, href: str, collection: str | None) -> str:
        """Add the access token to addresses on the Planetary Computer's storage (other addresses are left alone)."""
        if not collection or BLOB_HOST not in href or "?" in href and "sig=" in href:
            return href
        tok = self.token(collection)
        return href + ("&" if "?" in href else "?") + tok
