"""Loads and indexes the RePoE game-data snapshot (data/repoe/*.json).

RePoE (https://github.com/brather1ng/RePoE) extracts Path of Exile's mod
pool, base items, essences and fossils straight from the game client, so
the weights used here are the game's real spawn weights rather than
guesses.
"""

from __future__ import annotations

import functools
import json
import pathlib
from dataclasses import dataclass, field

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
DATA_DIR = REPO_ROOT / "data" / "repoe"


def _load(name: str) -> dict:
    path = DATA_DIR / name
    if not path.exists():
        raise FileNotFoundError(
            f"Missing RePoE data file {path}. Run scripts/fetch_repoe_data.py "
            "to download the game-data snapshot."
        )
    with path.open(encoding="utf-8") as f:
        return json.load(f)


@dataclass(frozen=True)
class ModDef:
    id: str
    name: str
    domain: str
    generation_type: str
    groups: tuple[str, ...]
    required_level: int
    spawn_weights: tuple[tuple[str, int], ...]
    generation_weights: tuple[tuple[str, int], ...]
    stats: tuple[dict, ...]
    is_essence_only: bool
    adds_tags: tuple[str, ...]
    implicit_tags: tuple[str, ...]

    def stat_summary(self) -> str:
        parts = []
        for s in self.stats:
            lo, hi = s.get("min"), s.get("max")
            parts.append(f"{s['id']}[{lo},{hi}]")
        return ", ".join(parts)


@dataclass(frozen=True)
class BaseItemDef:
    key: str
    name: str
    item_class: str
    domain: str
    drop_level: int
    tags: frozenset[str]
    implicits: tuple[str, ...]


def _mod_from_json(mod_id: str, raw: dict) -> ModDef:
    return ModDef(
        id=mod_id,
        name=raw.get("name", ""),
        domain=raw["domain"],
        generation_type=raw["generation_type"],
        groups=tuple(raw.get("groups", [])),
        required_level=raw.get("required_level", 0) or 0,
        spawn_weights=tuple((w["tag"], w["weight"]) for w in raw.get("spawn_weights", [])),
        generation_weights=tuple((w["tag"], w["weight"]) for w in raw.get("generation_weights", [])),
        stats=tuple(raw.get("stats", [])),
        is_essence_only=bool(raw.get("is_essence_only", False)),
        adds_tags=tuple(raw.get("adds_tags", [])),
        implicit_tags=tuple(raw.get("implicit_tags", [])),
    )


def _base_item_from_json(key: str, raw: dict) -> BaseItemDef:
    return BaseItemDef(
        key=key,
        name=raw.get("name", ""),
        item_class=raw.get("item_class", ""),
        domain=raw.get("domain", "item"),
        drop_level=raw.get("drop_level", 0) or 0,
        tags=frozenset(raw.get("tags", [])),
        implicits=tuple(raw.get("implicits", []) or []),
    )


@dataclass
class RePoEData:
    mods: dict[str, ModDef] = field(default_factory=dict)
    base_items: dict[str, BaseItemDef] = field(default_factory=dict)
    essences: dict = field(default_factory=dict)
    fossils: dict = field(default_factory=dict)
    tags: dict = field(default_factory=dict)
    mod_types: dict = field(default_factory=dict)

    def find_base_items_by_name(self, name: str) -> list[BaseItemDef]:
        name_l = name.lower()
        return [b for b in self.base_items.values() if b.name.lower() == name_l]

    def base_item(self, name: str) -> BaseItemDef:
        matches = self.find_base_items_by_name(name)
        if not matches:
            raise KeyError(f"No base item named {name!r}")
        released = [m for m in matches if m.domain == "item"]
        return (released or matches)[0]

    def mods_by_group(self, group: str) -> list[ModDef]:
        return [m for m in self.mods.values() if group in m.groups]


@functools.lru_cache(maxsize=1)
def load() -> RePoEData:
    mods_raw = _load("mods.min.json")
    base_items_raw = _load("base_items.min.json")
    essences_raw = _load("essences.min.json")
    fossils_raw = _load("fossils.min.json")
    tags_raw = _load("tags.min.json")
    mod_types_raw = _load("mod_types.min.json")

    mods = {k: _mod_from_json(k, v) for k, v in mods_raw.items()}
    base_items = {k: _base_item_from_json(k, v) for k, v in base_items_raw.items()}

    return RePoEData(
        mods=mods,
        base_items=base_items,
        essences=essences_raw,
        fossils=fossils_raw,
        tags=tags_raw,
        mod_types=mod_types_raw,
    )
