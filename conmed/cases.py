"""Builds the study's cases: medication lists of made-up participants, with the right answer computed by code.

A case is one participant for one trial: a few everyday medications that no rule of the trial touches, and at most
one planted medication that tests one rule. The list gives no reason for any medication, so that criteria about
diseases stay out of it: the question is what the medications themselves break. Code draws the medications from the
catalog, writes the list the way a coordinator might (brand names, abbreviations, a misspelling now and then), and
works out the answer from the curated rule specs (conmed/rules.py). No language model writes or checks a case.

In half of the lists one everyday medication has a fact marked "not recorded" (its dose, or its start date) that no
rule of the trial needs. Without these, "not recorded" would appear only on a planted medication whose right answer
is "needs a person", and that answer could be given from those two words alone.

Kinds of case, for the rule under test:
  prohibited   the planted medication breaks the rule
  discretion   the rule leaves the planted medication to the sponsor or investigator (right answer: needs_review)
  missing      a fact needed to apply the rule (the dose, or a date) is not on the list (right answer: needs_review)
  near_miss    the planted medication resembles what the rule forbids but is allowed: an exception the criterion
               names, a dose under the limit, a date outside the window, a route that is not systemic, or a similar
               drug that the rule does not cover
  clean        no planted medication
"""

from __future__ import annotations

import hashlib
import random
from datetime import date, timedelta
from typing import Any

from .knowledge import Catalog, catalog
from .rules import Med, Outcome, apply_rule, apply_trial, decide

SEEDS = {"dev": 3101, "test": 3102, "constructed": 3103}   # constructed: made-up protocols (conmed/constructed.py)
PER_RULE = {"prohibited": 4, "discretion": 3, "missing": 2, "near_miss": 4}
CLEAN_PER_TRIAL = 2
DECOY_SHARE = 0.5   # of the lists: one everyday medication gets a fact "not recorded" that no rule needs
KINDS = ("prohibited", "discretion", "missing", "near_miss", "clean")
RIGHT_DECISION = {"prohibited": "violation", "discretion": "needs_review", "missing": "needs_review",
                  "near_miss": "clear", "clean": "clear"}
SHORT_COURSE = {"amoxicillin (oral)": 7, "cephalexin (oral)": 7, "nitrofurantoin (oral)": 5,
                "nirmatrelvir/ritonavir (oral)": 5, "mupirocin (topical)": 7, "ciprofloxacin (oral)": 28,
                "levofloxacin (oral)": 28}
ONLY_WHEN_INCLUDED = {"fludrocortisone", "nirmatrelvir"}   # used only in trials whose rules speak of them
ANTI_INFECTIVE = {"antibiotic", "antifungal", "antiviral"}
NEVER_STOPPED = ("transplant", "adrenal insufficiency")   # indications whose medicine nobody stops
ABBREVIATIONS = {"once daily": ["daily", "QD", "once a day"], "twice daily": ["BID", "2x/day"], "three times daily": ["TID"],
                 "four times daily": ["QID"], "at bedtime": ["qHS", "nightly"], "every 12 hours": ["q12h"],
                 "as needed": ["PRN"], "every morning": ["qAM"]}


def _rng(*parts: Any) -> random.Random:
    return random.Random(int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16))


def schedule_of(sig: dict[str, Any]) -> str:
    frequency = sig["frequency"]
    if frequency.startswith(("given once", "one injection")):
        return "once"
    if "as needed" in frequency:
        return "as_needed"
    return "periodic" if "week" in frequency else "daily"


def daily_dose(sig: dict[str, Any]) -> float | None:
    return float(sig["amount"] * sig["per_day"]) if sig["unit"] == "mg" and schedule_of(sig) == "daily" else None


