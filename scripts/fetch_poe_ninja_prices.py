#!/usr/bin/env python3
"""Fetch a live currency/essence/fossil price snapshot from poe.ninja and
save it in the schema poe1crafter.pricing.PriceBook expects.

This project's dev sandbox blocks outbound requests to poe.ninja, so
data/sample_prices.json ships as a hand-authored, clearly-labeled
placeholder. Run this script from an environment with normal internet
access to get real data:

    python scripts/fetch_poe_ninja_prices.py Standard
    python scripts/fetch_poe_ninja_prices.py Settlers --out data/prices_settlers.json

Then point the scanner/CLI at the resulting file instead of the sample.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

from poe1crafter.pricing import fetch_poe_ninja_snapshot  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("league", help='PoE league name, e.g. "Standard" or the current challenge league')
    parser.add_argument("--out", default=None, help="output path (default: data/sample_prices.json)")
    args = parser.parse_args()

    out_path = pathlib.Path(args.out) if args.out else (
        pathlib.Path(__file__).resolve().parent.parent / "data" / "sample_prices.json"
    )
    print(f"fetching poe.ninja prices for league {args.league!r}...")
    snapshot = fetch_poe_ninja_snapshot(args.league)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    n = sum(len(v) for k, v in snapshot.items() if k != "_meta")
    print(f"wrote {n} prices to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
