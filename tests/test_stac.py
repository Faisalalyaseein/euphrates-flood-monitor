"""The standard-library STAC client: search pages, signing of storage addresses."""
import json

import pytest

from engine import stac


def _item(i, href):
    return {"id": f"S2_{i}", "collection": "sentinel-2-l2a", "properties": {"datetime": "2026-10-1%dT07:00:00Z" % i, "eo:cloud_cover": 5.0},
            "geometry": {"type": "Point", "coordinates": [43, 33]}, "assets": {"B04": {"href": href}}}


def test_search_follows_next_links_and_signs(monkeypatch):
    calls = []

    def fake(url, body=None, timeout=60.0, retries=3):
        calls.append((url, body))
        if url.endswith("/search") and body.get("token") is None:
            return json.dumps({"features": [_item(1, "https://acct.blob.core.windows.net/x/B04.tif")],
                               "links": [{"rel": "next", "method": "POST", "href": url, "body": {"token": "page2"}, "merge": True}]}).encode()
        if url.endswith("/search"):
            return json.dumps({"features": [_item(2, "https://other.example.com/B04.tif")], "links": []}).encode()
        assert "sas/v1/token/sentinel-2-l2a" in url
        return json.dumps({"token": "sv=1&sig=abc", "msft:expiry": "2099-01-01T00:00:00Z"}).encode()

    monkeypatch.setattr(stac, "_request", fake)
    cat = stac.Catalog("https://example.test/stac/v1")
    items = list(cat.search(collections=["sentinel-2-l2a"], intersects={"type": "Point", "coordinates": [43, 33]}, datetime="2026-10-10/2026-10-20").items())
    assert [i.id for i in items] == ["S2_1", "S2_2"]
    assert items[0].assets["B04"].href.endswith("B04.tif?sv=1&sig=abc")        # storage address signed
    assert items[1].assets["B04"].href == "https://other.example.com/B04.tif"  # other addresses untouched
    assert sum(1 for u, _ in calls if "sas/v1/token" in u) == 1                # one token, reused
    assert calls[0][1]["collections"] == ["sentinel-2-l2a"] and calls[0][1]["datetime"] == "2026-10-10T00:00:00Z/2026-10-20T23:59:59Z"   # whole days


def test_sign_keeps_an_already_signed_address():
    cat = stac.Catalog("https://example.test/stac/v1")
    h = "https://acct.blob.core.windows.net/x/y.tif?sv=1&sig=zzz"
    assert cat.sign(h, "sentinel-2-l2a") == h


def test_request_error_is_reported(monkeypatch):
    import urllib.error
    import urllib.request

    def boom(*a, **k):
        raise urllib.error.URLError("no network")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(stac.time, "sleep", lambda s: None)
    with pytest.raises(stac.StacError):
        stac._request("https://example.test/x", None, 1, retries=2)


def test_a_one_day_interval_covers_the_whole_day():
    assert stac.expand_datetime("2026-08-13/2026-08-13") == "2026-08-13T00:00:00Z/2026-08-13T23:59:59Z"
    assert stac.expand_datetime("2026-08-13T05:00:00Z/2026-08-14T05:00:00Z") == "2026-08-13T05:00:00Z/2026-08-14T05:00:00Z"