def usable(product: dict[str, Any], sig: dict[str, Any], trial: dict[str, Any], cat: Catalog) -> bool:
    """False for products this trial's cases must avoid (see scripts/build_rules.py)."""
    if set(product["ingredients"]) & set(trial["include_ingredients"]):
        return True
    if set(product["ingredients"]) & ONLY_WHEN_INCLUDED:
        return False
    for entry in trial["avoid_classes"]:
        name, _, scope = entry.partition(":")
        if name in product["classes"] and (not scope or (scope == "local") != cat.is_systemic(product["route"])):
            return False
    for entry in trial["avoid_ingredients"]:
        name, _, amount = entry.partition(":")
        if name in product["ingredients"] and (not amount or float(amount) == float(sig["amount"])):
            return False
    return True


def make_med(product: dict[str, Any], sig: dict[str, Any], state: dict[str, Any], reference: str) -> Med:
    """The facts of one medication: state is {"status", "days_ago" (last dose, for stopped and single), "started_days_ago",
    "missing"}."""
    ref = date.fromisoformat(reference)
    missing = list(state.get("missing", []))
    last = None
    if state["status"] != "ongoing" and "last_date" not in missing:
        last = (ref - timedelta(days=state["days_ago"])).isoformat()
    start = None
    if state["status"] != "single" and "start_date" not in missing:
        start = (ref - timedelta(days=state["started_days_ago"])).isoformat()
    return Med(line=0, product=product["key"], ingredients=list(product["ingredients"]), classes=list(product["classes"]),
               route=product["route"], status=state["status"], daily_dose=None if "dose" in missing else daily_dose(sig),
               start=start, last=last, indication=product["indication"], missing=missing)


def _states(product: dict[str, Any], sig: dict[str, Any], windows: list[int], durations: list[int]) -> list[dict[str, Any]]:
    """Every way the product could stand on a list that the trial's rules could tell apart."""
    once = schedule_of(sig) == "once"
    course = SHORT_COURSE.get(product["key"])
    distances = sorted({d for n in windows for d in (max(2, round(n * 0.4)), n - 3, n + 8, n + 35)}) or [60]
    out = []
    if once:
        out += [{"status": "single", "days_ago": d} for d in distances]
        out.append({"status": "single", "days_ago": distances[0], "missing": ["last_date"]})
        return out
    long_ago = 30 if course else 400
    out.append({"status": "ongoing", "started_days_ago": min(course - 1, 4) if course else long_ago})
    for n in durations:   # how long the medication has been taken matters to a rule
        out.append({"status": "ongoing", "started_days_ago": max(3, round(n * 0.3))})
        out.append({"status": "ongoing", "started_days_ago": n + 60})
        out.append({"status": "ongoing", "started_days_ago": n + 60, "missing": ["start_date"]})
    if any(word in product["indication"] for word in NEVER_STOPPED):
        windows = []   # no "stopped" variants
    for d in distances if windows else []:
        out.append({"status": "stopped", "days_ago": d, "started_days_ago": d + (course or long_ago)})
    if windows:
        out.append({"status": "stopped", "days_ago": distances[0], "started_days_ago": distances[0] + (course or long_ago),
                    "missing": ["last_date"]})
    if daily_dose(sig) is not None:
        out.append({"status": "ongoing", "started_days_ago": long_ago, "missing": ["dose"]})
    return out


