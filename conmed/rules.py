"""Applies a curated medication rule to one medication. This is the study's answer key in code.

The rules are data/rules/curated_rules.json (written by scripts/build_rules.py, where the format is explained): each
rule is an ordered list of clauses read from one real eligibility criterion, and the first clause that fits a
medication decides. The agents never see this file or the specs. They get the criterion text.

Statuses, for one medication under one trial:
  prohibited    a criterion forbids the medication as it is taken
  needs_review  a criterion leaves it to the sponsor or investigator, or a fact needed to decide is not on the list
  ok            no curated criterion restricts it
The fixed decision rule for a participant: any prohibited medication gives "violation"; otherwise any needs_review
gives "needs_review"; otherwise "clear".
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .knowledge import Catalog, catalog

RULES_PATH = Path(__file__).parent.parent / "data" / "rules" / "curated_rules.json"
STATUSES = ("ok", "needs_review", "prohibited")
DECISIONS = ("clear", "needs_review", "violation")
_RANK = {"ok": 0, "needs_review": 1, "prohibited": 2}


@dataclass
class Med:
    """One line of a medication list, as facts. `missing` names facts the list leaves out on purpose."""
    line: int
    product: str                    # catalog key
    ingredients: list[str]
    classes: list[str]
    route: str
    status: str                     # "ongoing", "stopped" or "single" (a vaccine or a one-time injection)
    daily_dose: float | None = None  # mg a day; None for as-needed, weekly or non-mg products, or when missing
    start: str | None = None        # ISO dates
    last: str | None = None         # the last dose, for stopped and single
    indication: str = ""
    written: str = ""               # the name as written on the list
    text: str = ""                  # the whole line
    missing: list[str] = field(default_factory=list)   # of "dose", "last_date", "start_date"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Outcome:
    status: str          # ok, needs_review or prohibited
    rule_id: str = ""
    criterion: str = ""
    why: str = ""
    clause: int = -1     # which clause decided
    missing: str = ""    # the fact that was needed and absent


def load_rules(path: Path = RULES_PATH) -> dict[str, dict[str, Any]]:
    """The curated trials by NCT id."""
    return {t["nct"]: t for t in json.loads(path.read_text(encoding="utf-8"))["trials"]}


def _days(later: str, earlier: str) -> int:
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def _matches(match: dict[str, Any], med: Med, cat: Catalog) -> bool:
    if "classes_any" in match and not set(match["classes_any"]) & set(med.classes):
        return False
    if "ingredients_any" in match and not set(match["ingredients_any"]) & set(med.ingredients):
        return False
    if "systemic" in match and cat.is_systemic(med.route) != match["systemic"]:
        return False
    for wanted in match.get("fda", []):
        rows = [row for name in med.ingredients for row in cat.fda_rows(name)]
        if not any(row["system"] == wanted["system"] and row["role"] == wanted["role"]
                   and (not wanted.get("strengths") or row["strength"] in wanted["strengths"]) for row in rows):
            return False
    return True


def _conditions(when: dict[str, Any], med: Med, reference: str, cat: Catalog) -> tuple[bool, str]:
    """(conditions hold, missing fact). A clause without within_days is about medications still being taken."""
    if "within_days" in when:
        if med.status != "ongoing":
            if med.last is None:
                return False, "last_date"
            if _days(reference, med.last) > when["within_days"]:
                return False, ""
    elif med.status != "ongoing":
        return False, ""
    if "duration_gt_days" in when:
        if med.start is None:
            return False, "start_date"
        if _days(reference, med.start) <= when["duration_gt_days"]:
            return False, ""
    dose_keys = [k for k in ("pred_eq_gt", "pred_eq_lte", "daily_dose_gt", "daily_dose_lte") if k in when]
    if dose_keys:
        if med.daily_dose is None:
            return False, "dose"
        equivalent = cat.prednisone_equivalent(med.ingredients[0], med.daily_dose)
        for key in dose_keys:
            value = equivalent if key.startswith("pred_eq") else med.daily_dose
            if value is None:
                return False, "dose"
            if key.endswith("_gt") and not value > when[key]:
                return False, ""
            if key.endswith("_lte") and not value <= when[key]:
                return False, ""
    return True, ""


def _conditions_decisive(when: dict[str, Any], med: Med, reference: str, cat: Catalog) -> tuple[bool, str]:
    """The same conditions, with a fact counted as missing only when the answer depends on it: every condition that
    can be checked holds, and one cannot be checked because the list leaves its fact out. If a recorded fact already
    rules the clause out (the dose is under the limit, say), an unrecorded start date changes nothing.

    `_conditions` above checks the window, then the duration, then the dose, and stops at the first fact that is not
    recorded, so it can ask for a start date that could not change the answer. The case files of the development and
    test sets were built with it and must stay as they are, so it is kept for their rules. No line of those two sets
    is answered differently by this function (tests/test_rules.py checks every line). Rules marked
    `missing_only_if_decisive` use this one: the constructed set (conmed/constructed.py)."""
    missing = ""
    if "within_days" in when:
        if med.status != "ongoing":
            if med.last is None:
                missing = "last_date"
            elif _days(reference, med.last) > when["within_days"]:
                return False, ""
    elif med.status != "ongoing":
        return False, ""
    if "duration_gt_days" in when:
        if med.start is None:
            missing = missing or "start_date"
        elif _days(reference, med.start) <= when["duration_gt_days"]:
            return False, ""
    equivalent = cat.prednisone_equivalent(med.ingredients[0], med.daily_dose) if med.daily_dose is not None else None
    for key in ("pred_eq_gt", "pred_eq_lte", "daily_dose_gt", "daily_dose_lte"):
        if key not in when:
            continue
        value = equivalent if key.startswith("pred_eq") else med.daily_dose
        if value is None:
            missing = missing or "dose"
        elif (key.endswith("_gt") and not value > when[key]) or (key.endswith("_lte") and not value <= when[key]):
            return False, ""
    return (False, missing) if missing else (True, "")


def apply_rule(rule: dict[str, Any], med: Med, reference: str, cat: Catalog | None = None) -> Outcome:
    """The first clause whose match and conditions fit decides. A fitting clause that needs a fact the list does not
    give sends the medication to a person."""
    cat = cat or catalog()
    conditions = _conditions_decisive if rule.get("missing_only_if_decisive") else _conditions
    for index, clause in enumerate(rule["clauses"]):
        if not _matches(clause["match"], med, cat):
            continue
        holds, missing = conditions(clause.get("when", {}), med, reference, cat)
        if missing:
            return Outcome("needs_review", rule["rule_id"], rule["criterion"], f"the list does not give the {missing.replace('_', ' ')}",
                           index, missing)
        if holds:
            status = {"prohibited": "prohibited", "review": "needs_review", "allowed": "ok"}[clause["outcome"]]
            return Outcome(status, rule["rule_id"], rule["criterion"], clause.get("why", ""), index)
    return Outcome("ok")


def apply_trial(trial: dict[str, Any], med: Med, reference: str, cat: Catalog | None = None) -> Outcome:
    """The strictest outcome over the trial's curated rules."""
    worst = Outcome("ok")
    for rule in trial["rules"]:
        outcome = apply_rule(rule, med, reference, cat)
        if _RANK[outcome.status] > _RANK[worst.status]:
            worst = outcome
    return worst


def decide(statuses: list[str]) -> str:
    """The fixed decision rule for a participant."""
    if "prohibited" in statuses:
        return "violation"
    return "needs_review" if "needs_review" in statuses else "clear"


def worst(statuses: list[str]) -> str:
    return max(statuses, key=lambda s: _RANK.get(s, 0)) if statuses else "ok"
