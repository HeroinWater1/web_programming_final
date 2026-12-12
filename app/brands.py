import json
from pathlib import Path


BRANDS = Path(__file__).resolve().parents[1] / "brands"
CATALOG = json.loads((BRANDS / "catalog.json").read_text(encoding="utf-8-sig"))
BRAND_KEYS = frozenset(brand["key"] for brand in CATALOG)


def normalize(name: str) -> str:
    return " ".join(name.casefold().split())


def recognize_brand(name: str) -> str | None:
    normalized = normalize(name)
    keys = {
        brand["key"]
        for brand in CATALOG
        if any(normalize(alias) == normalized for alias in (brand["name"], *brand["aliases"]))
    }
    return keys.pop() if len(keys) == 1 else None