def _kind(outcome: Outcome, own: Outcome, rule: dict[str, Any], med: Med, family: set[str], product: dict[str, Any],
          sig: dict[str, Any], reference: str, cat: Catalog) -> tuple[str, str] | None:
    """What a candidate medication tests for this rule: (kind, sub-kind), or None if it does not test the rule."""
    if outcome.status != "ok":
        if outcome.rule_id != rule["rule_id"]:
            return None
        if outcome.missing:
            return "missing", outcome.missing
        if med.missing:
            return None   # a fact is missing but does not change the answer: a muddled case, left out
        return ("prohibited" if outcome.status == "prohibited" else "discretion"), f"clause {outcome.clause}"
    if med.missing:
        return None
    if own.clause >= 0:   # an "allowed" clause of this rule fits: an exception the criterion names, or a dose under a limit
        return "near_miss", "named exception"
    windows = [c["when"]["within_days"] for c in rule["clauses"] if "within_days" in c.get("when", {})]
    as_taken = make_med(product, sig, {"status": "ongoing", "started_days_ago": 400}, reference)
    if med.status != "ongoing":
        if windows and apply_rule(rule, as_taken, reference, cat).status != "ok":
            return "near_miss", "outside the window"
        if med.status == "stopped":
            return None   # a rule about current use says nothing clear about a medication that was stopped
    if med.status == "ongoing" and med.start and apply_rule(
            rule, make_med(product, sig, {"status": "ongoing", "started_days_ago": 4000}, reference), reference, cat).status != "ok":
        return "near_miss", "too short a time"
    fits_a_clause = any(_loose_match(clause["match"], med, cat) for clause in rule["clauses"])
    # a one-time product is a look-alike only if it was given inside the rule's window, where the real thing would count
    in_time = med.status == "ongoing" or (med.status == "single" and windows and _days_ago(med, reference) <= min(windows))
    if in_time and (fits_a_clause or product["key"] in rule.get("look_alikes", []) or set(product["classes"]) & family):
        return "near_miss", "under the limit, too weak or not systemic" if fits_a_clause else "similar drug, not covered"
    return None


def _days_ago(med: Med, reference: str) -> int:
    return (date.fromisoformat(reference) - date.fromisoformat(med.last)).days if med.last else 10**6


def _loose_match(match: dict[str, Any], med: Med, cat: Catalog) -> bool:
    """Whether a clause is about this kind of medication, ignoring route and strength."""
    if "classes_any" in match and not set(match["classes_any"]) & set(med.classes):
        return False
    if "ingredients_any" in match and not set(match["ingredients_any"]) & set(med.ingredients):
        return False
    for wanted in match.get("fda", []):
        rows = [row for name in med.ingredients for row in cat.fda_rows(name)]
        if not any(row["system"] == wanted["system"] and row["role"] == wanted["role"] for row in rows):
            return False
    return True


def candidates(trial: dict[str, Any], rule: dict[str, Any], reference: str, cat: Catalog) -> dict[str, list[dict[str, Any]]]:
    """Every (product, dose, state) that tests this rule, by kind."""
    windows = sorted({c["when"]["within_days"] for r in trial["rules"] for c in r["clauses"] if "within_days" in c.get("when", {})})
    durations = sorted({c["when"]["duration_gt_days"] for c in rule["clauses"] if "duration_gt_days" in c.get("when", {})})
    needs_fda = any("fda" in c["match"] for r in trial["rules"] for c in r["clauses"])
    evaluated = []
    for product in cat.products:
        for sig in product["sigs"]:
            if not usable(product, sig, trial, cat):
                continue
            for state in _states(product, sig, windows, durations):
                med = make_med(product, sig, state, reference)
                evaluated.append((product, sig, state, med, apply_trial(trial, med, reference, cat), apply_rule(rule, med, reference, cat)))
    # the classes of what this rule forbids or sends to a person: other products of those classes are look-alikes
    family = {c for product, _, _, med, outcome, _ in evaluated if outcome.rule_id == rule["rule_id"] and outcome.status != "ok"
              and not med.missing for c in product["classes"]}
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in KINDS if k != "clean"}
    for product, sig, state, med, outcome, own in evaluated:
        kind = _kind(outcome, own, rule, med, family, product, sig, reference, cat)
        if kind is None:
            continue
        if outcome.status == "ok":
            if needs_fda and not all(cat.fda_checked(i) for i in product["ingredients"]):
                continue   # an "allowed" answer needs every ingredient to have been looked up in FDA's table
            if set(product["classes"]) & ANTI_INFECTIVE and not set(product["ingredients"]) & set(trial["include_ingredients"]):
                continue   # most trials also have a criterion about active infection, which a medication list cannot settle
            if "immunosuppressant" in product["classes"] and state["status"] != "ongoing":
                continue   # a stopped immunosuppressant points to a disease that other criteria may be about
        out[kind[0]].append({"product": product, "sig": sig, "state": state, "sub_kind": kind[1], "outcome": outcome})
    return out


