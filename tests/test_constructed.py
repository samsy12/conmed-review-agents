"""The constructed set: criteria written from their rules, so that the answer key rests on no reading of a criterion."""

import json
import re
import sys

import pytest

from conmed import constructed, run
from conmed.agents import SYSTEMS, make_reviewer
from conmed.cases import build_cases, shown
from conmed.constructed import GLUCO, clashes, conflicts, criterion_text, sentence
from conmed.fakes import ScriptedConmedLLM
from conmed.rules import Med, apply_rule
from conmed.utils import load_jsonl


@pytest.fixture(scope="module")
def made():
    return constructed.load_rules()


@pytest.fixture(scope="module")
def made_cases(made):
    return build_cases(made, constructed.SET)


@pytest.fixture(scope="module")
def made_inputs():
    return run.trial_inputs(constructed.SET)


def clause(outcome, match, **when):
    return {"match": match, "outcome": outcome, **({"when": when} if when else {})}


# --- the mapping from a clause to a sentence, pinned word for word -------------------------------------------------------

@pytest.mark.parametrize("given,written", [
    (clause("prohibited", {"classes_any": ["anticoagulant"]}), "Current use of anticoagulants."),
    (clause("prohibited", {"classes_any": ["live_vaccine"]}, within_days=21),
     "Use of live vaccines in the 21 days before the first dose of study treatment."),
    (clause("prohibited", {**GLUCO, "systemic": True}, pred_eq_gt=7.5),
     "Current use of glucocorticoids taken by mouth or by injection at more than 7.5 mg of prednisone a day (or the equivalent "
     "dose of another glucocorticoid)."),
    (clause("prohibited", {**GLUCO, "systemic": True}, pred_eq_gt=5, duration_gt_days=14),
     "Current use of glucocorticoids taken by mouth or by injection at more than 5 mg of prednisone a day (or the equivalent "
     "dose of another glucocorticoid) for more than 14 days."),
    (clause("review", {**GLUCO, "systemic": True}, pred_eq_lte=15),
     "Glucocorticoids taken by mouth or by injection at 15 mg of prednisone a day or less (or the equivalent dose of another "
     "glucocorticoid) are allowed only with the approval of the medical monitor."),
    (clause("allowed", {**GLUCO, "systemic": False}),
     "Glucocorticoids that are inhaled, sprayed into the nose, applied to the skin or injected into a joint are allowed."),
    (clause("prohibited", {"fda": [{"system": "CYP3A", "role": "inhibitor", "strengths": ["strong", "moderate"]}]}),
     "Current use of medications that FDA's table of examples lists as strong or moderate inhibitors of CYP3A."),
    (clause("prohibited", {"fda": [{"system": "P-gp", "role": "inhibitor"}]}),
     "Current use of medications that FDA's table of examples lists as inhibitors of P-gp."),
    (clause("prohibited", {"ingredients_any": ["warfarin"]}, daily_dose_gt=1), "Current use of warfarin at more than 1 mg a day."),
    (clause("allowed", {"ingredients_any": ["warfarin"]}, daily_dose_lte=1), "Warfarin at 1 mg a day or less is allowed."),
    (clause("prohibited", {"classes_any": ["vitamin_k_antagonist", "factor_xa_inhibitor", "direct_thrombin_inhibitor"]}),
     "Current use of vitamin K antagonists, factor Xa inhibitors or direct thrombin inhibitors."),   # any of them: "or"
    (clause("allowed", {"classes_any": ["h2_blocker", "vitamin_or_mineral"]}), "H2 blockers and vitamin and mineral supplements are allowed."),
    (clause("review", {"classes_any": ["factor_xa_inhibitor"]}), "Factor Xa inhibitors are allowed only with the approval of the medical monitor."),
    (clause("prohibited", {"classes_any": ["immunosuppressant"]}, within_days=14),
     "Use of immunosuppressive medications other than glucocorticoids in the 14 days before the first dose of study treatment."),
])
def test_a_clause_is_written_as_one_sentence(given, written):
    assert sentence(given) == written


