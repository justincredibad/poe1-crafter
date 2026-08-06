#!/usr/bin/env python3
"""Fetch a live currency/essence/fossil price snapshot from poe.ninja and
save it in the schema poe1crafter.pricing.PriceBook expects.

Writes to data/prices_live.json by default -- once that file exists, the
CLI and web GUI prefer it automatically over the illustrative
data/sample_prices.json placeholder (see pricing.DEFAULT_PRICES_PATH).
Re-run this periodically (prices drift, especially early in a league) or
whenever the league changes:

    python scripts/fetch_poe_ninja_prices.py Standard
    python scripts/fetch_poe_ninja_prices.py Settlers --out data/prices_settlers.json
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

from poe1crafter.pricing import LIVE_PRICES_PATH, fetch_poe_ninja_snapshot  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("league", help='PoE league name, e.g. "Standard" or the current challenge league')
    parser.add_argument("--out", default=None, help=f"output path (default: {LIVE_PRICES_PATH})")
    args = parser.parse_args()

    out_path = pathlib.Path(args.out) if args.out else LIVE_PRICES_PATH
    print(f"fetching poe.ninja prices for league {args.league!r}...")
    snapshot = fetch_poe_ninja_snapshot(args.league)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    n = sum(len(v) for k, v in snapshot.items() if k != "_meta")
    print(f"wrote {n} prices to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
