"""The code checks: an alert stands only if code can trace it, and a needs_review must have a basis. The gate may turn
an alert into a question, never the reverse."""

import pytest

from conmed.criteria import parse_criteria
from conmed.tools import Toolbox, compact
from conmed.verify import alert_problems, escalation_problems, quote_found, reference_lookups, verify

REFERENCE = "2027-03-01"
CRITERIA = parse_criteria(
    "Inclusion Criteria:\n* Age 18 or older\n\nExclusion Criteria:\n"
    "* Systemic corticosteroids > 10 mg/day prednisone equivalent; inhaled or topical steroids are permitted\n"
    "* Strong CYP3A4 inhibitors or inducers within 14 days\n"
    "* Live vaccine within 30 days before the first dose\n"
    "* Warfarin or other anticoagulants\n"
    "* Sensitive substrates of CYP3A4 with a narrow therapeutic index")
STEROID_TEXT = CRITERIA.by_id()["E1"].text


def fact(line, ingredient, **changes):
    base = {"line": line, "written": ingredient, "ingredients": [ingredient], "route": "oral", "systemic": True,
            "daily_dose_mg": None, "state": "ongoing", "last_dose_date": None, "start_date": None, "not_recorded": [], "note": ""}
    return {**base, **changes}


def alert(line, criterion, evidence, status="prohibited", **numbers):
    return {"line": line, "status": status, "criterion": criterion, "evidence": evidence, "reason": "r", "risk": 0.9,
            "numbers": numbers}


def looked_up(*ingredients):
    box = Toolbox(("drug_facts",), REFERENCE, owner="checker")
    for name in ingredients:
        box.call("drug_facts", {"ingredient": name})
    return box.receipts


def check(entry, med, receipts=()):
    final, checks = verify([entry], CRITERIA, [med], list(receipts), REFERENCE)
    return final[0], checks[0] if checks else None


# --- quotes --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("evidence", [
    "Systemic corticosteroids > 10 mg/day prednisone equivalent",
    "systemic corticosteroids >10mg / day prednisone equivalent",            # spacing and case
    "Systemic corticosteroids ... inhaled or topical steroids are permitted",   # words skipped
    "Systemic corticosteroids inhaled or topical steroids are permitted",       # stitched without dots
    "“Systemic corticosteroids > 10 mg/day”",                                   # typographic quotes
])
def test_real_quotes_are_found(evidence):
    assert quote_found(evidence, STEROID_TEXT)


@pytest.mark.parametrize("evidence", [
    "",
    "steroids",                                                             # too short to be evidence
    "Patients must not take any immunosuppressive medication",              # not in the criterion at all
    "Corticosteroids above ten milligrams daily are forbidden for everyone",   # a paraphrase
    "Systemic corticosteroids are never permitted, at any dose, by any route",  # true words bent into a false quote
])
def test_made_up_and_paraphrased_quotes_are_not(evidence):
    assert not quote_found(evidence, STEROID_TEXT)


# --- alerts --------------------------------------------------------------------------------------------------------

def test_a_traceable_alert_stands():
    entry, record = check(alert(1, "E2", "Strong CYP3A4 inhibitors or inducers"), fact(1, "itraconazole"), looked_up("itraconazole"))
    assert entry["status"] == "prohibited" and "downgraded" not in entry and record == {"line": 1, "criterion": "E2", "problems": [], "failed": []}


def test_a_made_up_quote_sends_the_alert_to_a_person():
    entry, record = check(alert(1, "E2", "all antifungal drugs are excluded from this trial"), fact(1, "itraconazole"), looked_up("itraconazole"))
    assert entry["status"] == "needs_review" and entry["downgraded"] and record["failed"] == ["quote"]
    assert "[Verifier: the words it quotes are not in the criterion]" in entry["reason"]


def test_a_quote_too_short_to_check_is_said_to_be_too_short():
    """ "live vaccine" is in the criterion, but two words could be in any criterion: the checker is told to quote more."""
    entry, record = check(alert(1, "E3", "live vaccine"), fact(1, "varicella vaccine"), looked_up("varicella vaccine"))
    assert entry["status"] == "needs_review" and record["problems"] == ["the evidence is too short to be checked against the criterion"]
    assert check(alert(1, "E3", "Live vaccine within 30 days"), fact(1, "varicella vaccine"), looked_up("varicella vaccine"))[0]["status"] == "prohibited"
    assert quote_found("No NSAIDs.", "No NSAIDs.") and not quote_found("NSAIDs", "No NSAIDs.")     # a very short criterion, quoted whole