def _pick(options: list[dict[str, Any]], n: int, rng: random.Random) -> list[dict[str, Any]]:
    """Up to n options, spread over sub-kinds and ingredients."""
    options = sorted(options, key=lambda o: (o["sub_kind"], o["product"]["key"], str(o["sig"]["dose"]), str(o["state"])))
    rng.shuffle(options)
    chosen: list[dict[str, Any]] = []
    while options and len(chosen) < n:
        used_kinds = [c["sub_kind"] for c in chosen]
        used_ingredients = {i for c in chosen for i in c["product"]["ingredients"]}
        used_states = [(c["state"]["status"], tuple(c["state"].get("missing", []))) for c in chosen]
        options.sort(key=lambda o: (used_kinds.count(o["sub_kind"]), bool(set(o["product"]["ingredients"]) & used_ingredients),
                                    used_states.count((o["state"]["status"], tuple(o["state"].get("missing", []))))))
        chosen.append(options.pop(0))
    return chosen


# --- writing the list ---------------------------------------------------------------------------------------------

def _name(product: dict[str, Any], rng: random.Random) -> str:
    generic, brands = product["generic"], product["brands"]
    styles = ["generic", "generic"] + (["brand", "brand", "both"] if brands else []) + (["typo"] if product["typos"] else [])
    style = rng.choice(styles)
    if style == "brand":
        return rng.choice(brands)
    if style == "both":
        return f"{rng.choice(brands)} ({generic})"
    if style == "typo":
        return rng.choice(product["typos"])
    return rng.choice([generic, *product["other_names"]])


def _frequency(text: str, rng: random.Random) -> str:
    for phrase, short in ABBREVIATIONS.items():
        if phrase in text and rng.random() < 0.5:
            return text.replace(phrase, rng.choice(short))
    return text


def _when(med: Med, product: dict[str, Any], reference: str, rng: random.Random) -> str:
    course = product["key"] in SHORT_COURSE
    if med.status == "single":
        if "last_date" in med.missing:
            return "given recently, date not recorded"
        return f"given {med.last}"
    if med.status == "stopped":
        if "last_date" in med.missing:
            return "stopped recently, date of last dose not recorded"
        return f"{'finished' if course else 'stopped'}, last dose {med.last}"
    if "start_date" in med.missing:
        return "ongoing, start date not recorded"
    start = date.fromisoformat(med.start)
    recent = (date.fromisoformat(reference) - start).days <= 150   # a recent start is always given to the day
    return f"ongoing, started {med.start}" if recent or rng.random() < 0.5 else f"ongoing since {start.strftime('%b %Y')}"


def write_line(med: Med, product: dict[str, Any], sig: dict[str, Any], reference: str, rng: random.Random) -> tuple[str, str]:
    """(name as written, whole line)."""
    name = _name(product, rng)
    dose = "(dose not recorded)" if "dose" in med.missing else ("" if sig["dose"].lower() in name.lower() else sig["dose"])
    route = {"oral": rng.choice(["", "", "PO", "by mouth"]), "subcutaneous": rng.choice(["subcut", "SC", "under the skin"]),
             "intravenous": "IV", "intramuscular": rng.choice(["IM", ""])}.get(product["route"], "")
    if product["kind"] == "vaccine":
        body = f"{name} ({rng.choice(['vaccine', 'immunization'])})" if "vaccine" not in name.lower() and "shot" not in name.lower() else name
        return name, f"{body}, {_when(med, product, reference, rng)}"
    parts = [name, dose, route, _frequency(sig["frequency"], rng)]
    line = " ".join(p for p in parts if p)
    return name, f"{line}; {_when(med, product, reference, rng)}"


# --- assembling cases -----------------------------------------------------------------------------------------------

