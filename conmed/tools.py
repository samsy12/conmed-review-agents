"""The lookup tools the agents can call, and the receipts of what they called.

Every tool reads the drug reference in conmed/knowledge (a snapshot built from public FDA and CDC pages), so a run is
the same every time and needs no network. Each agent gets a Toolbox with only the tools its role needs. The Toolbox
keeps a receipt of every call (name, arguments, result); the code checks in conmed/verify.py test alerts against those
receipts, and a short form of each receipt is stored with the review (compact).
"""

from __future__ import annotations

import threading
from datetime import date
from typing import Any

from .knowledge import Catalog, catalog

CLASS_NAMES = {
    "non_live_vaccine": "non-live vaccine (inactivated, recombinant or mRNA)", "live_vaccine": "live vaccine",
    "g_csf": "G-CSF (granulocyte colony-stimulating factor)", "anti_tnf": "anti-TNF agent",
    "p2y12_inhibitor": "P2Y12 inhibitor", "nsaid": "NSAID", "mtor_inhibitor": "mTOR inhibitor", "h2_blocker": "H2 blocker",
    "factor_xa_inhibitor": "factor Xa inhibitor", "vitamin_k_antagonist": "vitamin K antagonist (coumarin derivative)",
    "ace_inhibitor": "ACE inhibitor", "vitamin_or_mineral": "vitamin or mineral supplement",
    "erythropoiesis_stimulating_agent": "erythropoiesis-stimulating agent (erythropoietin)",
    "low_molecular_weight_heparin": "low molecular weight heparin",
}


def class_name(key: str) -> str:
    return CLASS_NAMES.get(key, key.replace("_", " "))


def _function(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required, "additionalProperties": False}}}


SCHEMAS = {
    "lookup_medication": _function(
        "lookup_medication",
        "Find a medication by a name as written on a list: a brand, a generic name, an abbreviation or a misspelling. "
        "Returns the active ingredients, the route and whether the product acts on the whole body (systemic). Pass the "
        "words that describe the product (for example 'hydrocortisone 1% cream'), since one ingredient can come as "
        "several products.",
        {"name": {"type": "string", "description": "the medication as written, with words about its form if any"}}, ["name"]),
    "drug_facts": _function(
        "drug_facts",
        "Facts about one active ingredient from the reference: its drug classes, and its rows in FDA's table of examples "
        "of CYP enzyme and transporter inhibitors and inducers (with strength: strong, moderate or weak).",
        {"ingredient": {"type": "string", "description": "generic name of one active ingredient"}}, ["ingredient"]),
    "prednisone_equivalent": _function(
        "prednisone_equivalent",
        "Convert a daily dose of an oral or injected corticosteroid to milligrams of prednisone a day.",
        {"ingredient": {"type": "string"}, "mg_per_day": {"type": "number", "description": "total milligrams a day"}},
        ["ingredient", "mg_per_day"]),
    "days_before_reference": _function(
        "days_before_reference",
        "Count the days from a date to the reference date of this participant.",
        {"date": {"type": "string", "description": "YYYY-MM-DD"}}, ["date"]),
}
ALL_TOOLS = tuple(SCHEMAS)


