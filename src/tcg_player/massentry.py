"""TCGplayer Mass Entry: turn a card list into one cart that TCGplayer prices.

Checked against tcgplayer.com/massentry for Yu-Gi-Oh! on 2026-09-25:

- `?productline=YuGiOh&c=<lines joined by ||>` opens the page with the list
  filled in; the page's Item Options then choose printing and condition, and
  its Cart Optimizer picks the cheapest sellers.
- `1 Goblin Biker Dugg Charger (Quarter Century Secret Rare) [PHNI] PHNI-EN008`
  lands on exactly that product: TCGplayer's product name selects the rarity,
  the code in brackets selects the set.
- Short numbers ('099', 'EN001') come back "could not be found", and one line
  that isn't found makes the whole batch fail. So lines are built only from
  TCGplayer's own product name, set code and full card number.

Other games use the same shape per TCGplayer's help page, without the number
(unverified here), since their numbers are formatted differently.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

MASS_ENTRY_URL = "https://www.tcgplayer.com/massentry"
# Comfortably under the ~8 KB request-line limit common to CDNs.
MAX_URL_LENGTH = 6000


def entry_line(quantity: int, name: str, set_code: str, number: str | None) -> str:
    line = f"{quantity} {name} [{set_code}]"
    # Only a full Yu-Gi-Oh! number ('PHNI-EN008') is known to be accepted.
    if number and "-" in number:
        line += f" {number}"
    return line


def _url(product_line: str, lines: list[str]) -> str:
    return f"{MASS_ENTRY_URL}?{urlencode({'productline': product_line, 'c': '||'.join(lines)})}"


def links(product_line: str, lines: list[str]) -> list[str]:
    """Mass Entry links carrying `lines`, split so no single link gets too long."""
    urls: list[str] = []
    batch: list[str] = []
    for line in lines:
        if batch and len(_url(product_line, [*batch, line])) > MAX_URL_LENGTH:
            urls.append(_url(product_line, batch))
            batch = []
        batch.append(line)
    if batch:
        urls.append(_url(product_line, batch))
    return urls


def shopping_list(product_line: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Mass Entry text and links for entries shaped like set_completion's missing cards
    (name, set_code, number, url, market, low; quantity optional).

    Cards from sets without a code can't be pinned down in Mass Entry (a bare
    name would buy the cheapest printing from any set), so they come back as
    product links to buy one by one.
    """
    lines, singles = [], []
    for e in entries:
        if e.get("set_code"):
            lines.append(entry_line(e.get("quantity", 1), e["name"], e["set_code"], e["number"]))
        else:
            singles.append({"name": e["name"], "url": e["url"]})
    market = sum((e.get("market") or 0) * e.get("quantity", 1) for e in entries)
    low = sum((e.get("low") or 0) * e.get("quantity", 1) for e in entries)
    return {
        "cards": sum(e.get("quantity", 1) for e in entries),
        "estimated_total": {"market": round(market, 2), "cheapest_listings": round(low, 2)},
        "mass_entry_links": links(product_line, lines) if lines else [],
        "mass_entry_text": "\n".join(lines),
        "buy_individually": singles,
        "how_to_use": "Open a link (or paste the text at tcgplayer.com/massentry), set printing"
        " and condition under Item Options, press Add to Cart, then Optimize in the cart for"
        " the cheapest mix of sellers including shipping. If any line isn't found TCGplayer"
        " rejects the whole list: delete that line and try again.",
    }
