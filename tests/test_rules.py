"""The answer key in code: clauses decide in order, limits are strict, windows count from the reference date."""

import pytest

from conmed.criteria import parse_criteria
from conmed.rules import Med, apply_rule, apply_trial, decide, load_rules, worst
from conmed.run import trial_inputs

REFERENCE = "2027-03-01"


def med(cat, key, **changes):
    product = cat.by_key[key]
    base = dict(line=1, product=key, ingredients=product["ingredients"], classes=product["classes"], route=product["route"],
                status="ongoing", daily_dose=None, start="2026-01-01", last=None)
    return Med(**{**base, **changes})


def rule(rules, rule_id):
    return next(r for t in rules.values() for r in t["rules"] if r["rule_id"] == rule_id)


STEROIDS = "NCT05665361-E8"      # systemic corticosteroids > 10 mg/day of prednisone; non-systemic routes are eligible
CYP3A = "NCT05665361-E12"        # strong inhibitors or inducers of CYP3A
HERBAL = "NCT05665361-E13"       # herbal supplements within 14 days


@pytest.mark.parametrize("key,dose,expected", [
    ("prednisone (oral)", 20, "prohibited"),
    ("prednisone (oral)", 10, "ok"),            # ">10 mg" does not include 10 mg
    ("prednisone (oral)", 10.5, "prohibited"),
    ("methylprednisolone (oral)", 8, "ok"),     # 8 mg = 10 mg of prednisone: at the limit, not over it
    ("methylprednisolone (oral)", 16, "prohibited"),
    ("dexamethasone (oral)", 4, "prohibited"),  # 4 mg = 26.7 mg of prednisone
])
def test_steroid_limit_is_applied_in_prednisone_equivalents(rules, cat, key, dose, expected):
    assert apply_rule(rule(rules, STEROIDS), med(cat, key, daily_dose=dose), REFERENCE, cat).status == expected


def test_a_named_exception_decides_before_the_prohibition(rules, cat):
    spray = next(p["key"] for p in cat.products if "glucocorticoid" in p["classes"] and p["route"] == "intranasal")
    outcome = apply_rule(rule(rules, STEROIDS), med(cat, spray, daily_dose=None), REFERENCE, cat)
    assert outcome.status == "ok" and outcome.clause == 0 and "not taken systemically" in outcome.why


def test_a_missing_dose_goes_to_a_person_not_to_a_guess(rules, cat):
    outcome = apply_rule(rule(rules, STEROIDS), med(cat, "prednisone (oral)", daily_dose=None, missing=["dose"]), REFERENCE, cat)
    assert (outcome.status, outcome.missing) == ("needs_review", "dose")


def test_a_rule_about_current_use_does_not_cover_a_stopped_medication(rules, cat):
    stopped = med(cat, "prednisone (oral)", daily_dose=40, status="stopped", last="2027-02-20")
    assert apply_rule(rule(rules, STEROIDS), stopped, REFERENCE, cat).status == "ok"


def test_strength_in_fdas_table_decides_cyp_rules(rules, cat):
    cyp = rule(rules, CYP3A)
    assert apply_rule(cyp, med(cat, "itraconazole (oral)"), REFERENCE, cat).status == "prohibited"   # strong inhibitor
    assert apply_rule(cyp, med(cat, "rifampin (oral)"), REFERENCE, cat).status == "prohibited"       # strong inducer
    assert apply_rule(cyp, med(cat, "diltiazem (oral)"), REFERENCE, cat).status == "ok"              # moderate
    assert apply_rule(cyp, med(cat, "atorvastatin (oral)"), REFERENCE, cat).status == "ok"           # no row


@pytest.mark.parametrize("last,expected", [("2027-02-20", "prohibited"), ("2027-02-15", "prohibited"), ("2027-02-14", "ok")])
def test_time_windows_count_back_from_the_reference_date(rules, cat, last, expected):
    herb = next(p["key"] for p in cat.products if "herbal_supplement" in p["classes"])
    stopped = med(cat, herb, status="stopped", last=last)   # 14 days before 2027-03-01 is 2027-02-15
    assert apply_rule(rule(rules, HERBAL), stopped, REFERENCE, cat).status == expected
    assert apply_rule(rule(rules, HERBAL), med(cat, herb), REFERENCE, cat).status == "prohibited"   # ongoing is inside any window


def test_a_stopped_medication_without_a_date_cannot_be_placed_in_a_window(rules, cat):
    herb = next(p["key"] for p in cat.products if "herbal_supplement" in p["classes"])
    outcome = apply_rule(rule(rules, HERBAL), med(cat, herb, status="stopped", last=None, missing=["last_date"]), REFERENCE, cat)
    assert (outcome.status, outcome.missing) == ("needs_review", "last_date")


def test_the_trial_takes_the_strictest_rule_and_names_its_criterion(rules, cat):
    trial = rules["NCT05665361"]
    outcome = apply_trial(trial, med(cat, "itraconazole (oral)"), REFERENCE, cat)
    assert (outcome.status, outcome.criterion, outcome.rule_id) == ("prohibited", "E12", CYP3A)
    assert apply_trial(trial, med(cat, "atorvastatin (oral)"), REFERENCE, cat).status == "ok"