def test_a_criterion_that_is_not_in_the_trial():
    entry, record = check(alert(1, "E99", "Strong CYP3A4 inhibitors"), fact(1, "itraconazole"), looked_up("itraconazole"))
    assert entry["status"] == "needs_review" and "not in the trial" in record["problems"][0]


def test_a_class_claim_needs_a_lookup_unless_the_criterion_names_the_drug():
    unchecked, record = check(alert(1, "E4", "Warfarin or other anticoagulants"), fact(1, "apixaban"))
    assert unchecked["status"] == "needs_review" and record["failed"] == ["lookup"]
    checked, _ = check(alert(1, "E4", "Warfarin or other anticoagulants"), fact(1, "apixaban"), looked_up("apixaban"))
    named, _ = check(alert(1, "E4", "Warfarin or other anticoagulants"), fact(1, "warfarin"))
    assert checked["status"] == named["status"] == "prohibited"


def test_a_lookup_by_brand_name_counts_for_its_ingredient():
    entry, _ = check(alert(1, "E4", "Warfarin or other anticoagulants"), fact(1, "apixaban"), looked_up("Eliquis"))
    assert entry["status"] == "prohibited"


def test_a_lookup_under_a_salt_name_counts_for_its_ingredient():
    """Round 1: the medication agent wrote "metoprolol succinate" where the reference says "metoprolol"."""
    salt = fact(1, "mycophenolate mofetil")
    assert check(alert(1, "E1", "Systemic corticosteroids > 10 mg/day"), salt, looked_up("mycophenolate"))[0]["status"] == "prohibited"
    assert check(alert(1, "E1", "Systemic corticosteroids > 10 mg/day"), fact(1, "mycophenolate"), looked_up("mycophenolate mofetil"))[0]["status"] == "prohibited"
    named = fact(1, "warfarin sodium")           # the criterion names warfarin, whatever salt the agent wrote
    assert check(alert(1, "E4", "Warfarin or other anticoagulants"), named)[0]["status"] == "prohibited"


def test_the_dose_converter_is_a_lookup_of_the_drug_and_the_product_finder_is_not():
    """Round 1: three right alerts for methylprednisolone were sent to a person because the checker had used the
    converter and not drug_facts. The converter answers only for a steroid the reference has."""
    box = Toolbox(("prednisone_equivalent", "lookup_medication", "days_before_reference"), REFERENCE, owner="checker")
    box.call("lookup_medication", {"name": "Medrol 16 mg"})
    box.call("days_before_reference", {"date": "2027-02-01"})
    steroid, quote = fact(1, "methylprednisolone", daily_dose_mg=16.0), "Systemic corticosteroids > 10 mg/day prednisone equivalent"
    assert reference_lookups(["methylprednisolone"], box.receipts) == (False, [])
    assert check(alert(1, "E1", quote), steroid, box.receipts)[1]["failed"] == ["lookup"]
    box.call("prednisone_equivalent", {"ingredient": "warfarin", "mg_per_day": 5})            # an error: not a receipt for anything
    box.call("prednisone_equivalent", {"ingredient": "methylprednisolone", "mg_per_day": 16})
    assert reference_lookups(["methylprednisolone"], box.receipts) == (True, [])
    assert reference_lookups(["warfarin"], box.receipts) == (False, [])
    assert check(alert(1, "E1", quote, prednisone_mg_per_day=20), steroid, box.receipts)[0]["status"] == "prohibited"
    # the converter does not show a drug's rows in FDA's table, so a claim about an enzyme still needs drug_facts
    inducer = fact(1, "dexamethasone", daily_dose_mg=8.0)
    box.call("prednisone_equivalent", {"ingredient": "dexamethasone", "mg_per_day": 8})
    assert check(alert(1, "E2", "Strong CYP3A4 inhibitors or inducers"), inducer, box.receipts)[1]["failed"] == ["table"]