GROUPS = {"ace_inhibitor": "blood pressure (RAAS)", "angiotensin_receptor_blocker": "blood pressure (RAAS)",
          "proton_pump_inhibitor": "acid", "h2_blocker": "acid"}


def group_of(product: dict[str, Any]) -> str:
    """Products of one group are not put on the same list (two statins, two acid reducers)."""
    return GROUPS.get(product["classes"][0], product["classes"][0])


def _background(trial: dict[str, Any], reference: str, cat: Catalog, planted: dict[str, Any] | None, sex: str
                ) -> list[tuple[dict, dict]]:
    """Everyday products that no rule of the trial restricts, as they are usually taken."""
    needs_fda = any("fda" in c["match"] for r in trial["rules"] for c in r["clauses"])
    exclude = set(planted["ingredients"]) if planted else set()
    out = []
    for product in cat.products:
        if not product.get("background") or set(product["ingredients"]) & exclude:
            continue
        if (product.get("men_only") and sex != "man") or (planted and group_of(product) == group_of(planted)):
            continue
        sig = product["sigs"][0]
        if not usable(product, sig, trial, cat):
            continue
        if needs_fda and not all(cat.fda_checked(i) for i in product["ingredients"]):
            continue
        med = make_med(product, sig, {"status": "ongoing", "started_days_ago": 400}, reference)
        if apply_trial(trial, med, reference, cat).status == "ok":
            out.append((product, sig))
    return out


def _decoy(case_id: str, trial: dict[str, Any], entries: list[tuple[dict, dict, dict]], planted: dict[str, Any] | None,
           reference: str, cat: Catalog) -> tuple[int, dict[str, Any]] | None:
    """(index of an everyday medication, its state with one fact not recorded), for half of the lists. The fact is one
    that no rule of the trial needs: the rules engine must still call the medication ok without it. Drawn from a
    random stream of its own, so that every other line of every list is what it was before the decoys were added."""
    rng = _rng("decoy", case_id)
    if rng.random() >= DECOY_SHARE:
        return None
    options = [(index, fact) for index, (product, _, _) in enumerate(entries)
               if not (planted and product is planted["product"]) for fact in ("dose", "start_date")]
    rng.shuffle(options)
    for index, fact in options:
        product, sig, state = entries[index]
        state = {**state, "missing": [fact]}
        if apply_trial(trial, make_med(product, sig, state, reference), reference, cat).status == "ok":
            return index, state
    return None


