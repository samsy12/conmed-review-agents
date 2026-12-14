"""The lookup tools: each agent gets only its own, bad calls come back as errors the model can read, and every call
leaves a receipt."""

import pytest

from conmed.tools import ALL_TOOLS, SCHEMAS, Toolbox, compact, days_between


def box(*names, reference="2027-03-01"):
    return Toolbox(names or ALL_TOOLS, reference, owner="test")


def test_lookup_medication_resolves_brands_and_forms():
    result = box().call("lookup_medication", {"name": "Flonase nasal spray"})
    assert result["matches"][0]["ingredients"] == ["fluticasone"]
    assert result["matches"][0]["systemic"] is False and result["matches"][0]["route"] == "intranasal"
    unknown = box().call("lookup_medication", {"name": "Zorblax 5 mg"})
    assert unknown["matches"] == [] and "Do not guess" in unknown["note"]


def test_drug_facts_gives_classes_and_fda_rows():
    facts = box().call("drug_facts", {"ingredient": "itraconazole"})
    assert facts["found"] and {"system": "CYP3A", "role": "inhibitor", "strength": "strong"} in facts["fda_interaction_table"]
    none = box().call("drug_facts", {"ingredient": "atorvastatin"})
    assert none["fda_interaction_table"] == [] and "no inhibitor or inducer row" in none["fda_note"]
    by_brand = box().call("drug_facts", {"ingredient": "Coumadin"})
    assert by_brand["ingredient"] == "warfarin" and "anticoagulant" in " ".join(by_brand["classes"])
    assert box().call("drug_facts", {"ingredient": "zorblax"})["found"] is False


def test_arithmetic_tools():
    assert box().call("prednisone_equivalent", {"ingredient": "methylprednisolone", "mg_per_day": 16})["prednisone_mg_per_day"] == 20
    assert "error" in box().call("prednisone_equivalent", {"ingredient": "warfarin", "mg_per_day": 5})
    assert box().call("days_before_reference", {"date": "2027-02-01"})["days_before_reference"] == 28
    assert days_between("2027-03-01", "2027-02-01") == 28


@pytest.mark.parametrize("name,args", [
    ("days_before_reference", {"date": "last Tuesday"}),          # not a date
    ("days_before_reference", {}),                                # missing argument
    ("prednisone_equivalent", {"ingredient": "prednisone", "mg_per_day": "a lot"}),
    ("drug_facts", {"ingredient": "warfarin", "extra": 1}),       # an argument the tool does not have
])
def test_bad_calls_return_an_error_and_never_raise(name, args):
    tools = box()
    result = tools.call(name, args)
    assert "error" in result and "bad arguments" in result["error"]
    assert tools.receipts[-1]["result"] == result


def test_an_agent_cannot_call_a_tool_it_was_not_given():
    tools = box("lookup_medication")
    assert [s["function"]["name"] for s in tools.schemas] == ["lookup_medication"]
    result = tools.call("drug_facts", {"ingredient": "warfarin"})
    assert "not one of your tools" in result["error"]
    with pytest.raises(ValueError):
        Toolbox(("delete_everything",), "2027-03-01")


def test_every_call_leaves_a_numbered_receipt_with_its_owner():
    shared: list = []
    first = Toolbox(("drug_facts",), "2027-03-01", receipts=shared, owner="checker E2")
    second = Toolbox(("days_before_reference",), "2027-03-01", receipts=shared, owner="checker E9")
    first.call("drug_facts", {"ingredient": "warfarin"})
    second.call("days_before_reference", {"date": "2027-02-01"})
    assert [(r["n"], r["agent"], r["tool"]) for r in shared] == [(1, "checker E2", "drug_facts"), (2, "checker E9", "days_before_reference")]
    assert shared[0]["args"] == {"ingredient": "warfarin"} and shared[0]["result"]["found"]


def test_schemas_are_closed_and_complete():
    assert set(SCHEMAS) == set(ALL_TOOLS) == {"lookup_medication", "drug_facts", "prednisone_equivalent", "days_before_reference"}
    for schema in SCHEMAS.values():
        parameters = schema["function"]["parameters"]
        assert parameters["additionalProperties"] is False and set(parameters["required"]) == set(parameters["properties"])


def test_a_receipt_is_stored_in_a_short_form_that_keeps_what_an_alert_rests_on():
    tools = Toolbox(ALL_TOOLS, "2027-03-01", owner="single")
    tools.call("lookup_medication", {"name": "Flonase nasal spray"})
    tools.call("drug_facts", {"ingredient": "itraconazole"})
    tools.call("prednisone_equivalent", {"ingredient": "methylprednisolone", "mg_per_day": 16})
    tools.call("days_before_reference", {"date": "2027-02-01"})
    tools.call("days_before_reference", {"date": "soon"})
    product, facts, dose, days, error = [compact(r) for r in tools.receipts]
    assert product == {"agent": "single", "tool": "lookup_medication", "args": {"name": "Flonase nasal spray"}, "result": {"matches": [
        {"ingredients": ["fluticasone"], "route": "intranasal", "systemic": False, "kind": "drug"}]}}
    assert facts["result"]["found"] and facts["result"]["ingredient"] == "itraconazole" and set(facts["result"]) == {
        "ingredient", "found", "classes", "fda_interaction_table"}
    assert {"system": "CYP3A", "role": "inhibitor", "strength": "strong"} in facts["result"]["fda_interaction_table"]
    assert dose["result"] == {"prednisone_mg_per_day": 20.0} and days["result"] == {"days_before_reference": 28}
    assert set(error["result"]) == {"error"} and len(error["result"]["error"]) <= 160
    assert compact({"tool": "drug_facts", "args": {}}) == {"tool": "drug_facts", "args": {}, "result": {}}   # an old row without a result
