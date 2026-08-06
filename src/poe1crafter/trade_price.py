"""Real sell-price estimates via the official pathofexile.com trade API.

No login is required for read-only search/fetch -- this is exactly what
browsing trade.pathofexile.com anonymously does, and the API confirms it
(no auth header needed, see the exploration in this project's commit
history). Never put account credentials anywhere near this project: they
are not needed and should never be pasted into a chat, a config file, or
anything else that might persist them.

Flow, mirroring how a human price-checks an item:
1. `data/stats` lists every filterable stat as {id, text}, with the same
   "+# to maximum Life" template format this project's own
   `build_import.MOD_TEXT_TO_STAT_ID` already uses -- so a recipe's
   targets map to trade filter ids via that shared text, no separate
   table to maintain.
2. POST a search (base item type + one "at least this good" stat filter
   per target, floor value = the worst-acceptable tier's minimum roll)
   to get matching listing ids.
3. GET fetch a handful of those listings, read `listing.price`, convert
   to chaos via the same PriceBook used for currency costs elsewhere in
   this project.

Be a good citizen: the trade-search endpoint's IP rate limit is roughly
5 requests / 10s before a 60s penalty (see x-rate-limit-ip response
header), so this throttles itself and is meant for occasionally
refreshing recipe.json's sell price estimates, not for calling on every
`poe1craft scan`.
"""

from __future__ import annotations

import json
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .affix_pool import eligible_mods
from .build_import import MOD_TEXT_TO_STAT_ID, USER_AGENT
from .data_loader import RePoEData
from .pricing import PriceBook

TRADE_SEARCH_URL = "https://www.pathofexile.com/api/trade/search/{league}"
TRADE_FETCH_URL = "https://www.pathofexile.com/api/trade/fetch/{ids}"
TRADE_STATS_URL = "https://www.pathofexile.com/api/trade/data/stats"
TRADE_SITE_URL = "https://www.pathofexile.com/trade/search/{league}/{search_id}"

# Trade listing currency short code -> this project's PriceBook currency
# name, so a listing's price can be converted to the same chaos-equivalent
# unit everything else in this project uses. Not exhaustive -- an
# unrecognized code just makes that one listing unusable, not an error.
TRADE_CURRENCY_TO_PRICEBOOK = {
    "chaos": "Chaos Orb",
    "divine": "Divine Orb",
    "exalted": "Exalted Orb",
    "exa": "Exalted Orb",
    "alch": "Orb of Alchemy",
    "alt": "Orb of Alteration",
    "aug": "Orb of Augmentation",
    "transmute": "Orb of Transmutation",
    "regal": "Regal Orb",
    "chance": "Orb of Chance",
    "vaal": "Vaal Orb",
    "scour": "Orb of Scouring",
    "blessed": "Blessed Orb",
    "annul": "Orb of Annulment",
    "fuse": "Orb of Fusing",
    "jewellers": "Orb of Fusing",  # trade code for Jeweller's Orb overlaps historically; unpriced in our book either way
    "mirror": "Mirror of Kalandra",
}


@dataclass
class TradePriceEstimate:
    chaos_price: float
    n_listings_total: int
    sample_prices_chaos: list[float]
    search_url: str


_stat_text_index_cache: dict[str, str] | None = None


def _load_trade_stat_text_index(timeout: float = 20.0) -> dict[str, str]:
    """normalized "+# to maximum life"-style template -> trade stat filter
    id, for every `type: "explicit"` entry. Cached for the process
    lifetime -- this is a ~2MB response that never changes within a
    session's worth of recipe generation."""
    global _stat_text_index_cache
    if _stat_text_index_cache is not None:
        return _stat_text_index_cache

    req = urllib.request.Request(TRADE_STATS_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)

    index: dict[str, str] = {}
    for group in data.get("result", []):
        for entry in group.get("entries", []):
            if entry.get("type") != "explicit":
                continue
            key = entry["text"].strip().lower()
            index.setdefault(key, entry["id"])
    _stat_text_index_cache = index
    return index