def test_a_criterion_is_its_clauses_sentence_by_sentence_as_the_agents_read_it(made, made_inputs):
    """What an agent is shown for a rule is exactly what the rule's clauses were written into: nothing added by hand."""
    seen = 0
    for nct, trial in made.items():
        criteria = made_inputs[nct][1].by_id()
        for rule in trial["rules"]:
            plain = [{k: v for k, v in c.items() if k != "why"} for c in rule["clauses"]]
            assert criteria[rule["criterion"]].text == rule["criterion_text"] == criterion_text(plain) == " ".join(sentence(c) for c in plain)
            assert [c["why"] for c in rule["clauses"]] == [sentence(c) for c in plain] and rule["missing_only_if_decisive"] is True
            seen += 1
    assert seen == 16 and len(made) == constructed.PROTOCOLS == 8
    assert sorted(r["family"] for t in made.values() for r in t["rules"]) == sorted(name for name, _, _ in constructed.FAMILIES)


def test_no_medication_fits_two_clauses_of_a_rule_differently(made):
    """Then the order of the sentences cannot change an answer, and each can be read by itself."""
    for trial in made.values():
        for rule in trial["rules"]:
            assert conflicts(rule) == []
    careless = {"rule_id": "X", "label": "", "clauses": [clause("allowed", {"ingredients_any": ["aspirin"]}, daily_dose_lte=81),
                                                         clause("prohibited", {"ingredients_any": ["aspirin"]})]}
    found = conflicts(careless)   # "aspirin is not allowed" after "81 mg is allowed" leans on the order: the check catches it
    assert found and all("aspirin" in line and "['allowed', 'prohibited']" in line for line in found)


def test_the_two_rules_of_a_protocol_never_allow_and_restrict_the_same_medication(made):
    for trial in made.values():
        first, second = (rule["clauses"] for rule in trial["rules"])
        assert clashes(first, second) == []
        assert len({rule["criterion"] for rule in trial["rules"]}) == 2
    heparin_allowed = [clause("allowed", {"classes_any": ["low_molecular_weight_heparin"]})]
    assert clashes(heparin_allowed, [clause("prohibited", {"classes_any": ["anticoagulant"]})]) == [
        "enoxaparin (subcutaneous) 80 mg (ongoing)"]


