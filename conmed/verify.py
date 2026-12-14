"""The team's code checks: no alert without a receipt, no escalation without a basis. Plain code, no model.

A checker's "prohibited" stands only if code can trace it. Five checks, each exact:
  1. quote    the evidence is made of the criterion's own words;
  2. lookup   the checker looked the drug up in the reference during this run, or the criterion names the drug;
  3. table    if the quoted words name an enzyme or a transporter (CYP3A, P-gp, ...), the lookup's rows of FDA's
              table list the drug that way: the system, inhibitor or inducer, and the strength the criterion asks for;
  4. route    if the quoted words speak of systemic use, the medication agent did not record the product as a cream,
              a spray, an inhaler or a joint injection;
  5. numbers  a prednisone equivalent or a day count the checker states matches what code computes from the
              medication agent's facts.

A checker's "needs_review" must name its basis, one of two:
  discretion    the criterion leaves the medication to a person, and the checker quotes those words;
  not_recorded  the list marks a dose or a date on that line as "not recorded".

The checks run twice. First inside each checker, as a guardrail on its answer (conmed/agents.py: check_rule): what
fails goes back to the checker once, with the reason, so that it can correct a quote or do the lookup it skipped.
Then at the end, as a gate on the merged answer (verify, below): an alert that still fails is not thrown away. It is
sent to a person (needs_review) with the reason. So the code can turn an unsupported "prohibited" into a question,
but it can never clear a medication and never raise an alert of its own. What this costs and what it repairs is
measured in conmed/evaluate.py.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from .criteria import Criteria
from .knowledge import Catalog, catalog
from .tools import days_between

MIN_QUOTE = 12      # letters and digits an evidence must have to count as a quote
MIN_BLOCK = 6       # shorter runs shared with the criterion do not count: they match by chance
MIN_COVERED = 0.85  # share of the evidence that must be the criterion's words, in the criterion's order
BASES = ("discretion", "not_recorded")

# How criteria write the enzymes and transporters of FDA's table.
SYSTEMS = {
    "CYP3A": r"cyp\s*-?\s*3a|p-?450\s*3a", "CYP2C8": r"cyp\s*-?\s*2c8", "CYP2C9": r"cyp\s*-?\s*2c9",
    "CYP2C19": r"cyp\s*-?\s*2c19", "CYP2D6": r"cyp\s*-?\s*2d6", "CYP1A2": r"cyp\s*-?\s*1a2", "CYP2B6": r"cyp\s*-?\s*2b6",
    "P-gp": r"\bp-?\s?gp\b|p-?\s?glycoprotein", "BCRP": r"\bbcrp\b|breast cancer resistance protein",
    "OATP1B1": r"oatp\s*1b1", "OATP1B3": r"oatp\s*1b3", "OCT2": r"\boct\s*2\b", "MATE1": r"\bmate\s*-?1\b", "MATE2-K": r"\bmate\s*-?2",
}
ROLES = {"inhibitor": r"inhibit", "inducer": r"induc"}
STRENGTHS = {"strong": r"\b(strong|potent)", "moderate": r"\bmoderate", "weak": r"\b(weak|mild)"}
LOCAL_WORDS = r"topical|inhal|nasal|ophthalm|eye drop|intra-?articular|\blocal|cream|ointment"
LOOKUP_TOOLS = ("drug_facts", "prednisone_equivalent")   # the lookups that tell what a drug is


def _compact(text: str) -> str:
    """Letters and digits only, so that spacing, punctuation and symbols cannot make a true quote fail."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def quote_found(evidence: str, criterion_text: str) -> bool:
    """True if the evidence is made of the criterion's words: at least 85% of it lies in runs that the criterion has,
    in the same order. A quote that skips words or is stitched from two places passes; a paraphrase does not."""
    quote, text = _compact(evidence), _compact(criterion_text)
    if len(quote) < min(MIN_QUOTE, len(text)):   # a criterion shorter than the minimum may be quoted whole
        return False
    if quote in text:
        return True
    blocks = SequenceMatcher(None, quote, text, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= MIN_BLOCK) >= MIN_COVERED * len(quote)


def _words(vocabulary: dict[str, str], text: str) -> set[str]:
    return {name for name, pattern in vocabulary.items() if re.search(pattern, text.lower())}


def reference_lookups(ingredients: list[str], receipts: list[dict[str, Any]], cat: Catalog | None = None
                      ) -> tuple[bool, list[dict[str, Any]]]:
    """(the drug was looked up in the reference during this run; the drug_facts results among those lookups).

    A lookup counts if it succeeded and was made for one of these ingredients, under any name the reference knows
    (a salt or a brand). drug_facts and prednisone_equivalent both count: each answers only for a drug the reference
    has. lookup_medication does not: it says what a product is, not what class it belongs to."""
    cat = cat or catalog()
    wanted = set(cat.canonical(ingredients))
    looked_up, facts = False, []
    for receipt in receipts:
        result = receipt.get("result")
        if receipt.get("tool") not in LOOKUP_TOOLS or not isinstance(result, dict) or "error" in result:
            continue
        if receipt["tool"] == "drug_facts" and not result.get("found"):
            continue
        asked = [str((receipt.get("args") or {}).get("ingredient", "")), str(result.get("ingredient", ""))]
        if not wanted & set(cat.canonical(asked)):
            continue
        looked_up = True
        if receipt["tool"] == "drug_facts":
            facts.append(result)
    return looked_up, facts


