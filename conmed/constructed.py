"""Constructed protocols: medication rules written first, and the criterion text generated from them.

    python -m conmed.constructed build     # write data/constructed/ and docs/constructed_rules.md
    python -m conmed.constructed show      # print the protocols as the agents see them

In the main study a real criterion was read and a rule spec was written from it. That reading decides every right
answer, and nobody but its author has checked it. This set turns the order round. A rule is drawn from a small
grammar as a list of clauses (the same format as data/rules/curated_rules.json), and code then writes the criterion
from the clauses, one sentence for each clause (`sentence`, below). So there is no reading step that could be wrong:
what a criterion means is the rule it was written from.

Three things keep that true:
- No medication can fit two clauses of a rule with different outcomes (`conflicts`), so the order of the sentences
  cannot matter and each sentence can be read by itself.
- Every other criterion of a made-up protocol is about age, laboratory values, pregnancy and the like. None restricts a
  medication, so nothing outside the generated rules needs judging.
- Each protocol and each rule comes from a fixed seed, and a test builds them again and compares.

What this set does not remove: which products belong to a class ("anticoagulants", "live vaccines", FDA's table)
still comes from the drug reference in conmed/knowledge, the same reference the lookup tools read. And the protocols
are far tidier than real ones, which is why the main study uses real criteria.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path
from typing import Any

from .criteria import parse_criteria
from .knowledge import Catalog, catalog
from .rules import Med, _conditions_decisive, _matches, load_rules as _load

ROOT = Path(__file__).parent.parent
FOLDER = ROOT / "data" / "constructed"
RULES = FOLDER / "rules.json"
TRIALS = FOLDER / "trials.jsonl"
RECORDS = ROOT / "docs" / "constructed_rules.md"
SET = "constructed"
SEED = 4101
PROTOCOLS = 8          # made-up protocols, each with two medication rules: one rule from every family of the grammar
ANCHOR = "the first dose of study treatment"
ABOUT = ("Medication rules of made-up protocols. Each rule was drawn from a grammar and its criterion_text was then written "
         "from its clauses by code (conmed/constructed.py), one sentence for each clause. Same format as curated_rules.json.")
# Medicines for infections may stand on these lists as allowed medications: no made-up protocol has a criterion about
# infection (conmed/cases.py leaves them out of real trials for that reason).
ANTI_INFECTIVES = ["clarithromycin", "azithromycin", "rifampin", "amoxicillin", "cephalexin", "nitrofurantoin", "ciprofloxacin",
                   "levofloxacin", "mupirocin", "itraconazole", "ketoconazole", "voriconazole", "fluconazole", "valacyclovir",
                   "entecavir"]


def _rng(*parts: Any) -> random.Random:
    return random.Random(int(hashlib.sha256("|".join(map(str, (SEED, *parts))).encode()).hexdigest()[:12], 16))


# --- from a clause to a sentence ------------------------------------------------------------------------------------

# How a criterion names a class of the drug reference. Each name is exact for its class: "glucocorticoids" and not
# "corticosteroids" (which would take in fludrocortisone), "other than glucocorticoids" for the immunosuppressants.
CLASS_WORDS = {
    "glucocorticoid": "glucocorticoids", "immunosuppressant": "immunosuppressive medications other than glucocorticoids",
    "live_vaccine": "live vaccines", "vaccine": "vaccines of any kind", "anticoagulant": "anticoagulants",
    "vitamin_k_antagonist": "vitamin K antagonists", "factor_xa_inhibitor": "factor Xa inhibitors",
    "direct_thrombin_inhibitor": "direct thrombin inhibitors", "low_molecular_weight_heparin": "low molecular weight heparins",
    "p2y12_inhibitor": "P2Y12 inhibitors", "g_csf": "granulocyte colony-stimulating factors (G-CSF)",
    "erythropoiesis_stimulating_agent": "erythropoiesis-stimulating agents", "antibiotic": "antibiotics",
    "probiotic": "probiotics", "vitamin_or_mineral": "vitamin and mineral supplements", "herbal_supplement": "herbal supplements",
    "proton_pump_inhibitor": "proton pump inhibitors", "h2_blocker": "H2 blockers",
}
ROUTES = {True: "taken by mouth or by injection",
          False: "that are inhaled, sprayed into the nose, applied to the skin or injected into a joint"}
SYSTEM_WORDS = {"CYP3A": "CYP3A", "P-gp": "P-gp", "BCRP": "BCRP"}


def _either(items: list[str], word: str = "or") -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {word} " + items[-1]


def subject(match: dict[str, Any], joiner: str = "or") -> tuple[str, bool]:
    """(what a clause is about, in a criterion's words; whether the words are plural). Several classes or drugs in one
    clause mean any of them: "or" where the clause forbids, "and" where it allows."""
    if "fda" in match:
        assert len(match["fda"]) == 1, "one row of FDA's table for each clause"
        row = match["fda"][0]
        strengths = _either(row["strengths"]) + " " if row.get("strengths") else ""
        return f"medications that FDA's table of examples lists as {strengths}{row['role']}s of {SYSTEM_WORDS[row['system']]}", True
    if "classes_any" in match:
        words, plural = _either([CLASS_WORDS[c] for c in match["classes_any"]], joiner), True
    else:
        words, plural = _either(match["ingredients_any"], joiner), joiner == "and" and len(match["ingredients_any"]) > 1
    if "systemic" in match:
        words += " " + ROUTES[match["systemic"]]
    return words, plural


def dose(when: dict[str, Any]) -> str:
    """The dose and duration conditions of a clause, as the end of a noun phrase."""
    parts = []
    for key, text in (("pred_eq_gt", " at more than {} mg of prednisone a day (or the equivalent dose of another glucocorticoid)"),
                      ("pred_eq_lte", " at {} mg of prednisone a day or less (or the equivalent dose of another glucocorticoid)"),
                      ("daily_dose_gt", " at more than {} mg a day"), ("daily_dose_lte", " at {} mg a day or less")):
        if key in when:
            parts.append(text.format(f"{when[key]:g}"))
    if "duration_gt_days" in when:
        parts.append(f" for more than {when['duration_gt_days']} days")
    return "".join(parts)


def sentence(clause: dict[str, Any]) -> str:
    """One clause as one sentence of an exclusion criterion. This function is the meaning of a constructed criterion:
    nothing else writes its text, and nothing else reads it to make the answer key.

    A prohibited clause describes the use that excludes a participant. An allowed clause says what is allowed. A
    review clause says what needs the medical monitor's approval. A clause without a window is about medications
    still being taken ("Current use of"); a clause with a window is about use in the days before the first dose."""
    words, plural = subject(clause["match"], "or" if clause["outcome"] == "prohibited" else "and")
    when = clause.get("when", {})
    what = words + dose(when)
    be = "are" if plural else "is"
    window = f" in the {when['within_days']} days before {ANCHOR}" if "within_days" in when else ""
    if clause["outcome"] == "prohibited":
        return f"Use of {what}{window}." if window else f"Current use of {what}."
    ending = "allowed" if clause["outcome"] == "allowed" else "allowed only with the approval of the medical monitor"
    if window:
        return f"Use of {what}{window} is {ending}."
    return f"{what[0].upper()}{what[1:]} {be} {ending}."


def criterion_text(clauses: list[dict[str, Any]]) -> str:
    return " ".join(sentence(clause) for clause in clauses)


# --- the grammar ------------------------------------------------------------------------------------------------------

def _clause(outcome: str, match: dict[str, Any], **when: Any) -> dict[str, Any]:
    clause = {"match": match, "outcome": outcome}
    if when:
        clause["when"] = when
    return clause


GLUCO = {"classes_any": ["glucocorticoid"]}
LOCAL_OK = _clause("allowed", {**GLUCO, "systemic": False})


def _cyp(role: str, strengths: list[str]) -> dict[str, Any]:
    return {"fda": [{"system": "CYP3A", "role": role, "strengths": strengths}]}


def _steroid_limit(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    limit = rng.choice([5, 7.5, 10, 15, 20])
    under = rng.choice(["allowed", "review"])     # at or under the limit: allowed, or left to the medical monitor
    return (f"glucocorticoids above {limit:g} mg of prednisone a day" + ("; at or under it, the medical monitor decides" if under == "review" else ""),
            [_clause("prohibited", {**GLUCO, "systemic": True}, pred_eq_gt=limit),
             _clause(under, {**GLUCO, "systemic": True}, pred_eq_lte=limit), LOCAL_OK], [])


def _steroid_duration(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    limit, days = rng.choice([5, 10]), rng.choice([14, 21, 28])
    return (f"glucocorticoids above {limit:g} mg of prednisone a day for more than {days} days",
            [_clause("prohibited", {**GLUCO, "systemic": True}, pred_eq_gt=limit, duration_gt_days=days), LOCAL_OK], [])


def _immunosuppressants(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    days = rng.choice([14, 28, 42])
    return (f"immunosuppressants other than glucocorticoids within {days} days",
            [_clause("prohibited", {"classes_any": ["immunosuppressant"]}, within_days=days)], [])


def _live_vaccines(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    days = rng.choice([14, 21, 45, 60])
    return f"live vaccines within {days} days", [_clause("prohibited", {"classes_any": ["live_vaccine"]}, within_days=days)], []


def _any_vaccine(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    days = rng.choice([7, 10, 14])
    return f"any vaccine within {days} days", [_clause("prohibited", {"classes_any": ["vaccine"]}, within_days=days)], []


def _cyp3a_inhibitors(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    strengths = rng.choice([["strong"], ["strong", "moderate"]])
    return f"{' or '.join(strengths)} CYP3A inhibitors", [_clause("prohibited", _cyp("inhibitor", strengths))], []


def _cyp3a_inducers(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    strengths = rng.choice([["strong"], ["strong", "moderate"]])
    return f"{' or '.join(strengths)} CYP3A inducers", [_clause("prohibited", _cyp("inducer", strengths))], []


def _transporters(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    system = rng.choice(["P-gp", "BCRP"])
    return f"{system} inhibitors", [_clause("prohibited", {"fda": [{"system": system, "role": "inhibitor"}]})], []


def _anticoagulants(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    oral = ["vitamin_k_antagonist", "factor_xa_inhibitor", "direct_thrombin_inhibitor"]
    kind = rng.choice(["all", "heparin allowed", "xa to the monitor"])
    if kind == "all":
        return "anticoagulants", [_clause("prohibited", {"classes_any": ["anticoagulant"]})], ["aspirin (oral)", "clopidogrel (oral)"]
    if kind == "heparin allowed":
        return ("oral anticoagulants; low molecular weight heparins allowed",
                [_clause("prohibited", {"classes_any": oral}), _clause("allowed", {"classes_any": ["low_molecular_weight_heparin"]})],
                ["aspirin (oral)"])
    return ("vitamin K antagonists and direct thrombin inhibitors; factor Xa inhibitors need approval",
            [_clause("prohibited", {"classes_any": ["vitamin_k_antagonist", "direct_thrombin_inhibitor"]}),
             _clause("review", {"classes_any": ["factor_xa_inhibitor"]})], ["aspirin (oral)", "enoxaparin (subcutaneous)"])


def _warfarin_dose(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    limit = rng.choice([1, 2.5])
    return (f"warfarin above {limit:g} mg a day",
            [_clause("prohibited", {"ingredients_any": ["warfarin"]}, daily_dose_gt=limit),
             _clause("allowed", {"ingredients_any": ["warfarin"]}, daily_dose_lte=limit)], ["apixaban (oral)", "aspirin (oral)"])


def _antiplatelets(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    limit = rng.choice([100, 162])
    return (f"aspirin above {limit} mg a day; P2Y12 inhibitors",
            [_clause("prohibited", {"classes_any": ["p2y12_inhibitor"]}),
             _clause("prohibited", {"ingredients_any": ["aspirin"]}, daily_dose_gt=limit),
             _clause("allowed", {"ingredients_any": ["aspirin"]}, daily_dose_lte=limit)], [])


def _growth_factors(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    days = rng.choice([7, 14, 21])
    if rng.random() < 0.5:
        return (f"G-CSF within {days} days; erythropoiesis-stimulating agents allowed",
                [_clause("prohibited", {"classes_any": ["g_csf"]}, within_days=days),
                 _clause("allowed", {"classes_any": ["erythropoiesis_stimulating_agent"]})], [])
    return (f"G-CSF or erythropoiesis-stimulating agents within {days} days",
            [_clause("prohibited", {"classes_any": ["g_csf", "erythropoiesis_stimulating_agent"]}, within_days=days)], [])


def _antibiotics(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    days = rng.choice([7, 10, 14])
    return (f"antibiotics by mouth or injection within {days} days",
            [_clause("prohibited", {"classes_any": ["antibiotic"], "systemic": True}, within_days=days),
             _clause("allowed", {"classes_any": ["antibiotic"], "systemic": False})], ["valacyclovir (oral)"])


def _probiotics(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    return ("probiotics; vitamins and minerals allowed",
            [_clause("prohibited", {"classes_any": ["probiotic"]}), _clause("allowed", {"classes_any": ["vitamin_or_mineral"]})],
            ["melatonin (oral)"])


def _herbals(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    days = rng.choice([7, 14, 21])
    return (f"herbal supplements within {days} days", [_clause("prohibited", {"classes_any": ["herbal_supplement"]}, within_days=days)],
            ["omega-3 fatty acids (oral)", "melatonin (oral)", "cholecalciferol (oral)"])


def _acid_reducers(rng: random.Random) -> tuple[str, list[dict[str, Any]], list[str]]:
    return ("proton pump inhibitors; H2 blockers allowed",
            [_clause("prohibited", {"classes_any": ["proton_pump_inhibitor"]}), _clause("allowed", {"classes_any": ["h2_blocker"]})], [])


# (name, group, maker). Two rules of one protocol never come from the same group, so they cannot be about the same
# products.
FAMILIES = [
    ("steroid limit", "steroids", _steroid_limit), ("steroid duration", "steroids", _steroid_duration),
    ("immunosuppressants", "immunosuppressants", _immunosuppressants), ("live vaccines", "vaccines", _live_vaccines),
    ("any vaccine", "vaccines", _any_vaccine), ("CYP3A inhibitors", "interactions", _cyp3a_inhibitors),
    ("CYP3A inducers", "interactions", _cyp3a_inducers), ("transporters", "interactions", _transporters),
    ("anticoagulants", "clotting", _anticoagulants), ("warfarin dose", "clotting", _warfarin_dose),
    ("antiplatelets", "clotting", _antiplatelets), ("growth factors", "growth factors", _growth_factors),
    ("antibiotics", "infection", _antibiotics), ("probiotics", "supplements", _probiotics), ("herbals", "supplements", _herbals),
    ("acid reducers", "acid", _acid_reducers),
]

# Criteria that restrict no medication: age, performance, organ function, pregnancy, consent. {a|b} is a choice.
INCLUSION = [
    "Age {18|21} years or older.", "Histologically confirmed {clear cell renal cell carcinoma|urothelial carcinoma of the bladder|adenocarcinoma of the prostate}.",
    "ECOG performance status of {0 or 1|0 to 2}.", "Measurable disease by RECIST 1.1.", "Life expectancy of at least {3|6} months.",
    "Absolute neutrophil count of at least {1.0|1.5} x 10^9/L.", "Platelet count of at least {75|100} x 10^9/L.",
    "Hemoglobin of at least {8|9} g/dL.", "Creatinine clearance of at least {30|40|50} mL/min.",
    "Total bilirubin no more than 1.5 times the upper limit of normal.",
    "AST and ALT no more than {2.5|3} times the upper limit of normal.", "Able to give written informed consent.",
    "Willing to use effective contraception during the study and for {3|6} months after the last dose.", "Able to swallow tablets.",
]
EXCLUSION = [
    "Pregnant or breastfeeding.", "Brain metastases with symptoms.", "Major surgery in the {4|6} weeks before the first dose of study treatment.",
    "QTcF interval above {470|480} ms on the screening electrocardiogram.", "Left ventricular ejection fraction below 50%.",
    "Blood pressure above {150/95|160/100} mm Hg at screening.", "Another cancer in the last {2|3} years, other than a skin cancer that was removed.",
    "A history of allergic reaction to the study drug or to any of its ingredients.", "Unable to attend the study visits.",
]


def _fill(template: str, rng: random.Random) -> str:
    out = template
    while "{" in out:
        start, end = out.index("{"), out.index("}")
        out = out[:start] + rng.choice(out[start + 1:end].split("|")) + out[end + 1:]
    return out


def _every_medication(cat: Catalog):
    """Every product and dose of the reference, still taken and stopped, with every fact recorded."""
    for product in cat.products:
        for sig in product["sigs"]:
            amount = float(sig["amount"] * sig["per_day"]) if sig["unit"] == "mg" and sig["per_day"] else None
            for status, last in (("ongoing", None), ("stopped", "2027-01-31")):
                yield (f"{product['key']} {sig['dose']} ({status})",
                       Med(0, product["key"], list(product["ingredients"]), list(product["classes"]), product["route"], status,
                           daily_dose=amount, start="2026-01-01", last=last))


def _outcomes(clauses: list[dict[str, Any]], med: Med, cat: Catalog) -> set[str]:
    """What the clauses that fit a medication say about it, whatever their order."""
    found = set()
    for clause in clauses:
        if _matches(clause["match"], med, cat):
            holds, missing = _conditions_decisive(clause.get("when", {}), med, "2027-02-01", cat)
            if holds or missing:
                found.add("missing" if missing else clause["outcome"])
    return found


def conflicts(rule: dict[str, Any], cat: Catalog | None = None) -> list[str]:
    """Medications that fit two clauses of a rule with different outcomes. There must be none: then the order of the
    clauses, and of the sentences written from them, cannot change an answer, and each sentence can be read alone."""
    cat = cat or catalog()
    return [f"{rule.get('rule_id', rule['label'])}: {name} fits clauses with {sorted(found)}"
            for name, med in _every_medication(cat) if len(found := _outcomes(rule["clauses"], med, cat)) > 1]


def clashes(first: list[dict[str, Any]], second: list[dict[str, Any]], cat: Catalog | None = None) -> list[str]:
    """Medications that one rule of a protocol says are allowed and the other rule restricts. Two such rules are not
    put into one protocol, so that no list has a medication with a permission in one criterion and a ban in another."""
    cat = cat or catalog()
    out = []
    for name, med in _every_medication(cat):
        one, two = _outcomes(first, med, cat), _outcomes(second, med, cat)
        if ("allowed" in one and two - {"allowed"}) or ("allowed" in two and one - {"allowed"}):
            out.append(name)
    return out


def _pairs() -> list[list[tuple[str, str, Any]]]:
    """Every family once, two to a protocol: never two of one group, and never two rules that clash. The families are
    shuffled until that holds, always in the same way."""
    for attempt in range(200):
        order = list(FAMILIES)
        _rng("families", attempt).shuffle(order)
        pairs = [order[i:i + 2] for i in range(0, len(order), 2)]
        if any(a[1] == b[1] for a, b in pairs):
            continue
        made = [[maker(_rng("rule", f"MADE-{n:02d}", name))[1] for name, _, maker in pair] for n, pair in enumerate(pairs, start=1)]
        if not any(clashes(a, b) for a, b in made):
            return pairs
    raise AssertionError("no arrangement of the families into protocols was found")


def draw() -> list[dict[str, Any]]:
    """The made-up protocols: which rules, with which numbers, among which other criteria. The same on every run."""
    pairs = _pairs()
    assert len(pairs) == PROTOCOLS
    protocols = []
    for number, chosen in enumerate(pairs, start=1):
        nct = f"MADE-{number:02d}"
        pick = _rng("protocol", nct)
        inclusion = [_fill(t, pick) for t in sorted(pick.sample(INCLUSION, pick.randint(7, 9)), key=INCLUSION.index)]
        exclusion = [_fill(t, pick) for t in pick.sample(EXCLUSION, pick.randint(5, 7))]
        rules = []
        for name, _, maker in chosen:
            label, clauses, look_alikes = maker(_rng("rule", nct, name))
            exclusion.insert(pick.randint(0, len(exclusion)), criterion_text(clauses))
            rules.append({"label": label, "clauses": clauses, "look_alikes": look_alikes, "family": name, "text": criterion_text(clauses)})
        protocols.append({"nct": nct, "title": f"Constructed protocol {number:02d}, made up for this study", "inclusion": inclusion,
                          "exclusion": exclusion, "rules": rules})
    return protocols


def eligibility(protocol: dict[str, Any]) -> str:
    """The criteria as a registry would hold them (the form conmed/criteria.py reads)."""
    return ("Inclusion Criteria:\n\n" + "\n".join(f"* {c}" for c in protocol["inclusion"])
            + "\n\nExclusion Criteria:\n\n" + "\n".join(f"* {c}" for c in protocol["exclusion"]) + "\n")


def build() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the rule file; the protocols as study records). Every rule is checked: its criterion, as the agents will read
    it, is word for word what its clauses were written into, and no medication fits two of its clauses differently."""
    trials, records = [], []
    for protocol in draw():
        text = eligibility(protocol)
        criteria = parse_criteria(text)
        rules = []
        for spec in protocol["rules"]:
            found = [c for c in criteria.exclusion if c.text == spec["text"]]
            assert len(found) == 1, (protocol["nct"], spec["text"])
            rule = {"criterion": found[0].id, "label": spec["label"], "family": spec["family"],
                    "clauses": [{**c, "why": sentence(c)} for c in spec["clauses"]], "look_alikes": spec["look_alikes"],
                    "missing_only_if_decisive": True,   # a fact is missing only when the answer depends on it (conmed/rules.py)
                    "rule_id": f"{protocol['nct']}-{found[0].id}", "criterion_text": found[0].text}
            assert criterion_text(rule["clauses"]) == rule["criterion_text"]
            problems = conflicts(rule)
            assert not problems, problems
            rules.append(rule)
        trials.append({"nct": protocol["nct"], "set": SET, "avoid_classes": [], "avoid_ingredients": [],
                       "include_ingredients": list(ANTI_INFECTIVES), "note": "", "rules": rules, "title": protocol["title"],
                       "n_criteria": len(criteria.all), "sex": "ALL"})
        records.append({"cancer": "made up", "study": {"protocolSection": {
            "identificationModule": {"nctId": protocol["nct"], "briefTitle": protocol["title"]},
            "eligibilityModule": {"eligibilityCriteria": text, "sex": "ALL", "minimumAge": "18 Years"}}}})
    return {"about": ABOUT, "trials": trials}, records


def load_rules() -> dict[str, dict[str, Any]]:
    """The made-up protocols by id, in the format of conmed.rules.load_rules."""
    return _load(RULES)


def records_text(rules: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """docs/constructed_rules.md: every made-up protocol as the agents see it, and each rule beside its sentences."""
    from .audit import describe_clause

    n_rules = sum(len(t["rules"]) for t in rules["trials"])
    parts = [f"""# Constructed rules

{n_rules} medication rules in {len(rules['trials'])} made-up protocols. Generated by `python -m conmed.constructed build`; do not
edit by hand.

Each rule was drawn first, as clauses that code can apply. Its criterion was then written from the clauses by
`conmed/constructed.py`, one sentence for each clause, so the answer key of this set does not rest on anyone's
reading of a criterion. Below, every clause stands beside the sentence that was written from it. The other criteria
of each protocol restrict no medication.
"""]
    for trial, record in zip(rules["trials"], records):
        criteria = parse_criteria(record["study"]["protocolSection"]["eligibilityModule"]["eligibilityCriteria"])
        parts.append(f"\n## {trial['nct']}\n\n{trial['title']}\n\n```\n{criteria.numbered()}\n```\n")
        for rule in trial["rules"]:
            rows = "\n".join(f"| {describe_clause({k: v for k, v in c.items() if k != 'why'})} | {c['why']} |" for c in rule["clauses"])
            parts.append(f"### {rule['rule_id']}: {rule['label']}\n\n| The clause, as the rules engine applies it | The sentence written "
                         f"from it |\n| --- | --- |\n{rows}\n")
    return "\n".join(parts)


def write() -> str:
    rules, records = build()
    FOLDER.mkdir(parents=True, exist_ok=True)
    RULES.write_text(json.dumps(rules, indent=1) + "\n", encoding="utf-8")
    TRIALS.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    RECORDS.parent.mkdir(parents=True, exist_ok=True)
    RECORDS.write_text(records_text(rules, records), encoding="utf-8")
    n_rules = sum(len(t["rules"]) for t in rules["trials"])
    return (f"{len(records)} made-up protocols, {n_rules} rules -> {RULES.relative_to(ROOT)}, {TRIALS.relative_to(ROOT)}, "
            f"{RECORDS.relative_to(ROOT)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["build", "show"])
    args = parser.parse_args()
    if args.step == "build":
        print(write())
        return
    for record in build()[1]:
        section = record["study"]["protocolSection"]
        print(f"\n{section['identificationModule']['briefTitle']} ({section['identificationModule']['nctId']})\n")
        print(parse_criteria(section["eligibilityModule"]["eligibilityCriteria"]).numbered())


if __name__ == "__main__":
    main()