def test_the_stored_short_receipts_give_the_same_verdicts():
    """Reviews are stored with short receipts; the checks must read them as they read the full ones."""
    receipts = looked_up("itraconazole", "diltiazem", "zorblax", "Eliquis")
    short = [compact(r) for r in receipts]
    assert all(set(r) == {"agent", "tool", "args", "result"} for r in short) and "fda_note" not in str(short)
    for ingredient, criterion, quote in (("itraconazole", "E2", "Strong CYP3A4 inhibitors or inducers"), ("diltiazem", "E2", "Strong CYP3A4 inhibitors"),
                                         ("zorblax", "E4", "other anticoagulants"), ("apixaban", "E4", "Warfarin or other anticoagulants")):
        entry, med = alert(1, criterion, quote), fact(1, ingredient)
        assert check(entry, med, receipts) == check(entry, med, short)


def test_alert_problems_is_the_gate_for_one_alert():
    text, steroid = CRITERIA.by_id()["E1"].text, fact(1, "methylprednisolone", daily_dose_mg=4.0)
    assert alert_problems(alert(1, "E1", "Systemic corticosteroids > 10 mg/day"), text, steroid, looked_up("methylprednisolone"), REFERENCE) == []
    problems = alert_problems(alert(1, "E1", "no steroids of any kind", prednisone_mg_per_day=99), text, steroid, [], REFERENCE)
    assert [check for check, _ in problems] == ["quote", "lookup", "numbers"]
    assert alert_problems(alert(1, "E9", "x"), None, steroid, [], REFERENCE)[0] == ("quote", "the criterion it cites is not in the trial")


# --- escalations -----------------------------------------------------------------------------------------------------

DISCRETION_TEXT = "Therapeutic anticoagulation. Factor Xa inhibitors may be allowed following discussion with the Sponsor."


@pytest.mark.parametrize("entry,line,problem", [
    ({"basis": "discretion", "evidence": "may be allowed following discussion with the Sponsor"}, "apixaban 5 mg twice daily; ongoing", None),
    ({"basis": "not_recorded", "evidence": ""}, "prednisone (dose not recorded) once daily; ongoing", None),
    ({"basis": "", "evidence": ""}, "flu shot, given recently, date not recorded", None),            # code can see it on the line
    ({"basis": "discretion", "evidence": "the investigator should confirm"}, "apixaban 5 mg twice daily; ongoing",
     "the words quoted for the discretion are not in the criterion"),
    ({"basis": "not_recorded", "evidence": ""}, "apixaban 5 mg twice daily; ongoing",
     "the list does not mark a dose or a date on this line as not recorded"),
    ({"basis": "", "evidence": "Therapeutic anticoagulation"}, "apixaban 5 mg twice daily; ongoing", "it does not say why a person must decide"),
    ({}, "apixaban 5 mg twice daily; ongoing", "it does not say why a person must decide"),
])
def test_a_needs_review_must_have_a_basis_that_code_can_see(entry, line, problem):
    assert escalation_problems(entry, DISCRETION_TEXT, line) == ([("basis", problem)] if problem else [])


def test_a_failed_lookup_is_not_a_receipt():
    entry, record = check(alert(1, "E4", "other anticoagulants"), fact(1, "zorblax"), looked_up("zorblax"))
    assert entry["status"] == "needs_review" and record["failed"] == ["lookup"]


@pytest.mark.parametrize("ingredient,stands", [
    ("itraconazole", True),    # strong inhibitor
    ("rifampin", True),        # strong inducer
    ("diltiazem", False),      # moderate inhibitor: the criterion asks for strong
    ("atorvastatin", False),   # no row at all
])
def test_the_looked_up_table_must_list_the_drug_the_way_the_quote_says(ingredient, stands):
    entry, record = check(alert(1, "E2", "Strong CYP3A4 inhibitors or inducers within 14 days"), fact(1, ingredient), looked_up(ingredient))
    assert (entry["status"] == "prohibited") is stands
    if not stands:
        assert record["failed"] == ["table"] and f"does not list {ingredient} as a strong" in record["problems"][0]