def _table_problem(evidence: str, criterion_text: str, ingredients: list[str], facts: list[dict[str, Any]]) -> str | None:
    """Check 3. None if the quote names no enzyme or transporter, or if a looked-up row fits what the criterion asks."""
    if not _words(SYSTEMS, evidence):
        return None
    systems, roles, strengths = _words(SYSTEMS, criterion_text), _words(ROLES, criterion_text), _words(STRENGTHS, criterion_text)
    if not roles:
        return None   # a criterion about substrates, for which the reference has no rows
    rows = [row for result in facts for row in result.get("fda_interaction_table", [])]
    fits = [r for r in rows if r.get("system") in systems and r.get("role") in roles
            and (not strengths or not r.get("strength") or r["strength"] in strengths)]
    if fits:
        return None
    wanted = " or ".join(sorted(strengths)) + " " if strengths else ""
    return (f"FDA's table, as looked up with drug_facts, does not list {', '.join(ingredients)} as a {wanted}"
            f"{' or '.join(sorted(roles))} of {', '.join(sorted(systems))}")


def alert_problems(entry: dict[str, Any], criterion_text: str | None, med: dict[str, Any], receipts: list[dict[str, Any]],
                   reference: str, cat: Catalog | None = None) -> list[tuple[str, str]]:
    """What code cannot trace in one "prohibited": a list of (check, what is wrong), empty if the alert stands.

    entry: line, evidence and numbers as the checker gave them. med: the medication agent's facts for that line.
    receipts: the lookups the alert may rest on."""
    cat = cat or catalog()
    problems: list[tuple[str, str]] = []
    evidence = str(entry.get("evidence") or "")
    text = criterion_text or ""
    ingredients = cat.canonical([i for i in med.get("ingredients", []) if i])
    if criterion_text is None:
        problems.append(("quote", "the criterion it cites is not in the trial"))
    elif len(_compact(evidence)) < min(MIN_QUOTE, len(_compact(text))):
        problems.append(("quote", "the evidence is too short to be checked against the criterion"))
    elif not quote_found(evidence, text):
        problems.append(("quote", "the words it quotes are not in the criterion"))
    named = any(re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", text.lower()) for name in ingredients)
    looked_up, facts = reference_lookups(ingredients, receipts, cat)
    if not ingredients:
        problems.append(("lookup", "the medication agent did not identify this product"))
    elif not named and not looked_up:
        problems.append(("lookup", "the drug was not looked up in the reference and the criterion does not name it"))
    elif not named and criterion_text is not None:
        problem = _table_problem(evidence, text, ingredients, facts)
        if problem:
            problems.append(("table", problem))
    if (med.get("systemic") is False and re.search(r"\bsystemic", evidence.lower())
            and not re.search(LOCAL_WORDS, evidence.lower())):
        problems.append(("route", f"the words it quotes speak of systemic use; the medication agent recorded this product as "
                                  f"not systemic ({med.get('route') or 'route unknown'})"))
    numbers = entry.get("numbers") or {}
    if "prednisone_mg_per_day" in numbers and ingredients and med.get("daily_dose_mg") is not None:
        computed = cat.prednisone_equivalent(ingredients[0], med["daily_dose_mg"])
        if computed is not None and abs(computed - float(numbers["prednisone_mg_per_day"])) > max(0.5, 0.05 * computed):
            problems.append(("numbers", f"it states {numbers['prednisone_mg_per_day']:g} mg of prednisone a day; the dose on "
                                        f"the list gives {computed:g}"))
    if "days_before_reference" in numbers and med.get("last_dose_date"):
        computed_days = days_between(reference, med["last_dose_date"])
        if abs(computed_days - int(numbers["days_before_reference"])) > 1:
            problems.append(("numbers", f"it states {int(numbers['days_before_reference'])} days before the reference date; "
                                        f"the dates give {computed_days}"))
    return problems


def escalation_problems(entry: dict[str, Any], criterion_text: str | None, line_text: str) -> list[tuple[str, str]]:
    """What is missing from one "needs_review": a list of (check, what is wrong), empty if it has a basis.

    entry: basis and evidence as the checker gave them. line_text: that line of the medication list. The check is
    lenient on purpose. Code cannot tell whether a criterion needs the fact that is missing, or whether the quoted
    words really leave the matter to a person, so it accepts either basis when its trace is there. It sends back only
    an escalation that has neither."""
    if re.search(r"not recorded", line_text, re.I):
        return []
    if entry.get("basis") == "discretion" and criterion_text is not None and quote_found(str(entry.get("evidence") or ""), criterion_text):
        return []
    if entry.get("basis") == "discretion":
        return [("basis", "the words quoted for the discretion are not in the criterion")]
    if entry.get("basis") == "not_recorded":
        return [("basis", "the list does not mark a dose or a date on this line as not recorded")]
    return [("basis", "it does not say why a person must decide")]


def verify(first_pass: list[dict[str, Any]], criteria: Criteria, meds: list[dict[str, Any]], receipts: list[dict[str, Any]],
           reference: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The gate on the merged answer: (final entries, one record per alert that was checked: line, criterion,
    problems, failed checks)."""
    by_id = criteria.by_id()
    facts = {m["line"]: m for m in meds}
    cat = catalog()
    final, checks = [], []
    for entry in first_pass:
        entry = dict(entry)
        if entry["status"] != "prohibited":
            final.append(entry)
            continue
        criterion = by_id.get(entry["criterion"])
        problems = alert_problems(entry, criterion.text if criterion else None, facts.get(entry["line"], {}), receipts, reference, cat)
        checks.append({"line": entry["line"], "criterion": entry["criterion"], "problems": [p[1] for p in problems],
                       "failed": sorted({p[0] for p in problems})})
        if problems:
            entry["status"] = "needs_review"
            entry["reason"] = (entry.get("reason", "") + " [Verifier: " + "; ".join(p[1] for p in problems) + "]").strip()
            entry["downgraded"] = True
        final.append(entry)
    return final, checks