class Toolbox:
    """The tools one agent may call for one participant, with receipts."""

    def __init__(self, names: tuple[str, ...] | list[str], reference_date: str, cat: Catalog | None = None,
                 receipts: list[dict[str, Any]] | None = None, owner: str = ""):
        unknown = set(names) - set(SCHEMAS)
        if unknown:
            raise ValueError(f"unknown tools: {sorted(unknown)}")
        self.names = tuple(names)
        self.reference_date = reference_date
        self.cat = cat or catalog()
        self.receipts: list[dict[str, Any]] = receipts if receipts is not None else []
        self.owner = owner
        self._lock = threading.Lock()

    @property
    def schemas(self) -> list[dict[str, Any]]:
        return [SCHEMAS[name] for name in self.names]

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run a tool. A bad call returns {"error": ...} for the model to read; it never raises."""
        if name not in self.names:
            result: dict[str, Any] = {"error": f"{name} is not one of your tools: {', '.join(self.names) or 'none'}"}
        else:
            try:
                result = getattr(self, f"_{name}")(**(args or {}))
            except (TypeError, ValueError) as exc:
                result = {"error": f"bad arguments for {name}: {exc}"}
        with self._lock:
            self.receipts.append({"n": len(self.receipts) + 1, "agent": self.owner, "tool": name, "args": args, "result": result})
        return result

    # --- the tools ---------------------------------------------------------------------------------------------

    def _lookup_medication(self, name: str) -> dict[str, Any]:
        matches = self.cat.find(str(name))
        if not matches:
            return {"query": name, "matches": [], "note": "Not in the reference. Do not guess what it is; say that it could not be identified."}
        return {"query": name, "matches": [{
            "ingredients": p["ingredients"], "generic_name": p["generic"], "brand_names": p["brands"], "route": p["route"],
            "systemic": self.cat.is_systemic(p["route"]), "kind": p["kind"]} for p in matches]}

    def _drug_facts(self, ingredient: str) -> dict[str, Any]:
        names = self.cat.canonical([str(ingredient)])   # a salt, a brand or another name of a single-ingredient product
        if len(names) != 1 or names[0] not in self.cat.ingredients:
            return {"ingredient": ingredient, "found": False,
                    "note": "Not in the reference under that name. Use lookup_medication to find the ingredient names."}
        key = names[0]
        entry = self.cat.ingredients[key]
        rows = [{"system": r["system"], "role": r["role"], **({"strength": r["strength"]} if r["strength"] else {})}
                for r in entry["fda_table"]]
        if rows:
            note = "Rows of FDA's table of examples for this ingredient."
        elif entry["fda_table_checked"]:
            note = "FDA's table of examples has no inhibitor or inducer row for this ingredient."
        else:
            note = "This ingredient was not looked up in FDA's table."
        facts = {"ingredient": key, "found": True, "classes": [class_name(c) for c in self.cat.classes_of(key)],
                 "fda_interaction_table": rows, "fda_note": note}
        if "mg_equal_to_5_mg_prednisone" in entry:
            facts["corticosteroid_equivalence"] = f"{entry['mg_equal_to_5_mg_prednisone']:g} mg equals 5 mg of prednisone (oral or injected)"
        return facts

    def _prednisone_equivalent(self, ingredient: str, mg_per_day: float) -> dict[str, Any]:
        value = self.cat.prednisone_equivalent(str(ingredient).strip().lower(), float(mg_per_day))
        if value is None:
            return {"error": f"no prednisone equivalent for {ingredient}: it is not an oral or injected glucocorticoid in the reference"}
        return {"ingredient": ingredient, "mg_per_day": mg_per_day, "prednisone_mg_per_day": value}

    def _days_before_reference(self, date: str) -> dict[str, Any]:  # noqa: A002 - the tool's argument is called "date"
        from datetime import date as _date

        given = _date.fromisoformat(str(date).strip())
        days = (_date.fromisoformat(self.reference_date) - given).days
        return {"date": given.isoformat(), "reference_date": self.reference_date, "days_before_reference": days}


def compact(receipt: dict[str, Any]) -> dict[str, Any]:
    """A receipt short enough to store with every review: who asked what, and the part of the answer that an alert can
    rest on. The code checks give the same verdict on the short form as on the full one."""
    result = receipt.get("result") if isinstance(receipt.get("result"), dict) else {}
    tool = receipt.get("tool")
    if "error" in result:
        short: dict[str, Any] = {"error": str(result["error"])[:160]}
    elif tool == "lookup_medication":
        short = {"matches": [{k: m.get(k) for k in ("ingredients", "route", "systemic", "kind")} for m in result.get("matches", [])]}
    elif tool == "drug_facts":
        short = {k: result[k] for k in ("ingredient", "found", "classes", "fda_interaction_table") if k in result}
    else:
        short = {k: result[k] for k in ("prednisone_mg_per_day", "days_before_reference") if k in result}
    return {**{k: receipt[k] for k in ("agent", "tool", "args") if k in receipt}, "result": short}


def days_between(reference: str, earlier: str) -> int:
    return (date.fromisoformat(reference) - date.fromisoformat(earlier)).days
