import json
import urllib.error
import urllib.request

import pytest

from card_collection_mcp import tcgcsv
from card_collection_mcp.tcgcsv import TcgCsv, TcgCsvError, http_get


class _Response:
    headers: dict[str, str] = {}

    def __init__(self, body: bytes):
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_requests_identify_themselves(monkeypatch):
    # tcgcsv blocks generic or missing User-Agents.
    seen = {}

    def urlopen(request, timeout):
        seen["agent"] = request.get_header("User-agent")
        return _Response(b"2026-09-25T20:05:42+0000")

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert http_get("https://tcgcsv.com/last-updated.txt").startswith(b"2026")
    assert seen["agent"].startswith("card-collection-mcp/")


def test_throttling_is_explained(monkeypatch):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(TcgCsvError, match="throttled"):
        http_get("https://tcgcsv.com/tcgplayer/categories")


def test_failed_envelope_is_an_error():
    body = json.dumps({"success": False, "errors": ["bad group"], "results": []}).encode()
    api = TcgCsv(fetch=lambda url: body, min_interval=0)
    with pytest.raises(TcgCsvError, match="bad group"):
        api.groups(2)


def test_requests_are_spaced_out(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(tcgcsv.time, "sleep", sleeps.append)
    api = TcgCsv(fetch=lambda url: b"stamp", min_interval=0.1)
    api.last_updated()
    api.last_updated()
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 0.1
    assert api.requests == 2