def test_the_table_check_keeps_out_of_criteria_it_cannot_judge():
    substrate, _ = check(alert(1, "E5", "Sensitive substrates of CYP3A4"), fact(1, "atorvastatin"), looked_up("atorvastatin"))
    other_class, _ = check(alert(1, "E4", "Warfarin or other anticoagulants"), fact(1, "apixaban"), looked_up("apixaban"))
    assert substrate["status"] == other_class["status"] == "prohibited"


def test_systemic_in_the_quote_and_a_spray_on_the_list():
    spray = fact(1, "fluticasone", route="intranasal", systemic=False)
    entry, record = check(alert(1, "E1", "Systemic corticosteroids > 10 mg/day prednisone equivalent"), spray, looked_up("fluticasone"))
    assert entry["status"] == "needs_review" and record["failed"] == ["route"] and "not systemic (intranasal)" in record["problems"][0]
    tablet = fact(1, "prednisone", daily_dose_mg=20.0)
    assert check(alert(1, "E1", "Systemic corticosteroids > 10 mg/day prednisone equivalent"), tablet, looked_up("prednisone"))[0]["status"] == "prohibited"
    # a quote that itself speaks of local routes is beyond what code can judge
    assert check(alert(1, "E1", "Systemic corticosteroids ... inhaled or topical steroids are permitted"), spray, looked_up("fluticasone"))[0]["status"] == "prohibited"


def test_stated_numbers_must_match_the_computed_ones():
    steroid = fact(1, "methylprednisolone", daily_dose_mg=8.0)          # 8 mg = 10 mg of prednisone
    quote = "Systemic corticosteroids > 10 mg/day prednisone equivalent"
    wrong, record = check(alert(1, "E1", quote, prednisone_mg_per_day=40), steroid, looked_up("methylprednisolone"))
    assert wrong["status"] == "needs_review" and record["failed"] == ["numbers"] and "gives 10" in record["problems"][0]
    assert check(alert(1, "E1", quote, prednisone_mg_per_day=10), steroid, looked_up("methylprednisolone"))[0]["status"] == "prohibited"

    vaccine = fact(1, "varicella vaccine", route="subcutaneous", state="single_dose", last_dose_date="2027-01-10")   # 50 days before
    quote = "Live vaccine within 30 days before the first dose"
    wrong, record = check(alert(1, "E3", quote, days_before_reference=20), vaccine, looked_up("varicella vaccine"))
    assert wrong["status"] == "needs_review" and "the dates give 50" in record["problems"][0]
    assert check(alert(1, "E3", quote, days_before_reference=50), vaccine, looked_up("varicella vaccine"))[0]["status"] == "prohibited"


def test_every_failed_check_is_reported():
    steroid = fact(1, "methylprednisolone", daily_dose_mg=4.0)   # not named in E1, never looked up, 4 mg = 5 mg of prednisone
    entry, record = check(alert(1, "E1", "no steroids of any kind", prednisone_mg_per_day=99), steroid)
    assert record["failed"] == ["lookup", "numbers", "quote"] and len(record["problems"]) == 3
    assert entry["status"] == "needs_review" and all(problem in entry["reason"] for problem in record["problems"])


def test_the_verifier_never_clears_and_never_raises_an_alert():
    entries = [alert(1, "E1", "made up", status="needs_review"), alert(2, "", "", status="ok"), alert(3, "E2", "made up")]
    meds = [fact(1, "prednisone"), fact(2, "atorvastatin"), fact(3, "itraconazole")]
    final, checks = verify(entries, CRITERIA, meds, [], REFERENCE)
    assert [e["status"] for e in final] == ["needs_review", "ok", "needs_review"]
    assert [c["line"] for c in checks] == [3]                    # only alerts are checked
    assert entries[2]["status"] == "prohibited"                  # the input is not changed
    assert final[2]["risk"] == 0.9                               # the checker's risk is kept; only the status moves


def test_an_alert_on_a_line_the_medication_agent_could_not_identify():
    final, checks = verify([alert(1, "E4", "Warfarin or other anticoagulants")], CRITERIA, [], [], REFERENCE)
    assert final[0]["status"] == "needs_review" and checks[0]["failed"] == ["lookup"]
