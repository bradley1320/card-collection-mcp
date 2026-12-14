"""Client for tcgcsv.com, a free daily mirror of TCGplayer's catalog and prices.

TCGplayer stopped issuing API keys to new developers, so this is the data
source. tcgcsv's rules (https://tcgcsv.com/docs): send an identifiable
User-Agent or get blocked, stay under 10,000 requests a day, pause about 100 ms
between requests, and only re-pull after last-updated.txt changes (it moves
once a day, around 20:00 UTC).
"""

from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from importlib import metadata
from typing import Any

BASE_URL = "https://tcgcsv.com"
MIN_INTERVAL = 0.1

try:
    VERSION = metadata.version("card-collection-mcp")
except metadata.PackageNotFoundError:  # running from a bare checkout
    VERSION = "0"

USER_AGENT = f"card-collection-mcp/{VERSION} (+https://github.com/bradley1320/card-collection-mcp)"

Fetch = Callable[[str], bytes]


class TcgCsvError(RuntimeError):
    """tcgcsv.com could not be reached, refused us, or sent something unreadable."""


def http_get(url: str) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return body
    except urllib.error.HTTPError as exc:
        hint = " (throttled; tcgcsv asks for a 10 minute pause)" if exc.code in (403, 429) else ""
        raise TcgCsvError(f"HTTP {exc.code} from {url}{hint}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TcgCsvError(f"could not reach {url}: {exc}") from exc


class TcgCsv:
    """Thin, polite access to tcgcsv's categories -> groups -> products -> prices tree.

    TCGplayer calls a game a *category* and a set a *group*; this client keeps
    their names so responses can be checked against tcgcsv's docs.
    """

    def __init__(self, fetch: Fetch = http_get, min_interval: float = MIN_INTERVAL):
        self._fetch = fetch
        self._min_interval = min_interval
        self._last_request = float("-inf")
        self.requests = 0

    def _get(self, path: str) -> bytes:
        wait = self._last_request + self._min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return self._fetch(f"{BASE_URL}/{path}")
        finally:
            self._last_request = time.monotonic()
            self.requests += 1

    def _results(self, path: str) -> list[dict[str, Any]]:
        try:
            data = json.loads(self._get(path))
        except ValueError as exc:
            raise TcgCsvError(f"{path}: response was not JSON") from exc
        if not data.get("success", True):
            raise TcgCsvError(f"{path}: {data.get('errors')}")
        return data.get("results") or []

    def last_updated(self) -> str:
        """When tcgcsv last refreshed, e.g. '2026-09-25T20:05:42+0000'."""
        return self._get("last-updated.txt").decode().strip()

    def categories(self) -> list[dict[str, Any]]:
        return self._results("tcgplayer/categories")

    def groups(self, category_id: int) -> list[dict[str, Any]]:
        return self._results(f"tcgplayer/{category_id}/groups")

    def products(self, category_id: int, group_id: int) -> list[dict[str, Any]]:
        return self._results(f"tcgplayer/{category_id}/{group_id}/products")

    def prices(self, category_id: int, group_id: int) -> list[dict[str, Any]]:
        return self._results(f"tcgplayer/{category_id}/{group_id}/prices")
