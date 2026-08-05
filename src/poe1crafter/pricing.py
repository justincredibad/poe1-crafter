"""Currency/item price lookup, in a common "Chaos Orb equivalent" unit.

Two sources:

- A local JSON snapshot (`PriceBook.load`), e.g. data/sample_prices.json
  (explicitly hand-authored illustrative numbers -- this sandbox's network
  policy blocks poe.ninja, see scripts/fetch_poe_ninja_prices.py) or a real
  snapshot fetched via `fetch_poe_ninja_snapshot` and saved to disk.
- A live poe.ninja fetch (`fetch_poe_ninja_snapshot`), which works from any
  environment with normal internet access and hits the same public,
  unauthenticated JSON endpoints poe.ninja's own site uses.

Everything in this module speaks in "chaos equivalent" (1 Chaos Orb = 1.0),
which is the de facto common unit PoE players price things in.
"""

from __future__ import annotations

import json
import pathlib
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
SAMPLE_PRICES_PATH = REPO_ROOT / "data" / "sample_prices.json"

POE_NINJA_CURRENCY_URL = "https://poe.ninja/api/data/currencyoverview"
POE_NINJA_ITEM_URL = "https://poe.ninja/api/data/itemoverview"


@dataclass
class PriceBook:
    """Flat name -> chaos-equivalent lookup, merged across currency/essence/
    fossil/base-item categories (poe.ninja keys these separately; callers
    here just want "the price of X")."""

    prices: dict[str, float] = field(default_factory=dict)
    meta: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: pathlib.Path = SAMPLE_PRICES_PATH) -> "PriceBook":
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        prices: dict[str, float] = {}
        for category in ("currency", "essences", "fossils", "bases"):
            prices.update(raw.get(category, {}))
        return cls(prices=prices, meta=raw.get("_meta", {}))

    def chaos_value(self, name: str, default: float | None = None) -> float:
        if name in self.prices:
            return self.prices[name]
        if default is not None:
            return default
        raise KeyError(f"no price known for {name!r}")

    def get(self, name: str, default: float = 0.0) -> float:
        return self.prices.get(name, default)

    def is_sample_data(self) -> bool:
        return "hand-authored" in self.meta.get("source", "") or "sample" in self.meta.get("source", "").lower()


def fetch_poe_ninja_snapshot(league: str, timeout: float = 20.0) -> dict:
    """Live-fetch currency + essence + fossil prices from poe.ninja for
    `league` (e.g. "Standard", or the current challenge league's name).
    Requires normal internet access -- this sandbox's egress policy blocks
    poe.ninja, so this is meant to be run from the user's own machine or
    CI, not from inside this project's dev sandbox.

    Returns a dict shaped like data/sample_prices.json's schema, ready to
    json.dump straight to disk.
    """
    def _get(url: str, params: dict[str, str]) -> dict:
        query = "&".join(f"{k}={urllib.parse.quote(v)}" for k, v in params.items())
        full_url = f"{url}?{query}"
        with urllib.request.urlopen(full_url, timeout=timeout) as resp:
            return json.load(resp)

    out: dict[str, dict] = {"currency": {}, "essences": {}, "fossils": {}, "bases": {}}

    currency_data = _get(POE_NINJA_CURRENCY_URL, {"league": league, "type": "Currency"})
    for line in currency_data.get("lines", []):
        name = line.get("currencyTypeName")
        value = line.get("chaosEquivalent")
        if name and value is not None:
            out["currency"][name] = float(value)
    out["currency"].setdefault("Chaos Orb", 1.0)

    essence_data = _get(POE_NINJA_ITEM_URL, {"league": league, "type": "Essence"})
    for line in essence_data.get("lines", []):
        name = line.get("name")
        value = line.get("chaosValue")
        if name and value is not None:
            out["essences"][name] = float(value)

    fossil_data = _get(POE_NINJA_ITEM_URL, {"league": league, "type": "Fossil"})
    for line in fossil_data.get("lines", []):
        name = line.get("name")
        value = line.get("chaosValue")
        if name and value is not None:
            out["fossils"][name] = float(value)

    out["_meta"] = {
        "description": f"Live poe.ninja snapshot for league {league!r}.",
        "unit": "chaos_equivalent",
        "source": f"poe.ninja API ({league})",
    }
    return out