def test_decision_rule():
    assert decide(["ok", "prohibited", "needs_review"]) == "violation"
    assert decide(["ok", "needs_review"]) == "needs_review"
    assert decide(["ok", "ok"]) == "clear" and decide([]) == "clear"
    assert worst(["ok", "needs_review", "prohibited"]) == "prohibited" and worst([]) == "ok"


def test_discretion_and_exceptions_in_an_anticoagulant_rule(rules, cat):
    """NCT04606446 E6: low molecular weight heparin is allowed by name; warfarin and factor Xa inhibitors need the sponsor."""
    anticoagulants = rule(rules, "NCT04606446-E6")
    lmwh = next(p["key"] for p in cat.products if "low_molecular_weight_heparin" in p["classes"])
    assert apply_rule(anticoagulants, med(cat, lmwh), REFERENCE, cat).status == "ok"
    assert apply_rule(anticoagulants, med(cat, "warfarin (oral)"), REFERENCE, cat).status == "needs_review"


# --- the curated file ----------------------------------------------------------------------------------------------

def test_split_is_by_trial_and_fixed(rules):
    sets = {nct: t["set"] for nct, t in rules.items()}
    assert sorted(set(sets.values())) == ["dev", "test"]
    assert (list(sets.values()).count("dev"), list(sets.values()).count("test")) == (10, 20)
    assert sum(len(t["rules"]) for t in rules.values()) == 44


def test_every_rule_quotes_its_criterion_from_the_registry_record(rules):
    """A rule spec must sit beside the real criterion text it was read from, word for word."""
    inputs = trial_inputs()
    for nct, trial in rules.items():
        by_id = inputs[nct][1].by_id()
        assert len(by_id) == trial["n_criteria"], nct
        for r in trial["rules"]:
            assert r["criterion"] in by_id, r["rule_id"]
            assert by_id[r["criterion"]].text == r["criterion_text"], r["rule_id"]
            assert r["rule_id"] == f"{nct}-{r['criterion']}" and r["clauses"]


def test_clauses_use_only_known_fields_and_known_drug_facts(rules, cat):
    classes = {c for p in cat.products for c in p["classes"]}
    systems = {row["system"] for entry in cat.ingredients.values() for row in entry["fda_table"]}
    for trial in rules.values():
        for r in trial["rules"]:
            for clause in r["clauses"]:
                assert clause["outcome"] in ("prohibited", "review", "allowed")
                assert set(clause["match"]) <= {"classes_any", "ingredients_any", "fda", "systemic"} and clause["match"]
                assert set(clause.get("when", {})) <= {"pred_eq_gt", "pred_eq_lte", "daily_dose_gt", "daily_dose_lte", "within_days", "duration_gt_days"}
                assert set(clause["match"].get("classes_any", [])) <= classes, r["rule_id"]
                assert set(clause["match"].get("ingredients_any", [])) <= set(cat.ingredients), r["rule_id"]
                assert all(f["system"] in systems and f["role"] in ("inhibitor", "inducer") for f in clause["match"].get("fda", []))
            assert all(key in cat.by_key for key in r["look_alikes"]), r["rule_id"]


def test_criteria_parse_the_same_way_twice():
    text = "Inclusion Criteria:\n* Age 18 or older\n* ECOG 0-1\n\nExclusion Criteria:\n* Live vaccine within 30 days\n"
    first, second = parse_criteria(text), parse_criteria(text)
    assert [c.id for c in first.all] == ["I1", "I2", "E1"] == [c.id for c in second.all]
    assert load_rules() == load_rules()


@pytest.mark.parametrize("which", ["dev", "test"])
def test_no_line_of_the_study_sets_depends_on_how_a_missing_fact_is_counted(which, rules, cat, dev_cases, test_cases):
    """The rules of the study stop at the first fact a clause needs that is not recorded, in a fixed order (window,
    duration, dose). That can ask for a fact that could not change the answer. The exact reading, used for the
    constructed set, counts a fact as missing only when every recorded condition holds. Here every line of both
    sets is graded both ways, and the answers are the same: the order has no effect on either answer key."""
    exact = {nct: {**trial, "rules": [{**rule, "missing_only_if_decisive": True} for rule in trial["rules"]]} for nct, trial in rules.items()}
    lines = 0
    for case in (dev_cases if which == "dev" else test_cases):
        for line, expected in zip(case["medications"], case["expected"]):
            outcome = apply_trial(exact[case["nct_id"]], Med(**{k: line[k] for k in Med.__dataclass_fields__}), case["reference_date"], cat)
            assert (outcome.status, outcome.criterion, outcome.missing) == (expected["status"], expected["criterion"], expected["missing"]), case["case_id"]
            lines += 1
    assert lines == {"dev": 899, "test": 2134}[which]