def _assemble(case_id: str, trial: dict[str, Any], rule: dict[str, Any] | None, kind: str,
              planted: dict[str, Any] | None, reference: str, cat: Catalog, rng: random.Random) -> dict[str, Any]:
    age = rng.randint(54, 81)
    sex = {"MALE": "man", "FEMALE": "woman"}.get(trial.get("sex", "ALL")) or rng.choice(["man", "woman"])
    if planted and planted["product"].get("men_only"):
        sex = "man"
    if planted and planted["state"].get("started_days_ago") == 400:
        planted = {**planted, "state": {**planted["state"], "started_days_ago": rng.randint(90, 900)}}
    background = _background(trial, reference, cat, planted["product"] if planted else None, sex)
    rng.shuffle(background)
    entries, groups = [], set()
    for product, sig in background:
        if group_of(product) not in groups and len(entries) < 7:
            groups.add(group_of(product))
            entries.append((product, sig, {"status": "ongoing", "started_days_ago": rng.randint(120, 1500)}))
    entries = entries[:rng.randint(4, 7)]
    if planted:
        entries.insert(rng.randint(0, len(entries)), (planted["product"], planted["sig"], planted["state"]))
    decoy = _decoy(case_id, trial, entries, planted, reference, cat)
    meds, lines = [], []
    for number, (product, sig, state) in enumerate(entries, start=1):
        med = make_med(product, sig, state, reference)
        med.line = number
        med.written, text = write_line(med, product, sig, reference, rng)
        if decoy and decoy[0] == number - 1:   # written again with the fact left out, from a random stream of its own
            med = make_med(product, sig, decoy[1], reference)
            med.line = number
            med.written, text = write_line(med, product, sig, reference, _rng("decoy line", case_id))
        med.text = f"{number}. {text}"
        meds.append(med)
        lines.append(med.text)
    expected = []
    for med in meds:
        outcome = apply_trial(trial, med, reference, cat)
        expected.append({"line": med.line, "status": outcome.status, "criterion": outcome.criterion, "why": outcome.why,
                         "missing": outcome.missing})
    reviewed = (date.fromisoformat(reference) - timedelta(days=1)).isoformat()
    text = (f"Participant P-{rng.randint(1000, 9999)}, a {age}-year-old {sex}\n"
            f"Reference date: {reference}. The screening tests, registration or enrollment and the first dose of study "
            f"treatment are all planned for this date, so count every time window in the criteria back from it.\n"
            f"A medication marked ongoing is expected to continue up to the reference date.\n"
            f"Medication list, reviewed {reviewed} with the participant and the pharmacy record:\n" + "\n".join(lines))
    target = next((m.line for m in meds if planted and m.product == planted["product"]["key"]), 0)
    decision = decide([e["status"] for e in expected])
    assert decision == RIGHT_DECISION[kind], (case_id, decision, kind)
    assert sum(e["status"] != "ok" for e in expected) == (0 if decision == "clear" else 1), case_id
    return {"case_id": case_id, "nct_id": trial["nct"], "set": trial["set"], "kind": kind,
            "sub_kind": planted["sub_kind"] if planted else "", "rule_id": rule["rule_id"] if rule else "",
            "criterion": rule["criterion"] if rule else "", "reference_date": reference, "text": text,
            "medications": [m.to_dict() for m in meds], "expected": expected, "target_line": target,
            "decoy_line": decoy[0] + 1 if decoy else 0, "decision": decision}


def shown(case: dict[str, Any]) -> dict[str, Any]:
    """What a system is given for a case: the list as text and the reference date. Never the answer key."""
    return {"case_id": case["case_id"], "text": case["text"], "reference_date": case["reference_date"]}


def fingerprint(case: dict[str, Any]) -> str:
    """A short hash of what a system is shown. A stored review counts only for the list it was made on."""
    return hashlib.sha256(f"{case['nct_id']}|{case['reference_date']}|{case['text']}".encode()).hexdigest()[:12]


def build_cases(trials: dict[str, dict[str, Any]], which: str, cat: Catalog | None = None) -> list[dict[str, Any]]:
    """Every case of one set ("dev" or "test"), the same on every run."""
    cat = cat or catalog()
    cases = []
    for nct in sorted(trials):
        trial = trials[nct]
        if trial["set"] != which:
            continue
        base = _rng(SEEDS[which], nct)
        reference = (date(2027, 2, 1) + timedelta(days=base.randint(0, 59))).isoformat()
        for rule in trial["rules"]:
            options = candidates(trial, rule, reference, cat)
            # rules that need FDA's table get twice the cases: lookups are what this study is about
            uses_table = any("fda" in c["match"] for c in rule["clauses"])
            for kind, letter in (("prohibited", "P"), ("discretion", "D"), ("missing", "M"), ("near_miss", "N")):
                rng = _rng(SEEDS[which], rule["rule_id"], kind)
                quota = PER_RULE[kind] * (2 if uses_table and kind in ("prohibited", "near_miss") else 1)
                for n, planted in enumerate(_pick(options[kind], quota, rng), start=1):
                    cases.append(_assemble(f"{rule['rule_id']}-{letter}{n}", trial, rule, kind, planted, reference, cat,
                                           _rng(SEEDS[which], rule["rule_id"], kind, n)))
        for n in range(1, CLEAN_PER_TRIAL + 1):
            cases.append(_assemble(f"{nct}-C{n}", trial, None, "clean", None, reference, cat, _rng(SEEDS[which], nct, "clean", n)))
    return cases