def test_the_other_criteria_of_a_protocol_restrict_no_medication(made, made_inputs, cat):
    """Everything outside the generated rules is about age, laboratory values, pregnancy and the like."""
    names = {name.lower() for product in cat.products for name in cat.names_of(product) if len(name) > 3}
    words = re.compile(r"medic|steroid|cortico|vaccin|antibiotic|supplement|inhibit|induc|anticoag|herbal|probiotic|vitamin|"
                       r"immunosuppress|antiviral|infection|chemotherapy|hormon", re.I)
    checked = 0
    for nct, trial in made.items():
        rule_ids = {rule["criterion"] for rule in trial["rules"]}
        for criterion in made_inputs[nct][1].all:
            if criterion.id in rule_ids:
                continue
            assert not words.search(criterion.text), (nct, criterion.text)
            assert not any(re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", criterion.text.lower()) for name in names), criterion.text
            checked += 1
    assert checked > 90


def test_the_set_is_the_same_on_every_build(made, made_cases):
    rules, records = constructed.build()
    assert json.loads(constructed.RULES.read_text()) == rules
    assert load_jsonl(constructed.TRIALS) == records
    assert constructed.RECORDS.read_text() == constructed.records_text(rules, records), "run: python -m conmed.constructed build"
    assert load_jsonl(constructed.FOLDER / "cases.jsonl") == made_cases, "run: python -m conmed.run cases --set constructed"
    assert constructed.build() == (rules, records)


def test_the_cases_cover_every_rule_and_every_kind(made_cases, made):
    assert len(made_cases) == 159 and {c["set"] for c in made_cases} == {constructed.SET}
    kinds = {kind: sum(c["kind"] == kind for c in made_cases) for kind in ("prohibited", "discretion", "missing", "near_miss", "clean")}
    assert kinds == {"prohibited": 55, "discretion": 3, "missing": 20, "near_miss": 65, "clean": 16}
    tested = {c["rule_id"] for c in made_cases if c["rule_id"]}
    assert tested == {rule["rule_id"] for trial in made.values() for rule in trial["rules"]}
    assert sum(1 for c in made_cases if c["decoy_line"]) == 79


def med(cat, key, **changes):
    product = cat.by_key[key]
    base = dict(line=1, product=key, ingredients=product["ingredients"], classes=product["classes"], route=product["route"],
                status="ongoing", daily_dose=None, start="2026-01-01", last=None)
    return Med(**{**base, **changes})


def test_a_fact_counts_as_missing_only_when_the_answer_depends_on_it(cat):
    """Glucocorticoids above 5 mg of prednisone a day for more than 14 days. A start date that is not recorded matters
    for 20 mg of prednisone, and not for hydrocortisone at 5 mg of prednisone, which is under the limit whatever the
    date. The rules of the main study stop at the first fact that is not recorded (conmed/rules.py); these do not."""
    spec = {"rule_id": "X-E1", "criterion": "E1", "missing_only_if_decisive": True,
            "clauses": [clause("prohibited", {**GLUCO, "systemic": True}, pred_eq_gt=5, duration_gt_days=14)]}
    reference = "2027-03-01"

    def status(rule, key, **facts):
        outcome = apply_rule(rule, med(cat, key, **facts), reference, cat)
        return outcome.status, outcome.missing

    assert status(spec, "prednisone (oral)", daily_dose=20, start=None) == ("needs_review", "start_date")
    assert status(spec, "hydrocortisone (oral)", daily_dose=20, start=None) == ("ok", "")          # 20 mg is 5 mg of prednisone
    assert status(spec, "prednisone (oral)", daily_dose=None, start="2026-06-01") == ("needs_review", "dose")
    assert status(spec, "prednisone (oral)", daily_dose=None, start="2027-02-25") == ("ok", "")    # four days: too short whatever the dose
    assert status(spec, "prednisone (oral)", daily_dose=20, start="2026-06-01") == ("prohibited", "")
    in_order = {**spec, "missing_only_if_decisive": False}                                        # the main study's way
    assert status(in_order, "hydrocortisone (oral)", daily_dose=20, start=None) == ("needs_review", "start_date")
    assert status(in_order, "prednisone (oral)", daily_dose=20, start=None) == ("needs_review", "start_date")


def test_a_model_that_makes_no_mistakes_gets_every_constructed_case_right(made, made_cases, made_inputs):
    """The generated wording goes through the whole pipeline unbent: every line comes out as the key has it, and the
    code checks send back none of the team's answers (their quotes, lookups and numbers stand on this wording too)."""
    flawless = ScriptedConmedLLM(made_cases, made, faults=False)
    for system in SYSTEMS:
        review_case = make_reviewer(system, flawless)
        for case in made_cases:
            review = review_case(*made_inputs[case["nct_id"]], shown(case))
            assert [m["status"] for m in review.medications] == [e["status"] for e in case["expected"]], (system, case["case_id"])
            assert review.decision == case["decision"]
            if system == "team":
                assert not any(c["returned"] for c in review.detail["checkers"]), case["case_id"]
                assert [r["criterion"] for r in review.detail["rules"]][:2] == [r["criterion"] for r in made[case["nct_id"]]["rules"]]


def test_the_constructed_set_opens_with_the_test_set(tmp_path, monkeypatch):
    """A real model reviews it only with the prompts and code frozen for the test set, so it cannot be tuned on."""
    monkeypatch.setattr(run, "FREEZE", tmp_path / "data" / "test" / "freeze.json")
    monkeypatch.setenv("LLM_MODEL", "a-real-model")
    monkeypatch.setattr(sys, "argv", ["run", "review", "--set", constructed.SET, "--limit", "2"])
    before = (constructed.FOLDER / "reviews.jsonl").exists()
    with pytest.raises(run.Halt, match="the constructed set is run once.*the test set is closed: the prompts and the code have not been frozen"):
        run.main()
    assert (constructed.FOLDER / "reviews.jsonl").exists() == before
    monkeypatch.setattr(sys, "argv", ["run", "review", "--set", constructed.SET, "--limit", "2", "--scripted", "--data-dir", str(tmp_path / "dry")])
    run.main()                                                    # the dry run is not held back
    assert len(load_jsonl(tmp_path / "dry" / "reviews.jsonl")) == 6
