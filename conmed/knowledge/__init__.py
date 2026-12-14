"""Drug knowledge for the lookup tools and the answer key: products, classes, rows of FDA's interaction table and
corticosteroid equivalents. The data is conmed/knowledge/catalog.json, built by scripts/build_knowledge.py from the
public sources named there. It is small reference data for a research prototype, not a clinical resource."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).parent / "catalog.json"

# Words on a medication line that say how a product is given, for telling apart products of one ingredient.
_ROUTE_HINTS = {
    "topical": r"\b(cream|ointment|lotion|topical|to the (rash|skin|wound|affected))",
    "intranasal": r"\b(nasal|nostril|nose)\b",
    "inhaled": r"\b(inhal\w*|puffs?|hfa|flexhaler)\b",
    "intra-articular": r"\b(intra-?articular|into the (right|left)? ?(knee|shoulder|hip|joint)|joint injection)",
}


class Catalog:
    def __init__(self, data: dict[str, Any]):
        self.data = data
        self.products: list[dict[str, Any]] = data["products"]
        self.by_key = {p["key"]: p for p in self.products}
        self.ingredients: dict[str, dict[str, Any]] = data["ingredients"]
        self.systemic_routes = set(data["systemic_routes"])
        self._names: list[tuple[str, dict[str, Any]]] = []
        for product in self.products:
            for name in self.names_of(product):
                self._names.append((name.lower(), product))
        self._names.sort(key=lambda item: -len(item[0]))
        self._words = [(tuple(_words(name)), product) for name, product in self._names]

    @staticmethod
    def names_of(product: dict[str, Any]) -> list[str]:
        """Every way this product can be written: generic and other names, brands, known misspellings, ingredients."""
        names = [product["generic"], *product["other_names"], *product["brands"], *product["typos"], *product["ingredients"]]
        return list(dict.fromkeys(n for n in names if n))

    def find(self, text: str) -> list[dict[str, Any]]:
        """The products a name or a medication line refers to. The longest matching name wins; when one ingredient
        comes as several products, words about the route narrow them down, and oral is the default. If no name is
        found as written, a name whose words are all there in another order counts ("flu vaccine nasal spray")."""
        lowered = text.lower()
        best, matches = 0, []
        for name, product in self._names:
            if len(name) < best:
                break
            if re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", lowered):
                best = len(name)
                if product not in matches:
                    matches.append(product)
        if not matches:
            matches = self._find_by_words(lowered)
        if len(matches) > 1:
            for route, pattern in _ROUTE_HINTS.items():
                if re.search(pattern, lowered):
                    narrowed = [p for p in matches if p["route"] == route]
                    if narrowed:
                        return narrowed
            oral = [p for p in matches if p["route"] == "oral"]
            if len(oral) == 1 and not any(re.search(pattern, lowered) for pattern in _ROUTE_HINTS.values()):
                return oral
        return matches

    def _find_by_words(self, lowered: str) -> list[dict[str, Any]]:
        """Products with a name of two or more words that are all in the text, in any order. Most words wins."""
        given = set(_words(lowered))
        best, matches = 0, []
        for words, product in self._words:
            if len(words) < max(2, best) or not set(words) <= given:
                continue
            if len(words) > best:
                best, matches = len(words), []
            if product not in matches:
                matches.append(product)
        return matches

    def is_systemic(self, route: str) -> bool:
        return route in self.systemic_routes

    def canonical(self, names: list[str]) -> list[str]:
        """Ingredient names as the reference writes them, so that "metoprolol succinate", "Lopressor" and "metoprolol"
        compare as equal. A name the reference does not know is kept as written, in lower case."""
        out: list[str] = []
        for name in names:
            key = str(name).strip().lower()
            if not key:
                continue
            found = [key] if key in self.ingredients else []
            if not found:
                same = {tuple(p["ingredients"]) for p in self.find(key)}
                found = list(next(iter(same))) if len(same) == 1 else [key]
            out += [item for item in found if item not in out]
        return out

    def classes_of(self, ingredient: str) -> list[str]:
        """The classes of every product that contains this ingredient."""
        found: list[str] = []
        for product in self.products:
            if ingredient.lower() in product["ingredients"]:
                found += [c for c in product["classes"] if c not in found]
        return found

    def fda_rows(self, ingredient: str) -> list[dict[str, str]]:
        return list(self.ingredients.get(ingredient.lower(), {}).get("fda_table", []))

    def fda_checked(self, ingredient: str) -> bool:
        return bool(self.ingredients.get(ingredient.lower(), {}).get("fda_table_checked"))

    def prednisone_equivalent(self, ingredient: str, mg_per_day: float) -> float | None:
        """Milligrams of prednisone a day with the same glucocorticoid effect, for oral or injected steroids."""
        equal_to_5 = self.ingredients.get(ingredient.lower(), {}).get("mg_equal_to_5_mg_prednisone")
        return None if not equal_to_5 else round(mg_per_day * 5 / equal_to_5, 2)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    return Catalog(json.loads(CATALOG_PATH.read_text(encoding="utf-8")))
