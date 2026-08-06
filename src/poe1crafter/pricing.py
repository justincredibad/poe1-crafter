"""Currency/item price lookup, in a common "Chaos Orb equivalent" unit.

Two sources:

- A local JSON snapshot (`PriceBook.load`), e.g. data/sample_prices.json
  (either hand-authored illustrative numbers, or a real snapshot fetched
  via `fetch_poe_ninja_snapshot`/scripts/fetch_poe_ninja_prices.py and
  saved to disk).
- A live poe.ninja fetch (`fetch_poe_ninja_snapshot`), which hits the same
  public, unauthenticated JSON endpoints poe.ninja's own site uses (a
  browser-like User-Agent is required -- Cloudflare 403s the Python
  default).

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
LIVE_PRICES_PATH = REPO_ROOT / "data" / "prices_live.json"
# scripts/fetch_poe_ninja_prices.py writes to LIVE_PRICES_PATH by default,
# so once it's been run once, prefer that real snapshot over the
# illustrative sample -- but never silently fall back to it going stale
# forever; is_sample_data() still tells callers which one they got.
DEFAULT_PRICES_PATH = LIVE_PRICES_PATH if LIVE_PRICES_PATH.exists() else SAMPLE_PRICES_PATH

# poe.ninja's public REST API (poe.ninja/api/data/...) was retired at some
# point after this project's initial research; the site now serves poe1
# and poe2 economies separately through this "exchange overview" endpoint,
# which joins an `items` list (id -> display name) against a `lines` list
# (id -> price) rather than embedding the name on each price line. It also
# 403s a bare urllib request -- Cloudflare rejects the default
# "Python-urllib/x.y" User-Agent -- so a browser-like one is required.
POE_NINJA_EXCHANGE_URL = "https://poe.ninja/poe1/api/economy/exchange/current/overview"
POE_NINJA_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@dataclass
class PriceBook:
    """Flat name -> chaos-equivalent lookup, merged across currency/essence/
    fossil/base-item categories (poe.ninja keys these separately; callers
    here just want "the price of X")."""

    prices: dict[str, float] = field(default_factory=dict)
    meta: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: pathlib.Path = DEFAULT_PRICES_PATH) -> "PriceBook":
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


def _fetch_exchange_overview(league: str, item_type: str, timeout: float) -> dict[str, float]:
    """One `type=` slice of the exchange overview endpoint, resolved to a
    flat {display name: chaos value} dict.

    The endpoint returns `items` (id -> name/category) and `lines` (id ->
    price in whichever currency is currently `core.primary`, "chaos" or
    "divine") separately; they're joined here by id, same as the reference
    C# client's `LinesByName` property.
    """
    query = urllib.parse.urlencode({"league": league, "type": item_type})
    req = urllib.request.Request(
        f"{POE_NINJA_EXCHANGE_URL}?{query}",
        headers={"User-Agent": POE_NINJA_USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)

    core = data.get("core", {})
    primary = core.get("primary", "chaos")
    if primary == "chaos":
        primary_chaos_rate = 1.0
    else:
        primary_chaos_rate = core.get("rates", {}).get("chaos", 1.0)

    names = {item["id"]: item["name"] for item in data.get("items", [])}
    out: dict[str, float] = {}
    for line in data.get("lines", []):
        name = names.get(line.get("id"))
        value = line.get("primaryValue")
        if name and value is not None:
            out[name] = float(value) * primary_chaos_rate
    return out


def fetch_poe_ninja_snapshot(league: str, timeout: float = 20.0) -> dict:
    """Live-fetch currency + essence + fossil prices from poe.ninja for
    `league` (e.g. "Standard", or the current challenge league's name).
    Requires normal internet access.

    Returns a dict shaped like data/sample_prices.json's schema, ready to
    json.dump straight to disk.
    """
    out: dict[str, dict] = {
        "currency": _fetch_exchange_overview(league, "Currency", timeout),
        "essences": _fetch_exchange_overview(league, "Essence", timeout),
        "fossils": _fetch_exchange_overview(league, "Fossil", timeout),
        "bases": {},
    }
    out["currency"].setdefault("Chaos Orb", 1.0)

    out["_meta"] = {
        "description": f"Live poe.ninja snapshot for league {league!r}.",
        "unit": "chaos_equivalent",
        "source": f"poe.ninja API ({league})",
    }
    return out
