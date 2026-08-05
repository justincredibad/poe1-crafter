#!/usr/bin/env python3
"""Re-download the RePoE game-data snapshot used by poe1crafter.

RePoE (https://github.com/brather1ng/RePoE) mirrors Path of Exile's game
data (mods, base items, essences, fossils, tags, ...) as JSON, extracted
from the game client. This script pulls the files this project depends on
into data/repoe/ so the affix-pool model can be rebuilt against a fresher
snapshot when GGP updates mod pools/weights.

Usage:
    python scripts/fetch_repoe_data.py
"""

from __future__ import annotations

import pathlib
import sys
import urllib.request

BASE_URL = "https://raw.githubusercontent.com/brather1ng/RePoE/master/RePoE/data"
FILES = [
    "mods.min.json",
    "base_items.min.json",
    "essences.min.json",
    "fossils.min.json",
    "tags.min.json",
    "mod_types.min.json",
    "crafting_bench_options.min.json",
    "item_classes.min.json",
    "stats.min.json",
]

DEST = pathlib.Path(__file__).resolve().parent.parent / "data" / "repoe"


def main() -> int:
    DEST.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        url = f"{BASE_URL}/{name}"
        dest = DEST / name
        print(f"fetching {url} -> {dest}")
        with urllib.request.urlopen(url, timeout=30) as resp:
            if resp.status != 200:
                print(f"  FAILED: HTTP {resp.status}", file=sys.stderr)
                return 1
            dest.write_bytes(resp.read())
    print("done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