# Reverse of build_import.MOD_TEXT_TO_STAT_ID (repoe stat id -> normalized
# text), so a RecipeTarget's group can be turned back into the text
# template needed to look up a trade filter id.
_REPOE_STAT_ID_TO_TEXT = {v: k for k, v in MOD_TEXT_TO_STAT_ID.items()}


def _trade_filter_for_target(
    data: RePoEData, base_item, item_level: int, side: str, group: str, n_tiers: int,
    stat_index: dict[str, str],
) -> dict | None:
    """One RecipeTarget -> a trade `stats` filter with a "min" floor set to
    the worst tier still inside the accepted n_tiers range, or None if the
    group isn't in this project's mod-text vocabulary or has no trade
    filter counterpart."""
    pool = eligible_mods(data, base_item, item_level, side)
    tiers = sorted(
        (wm for wm in pool if group in wm.mod.groups and len(wm.mod.stats) == 1),
        key=lambda wm: -wm.mod.required_level,
    )
    if not tiers:
        return None
    worst_acceptable = tiers[min(n_tiers, len(tiers)) - 1]
    stat_id = worst_acceptable.mod.stats[0]["id"]
    text = _REPOE_STAT_ID_TO_TEXT.get(stat_id)
    if text is None:
        return None
    trade_stat_id = stat_index.get(text)
    if trade_stat_id is None:
        return None
    floor_value = worst_acceptable.mod.stats[0]["min"]
    return {"id": trade_stat_id, "value": {"min": floor_value}, "disabled": False}


def estimate_sell_price_from_trade(
    league: str,
    data: RePoEData,
    price_book: PriceBook,
    base_item,
    item_level: int,
    targets: list,  # RecipeTarget-like: .side, .group, .n_tiers
    max_listings: int = 10,
    request_delay: float = 2.0,
    timeout: float = 20.0,
) -> TradePriceEstimate | None:
    """Search live trade listings matching `targets` (each "at least this
    good", same semantics as the crafting model) and return a
    chaos-equivalent price estimate from the cheapest currently-listed
    comps, or None if no filter could be built or nothing is listed."""
    stat_index = _load_trade_stat_text_index(timeout=timeout)

    filters = []
    for t in targets:
        f = _trade_filter_for_target(data, base_item, item_level, t.side, t.group, t.n_tiers, stat_index)
        if f is None:
            return None
        filters.append(f)

    query = {
        "query": {
            "status": {"option": "online"},
            "type": base_item.name,
            "stats": [{"type": "and", "filters": filters}],
        },
        "sort": {"price": "asc"},
    }
    body = json.dumps(query).encode("utf-8")
    req = urllib.request.Request(
        TRADE_SEARCH_URL.format(league=urllib.parse.quote(league)),
        data=body, headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            search_result = json.load(resp)
    except urllib.error.HTTPError:
        return None

    result_ids = search_result.get("result", [])
    if not result_ids:
        return None
    search_id = search_result["id"]

    time.sleep(request_delay)
    ids_param = ",".join(result_ids[:max_listings])
    fetch_req = urllib.request.Request(
        TRADE_FETCH_URL.format(ids=ids_param) + f"?query={search_id}",
        headers={"User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(fetch_req, timeout=timeout) as resp:
        fetch_result = json.load(resp)

    chaos_prices = []
    for entry in fetch_result.get("result", []) or []:
        if entry is None:
            continue
        price = entry.get("listing", {}).get("price")
        if not price or price.get("amount") is None:
            continue
        currency_name = TRADE_CURRENCY_TO_PRICEBOOK.get(price.get("currency", ""))
        if currency_name is None:
            continue
        rate = price_book.get(currency_name, 0.0)
        if rate <= 0:
            continue
        chaos_prices.append(price["amount"] * rate)

    if not chaos_prices:
        return None

    return TradePriceEstimate(
        chaos_price=round(statistics.median(chaos_prices), 1),
        n_listings_total=len(result_ids),
        sample_prices_chaos=[round(p, 1) for p in chaos_prices],
        search_url=TRADE_SITE_URL.format(league=urllib.parse.quote(league), search_id=search_id),
    )
