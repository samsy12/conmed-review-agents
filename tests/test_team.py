"""The systems end to end with the scripted model: answers have the right shape, the team keeps its trace, and the
LangGraph graph does what the plain-Python team does."""

import json

import pytest

from conmed import agents
from conmed.agents import (DEFAULT_RISK, SYSTEMS, check_rule, clean_findings, clean_review, make_reviewer, merge, normalize,
                           read_rules, run_team_plain)
from conmed.cases import shown
from conmed.criteria import parse_criteria
from conmed.llm import LLMResponse, ToolCall
from conmed.rules import decide
from conmed.runtime import REJECTED, AgentRun


def pick(cases, kind, n=1, **where):
    found = [c for c in cases if c["kind"] == kind and all(c[k] == v for k, v in where.items())]
    return found[:n] if n > 1 else found[0]


def sample(cases, per_kind=4):
    out = []
    for kind in ("prohibited", "near_miss", "missing", "discretion", "clean"):
        out += [c for c in cases if c["kind"] == kind][::max(1, len([c for c in cases if c["kind"] == kind]) // per_kind)][:per_kind]
    return out


# --- cleaning what a model returns ------------------------------------------------------------------------------------

def test_clean_review_gives_one_entry_per_line_whatever_the_model_sent():
    args = {"medications": [
        {"line": 2, "status": "PROHIBITED", "criterion": "e6", "reason": "r", "evidence": "q", "ingredient": "warfarin", "risk": 1.7},
        {"line": 2, "status": "ok", "risk": 0.0},                                   # a second entry for the same line
        {"line": 3, "status": "maybe", "criterion": "E1", "risk": "high"},          # unreadable status and risk
        {"line": 9, "status": "prohibited", "risk": 0.9},                           # a line that is not on the list
        "not an object",
    ]}
    out = clean_review(args, [1, 2, 3])
    assert [m["line"] for m in out] == [1, 2, 3]
    assert out[0] == {"line": 1, "status": "ok", "criterion": "", "reason": "", "evidence": "", "risk": DEFAULT_RISK["ok"],
                      "risk_given": False, "listed": False}
    assert (out[1]["status"], out[1]["criterion"], out[1]["risk"], out[1]["risk_given"]) == ("prohibited", "E6", 1.0, True)
    assert (out[2]["status"], out[2]["risk"], out[2]["risk_given"]) == ("needs_review", DEFAULT_RISK["needs_review"], False)
    assert clean_review({}, [1])[0]["status"] == "ok" and clean_review({"medications": None}, [1])[0]["listed"] is False


def test_the_shape_of_an_answer_is_read_leniently(dev_cases):
    """A number sent as text, one name instead of a list, or 'E12:' for E12 must not cost a system its answer."""
    from conmed.agents import _criterion_id, _flag, _items, _line, _names, _number
    assert [_line(v) for v in (4, 4.0, "4", " 4 ", "4.5", "four", None, True)] == [4, 4, 4, 4, None, None, None, None]
    assert [_line(v) for v in ("Line 4", "4.", "#12", "lines 3 and 4", "")] == [4, 4, 12, None, None]
    assert _items('[{"line": 1}]') == [{"line": 1}] and _items([1]) == [1]           # a list, or the JSON text of one
    assert _items("not json") == _items(None) == _items({"line": 1}) == _items('{"line": 1}') == []
    assert [_number(v) for v in ("16", 16, "1e1", "", "nan", None, False)] == [16.0, 16.0, 10.0, None, None, None, None]
    assert [_flag(v) for v in (True, False, "true", "False", "yes", "no", 0)] == [True, False, True, False, True, False, False]
    assert _names("prednisone") == ["prednisone"] and _names(["Warfarin ", ""]) == ["warfarin"] and _names(None) == []
    assert [_criterion_id(v) for v in ("E12", "e12:", "Criterion E-12 (CYP3A)", "I 7", "exclusion 12", "", None, "E012")] == \
           ["E12", "E12", "E12", "I7", "", "", "", "E12"]

    case = pick(dev_cases, "prohibited")
    lines = [m["line"] for m in case["medications"]]

    class TypedLoosely:
        """Answers every role with the right content in the wrong types."""
        def chat(self, messages, tools=None, tool_choice=None):
            from conmed.llm import LLMResponse, ToolCall
            final = tools[-1]["function"]["name"]
            if final == "submit_medications":   # the whole list as JSON text, and "Line 3" for 3
                args = {"medications": json.dumps([{"line": f"Line {n}", "written": "x", "ingredients": "prednisone", "route": "Oral", "systemic": "true",
                                                    "daily_dose_mg": "20", "state": "ongoing", "not_recorded": "dose"} for n in lines])}
            elif final == "submit_findings":
                args = {"findings": [{"line": float(lines[0]), "evidence": "q", "reason": "r", "status": "Prohibited", "risk": "0.8",
                                      "prednisone_mg_per_day": "20", "days_before_reference": None}]}
            else:
                args = {"medications": [{"line": f"{lines[0]}", "ingredient": "x", "criterion": "Criterion e2:", "evidence": "q", "reason": "r",
                                         "status": "prohibited", "risk": "0.8"}]}
            return LLMResponse(None, [ToolCall("1", final, args)], {})

    meds, _, _ = normalize(TypedLoosely(), shown(case))
    assert len(meds) == len(lines) and meds[0]["ingredients"] == ["prednisone"] and meds[0]["systemic"] is True
    assert meds[0]["daily_dose_mg"] == 20.0 and meds[0]["not_recorded"] == ["dose"] and meds[0]["route"] == "oral"
    findings, _, _, _ = check_rule(TypedLoosely(), {"criterion": "E2", "checklist": ""}, "text", meds, shown(case))
    assert findings[0]["line"] == lines[0] and findings[0]["status"] == "prohibited" and findings[0]["numbers"] == {"prednisone_mg_per_day": 20.0}
    review = make_reviewer("single_no_tools", TypedLoosely())("header", parse_criteria("Exclusion Criteria:\n* a\n* b"), shown(case))
    assert (review.medications[0]["status"], review.medications[0]["criterion"], review.medications[0]["risk"]) == ("prohibited", "E2", 0.8)


def test_merge_takes_the_strictest_status_and_the_highest_risk_in_any_order():
    findings = [
        {"line": 1, "criterion": "E2", "status": "ok", "risk": 0.1, "risk_given": True, "reason": "allowed", "evidence": "a", "numbers": {}},
        {"line": 1, "criterion": "E9", "status": "prohibited", "risk": 0.8, "risk_given": True, "reason": "over the limit", "evidence": "b", "numbers": {"prednisone_mg_per_day": 20}},
        {"line": 1, "criterion": "E4", "status": "prohibited", "risk": 0.8, "risk_given": True, "reason": "also", "evidence": "c", "numbers": {}},
        {"line": 3, "criterion": "E2", "status": "needs_review", "risk": 0.4, "risk_given": False, "reason": "no dose", "evidence": "d", "numbers": {}},
    ]
    meds = [{"line": 1, "ingredients": ["prednisone"]}, {"line": 2, "ingredients": ["metformin"]}, {"line": 3, "ingredients": ["warfarin"]}]
    forward, backward = merge([1, 2, 3], findings, meds), merge([1, 2, 3], findings[::-1], meds)
    assert forward == backward
    assert (forward[0]["status"], forward[0]["criterion"], forward[0]["risk"]) == ("prohibited", "E4", 0.8)   # tie: lower criterion id
    assert forward[1]["status"] == "ok" and forward[1]["listed"] is False and forward[1]["risk"] == DEFAULT_RISK["ok"]
    assert (forward[2]["status"], forward[2]["criterion"], forward[2]["ingredient"]) == ("needs_review", "E2", "warfarin")


# --- single agents -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("system", ["single_no_tools", "single_tools"])
def test_single_agents_answer_every_line(system, scripted, dev_cases, inputs):
    case = pick(dev_cases, "prohibited")
    header, criteria = inputs[case["nct_id"]]
    review = make_reviewer(system, scripted)(header, criteria, shown(case))
    assert [m["line"] for m in review.medications] == [m["line"] for m in case["medications"]]
    assert review.decision == decide([m["status"] for m in review.medications])
    assert all(0 <= m["risk"] <= 1 for m in review.medications)
    if system == "single_tools":
        assert review.calls == 2 and review.lookups > len(case["medications"]) and review.detail["receipts"]
    else:
        assert (review.calls, review.lookups, review.detail["receipts"]) == (1, 0, [])


def test_unknown_system_is_refused(scripted):
    with pytest.raises(ValueError, match="unknown system"):
        make_reviewer("committee", scripted)
    assert SYSTEMS == ("single_no_tools", "single_tools", "team")


# --- the team's agents ---------------------------------------------------------------------------------------------------

def test_rule_reader_keeps_only_criteria_that_exist(scripted, dev_cases, inputs, rules):
    case = pick(dev_cases, "prohibited")
    header, criteria = inputs[case["nct_id"]]
    picked, run = read_rules(scripted, header, criteria)
    ids = [r["criterion"] for r in picked]
    assert set(r["criterion"] for r in rules[case["nct_id"]]["rules"]) <= set(ids) <= set(criteria.by_id())
    assert len(ids) == len(set(ids)) and all(r["checklist"] and r["restricts"] for r in picked) and isinstance(run, AgentRun)

    class Invents:
        def chat(self, messages, tools=None, tool_choice=None):
            from conmed.llm import LLMResponse, ToolCall
            return LLMResponse(None, [ToolCall("1", "submit_rules", {"rules": [
                {"criterion": "E999", "checklist": "not a criterion of this trial"}, {"criterion": ids[0].lower(), "checklist": "x"},
                {"criterion": ids[0], "checklist": "twice"}, "junk"]})], {})
    assert read_rules(Invents(), header, criteria)[0] == [{"criterion": ids[0], "restricts": "", "checklist": "x"}]


def test_medication_agent_identifies_every_line_with_the_lookup_tool(scripted, dev_cases):
    case = pick(dev_cases, "near_miss")
    meds, run, receipts = normalize(scripted, shown(case))
    assert [m["line"] for m in meds] == [m["line"] for m in case["medications"]]
    assert [m["ingredients"] for m in meds] == [m["ingredients"] for m in case["medications"]]
    assert {r["tool"] for r in receipts} == {"lookup_medication"} and run.lookups == len(receipts) == len(meds)
    assert all(r["agent"] == "medication agent" for r in receipts)
    assert all(set(m) >= {"systemic", "daily_dose_mg", "state", "last_dose_date", "not_recorded"} for m in meds)


def test_a_checker_sees_one_criterion_and_cannot_look_up_products(scripted, dev_cases, inputs):
    case = pick(dev_cases, "prohibited")
    header, criteria = inputs[case["nct_id"]]
    meds, _, _ = normalize(scripted, shown(case))
    rule = {"criterion": case["criterion"], "restricts": "what it restricts", "checklist": "what the rule reader wrote"}
    seen = {}

    class Spy:
        def chat(self, messages, tools=None, tool_choice=None):
            seen.setdefault("tools", [t["function"]["name"] for t in tools])
            seen.setdefault("user", messages[1]["content"])
            return scripted.chat(messages, tools, tool_choice)

    text = criteria.by_id()[case["criterion"]].text
    findings, run, receipts, trace = check_rule(Spy(), rule, text, meds, shown(case))
    assert seen["tools"] == ["drug_facts", "prednisone_equivalent", "days_before_reference", "submit_findings"]
    # the criterion stands apart from the rule reader's notes, which are marked as not to be quoted
    blocks = seen["user"].split("\n\n")
    assert blocks[0] == f"YOUR CRITERION (the only text you may quote)\n{case['criterion']}: {text}"
    assert blocks[1].startswith("A COLLEAGUE'S NOTES ON IT") and "never quote from these" in blocks[1]
    assert "Restricts: what it restricts" in blocks[1] and "Checklist: what the rule reader wrote" in blocks[1]
    assert blocks[2].startswith("THE MEDICATIONS AS IDENTIFIED") and blocks[3].startswith("THE LIST\nParticipant P-")
    other = [c.id for c in criteria.all if c.id != case["criterion"]]
    assert not any(f"\n{cid}: " in seen["user"] for cid in other)      # no other criterion is in its context
    assert all(f["criterion"] == case["criterion"] for f in findings) and all(r["agent"] == f"checker {case['criterion']}" for r in receipts)
    assert case["target_line"] in [f["line"] for f in findings]
    assert trace["criterion"] == case["criterion"] and trace["applies"] is True and trace["first_answer"] == findings


def test_the_team_keeps_a_full_trace(scripted, dev_cases, inputs):
    def quiet(review):   # no code check sent anything back
        return not any(c["returned"] for c in review.detail["checkers"]) and not review.detail["medication_agent"]["sent_back"]

    case = next(c for c in dev_cases if c["kind"] == "prohibited" and quiet(run_team_plain(scripted, *inputs[c["nct_id"]], shown(c))))
    header, criteria = inputs[case["nct_id"]]
    review = run_team_plain(scripted, header, criteria, shown(case))
    detail = review.detail
    assert set(detail) == {"rules", "medications", "findings", "unchecked", "first_pass", "verifier", "checkers", "medication_agent", "receipts"}
    assert detail["medication_agent"] == {"sent_back": 0, "lines_missing": []}
    assert [m["line"] for m in review.medications] == [m["line"] for m in detail["first_pass"]] == [m["line"] for m in case["medications"]]
    assert detail["unchecked"] == detail["first_pass"]            # no answer came back from the code check
    assert [c["criterion"] for c in detail["checkers"]] == [r["criterion"] for r in detail["rules"]]
    assert review.calls == 1 + 2 + 2 * len(detail["rules"])     # reader; medication agent and each checker: lookups, then answer
    assert review.lookups == len(detail["receipts"]) and {r["agent"] for r in detail["receipts"]} >= {"medication agent"}
    assert all(set(r) == {"agent", "tool", "args", "result"} for r in detail["receipts"])
    assert review.decision == decide([m["status"] for m in review.medications])
    json.dumps(review.detail)                                    # the trace must be storable as it is


# --- an answer that leaves lines out ----------------------------------------------------------------------------------------

def facts_for(lines):
    return [{"line": n, "written": "x", "ingredients": ["metformin"], "route": "oral", "systemic": True, "daily_dose_mg": 1000,
             "state": "ongoing"} for n in lines]


def test_the_medication_agent_must_account_for_every_line(dev_cases):
    """Round 2: one answer of the medication agent came back with no usable entry, and nothing noticed. The checkers
    read the list themselves, so the decision survived; an alert on such a list would have gone to a person."""
    case = pick(dev_cases, "prohibited")
    lines = [m["line"] for m in case["medications"]]
    llm = Checker([("submit_medications", {"medications": facts_for(lines[:-2])})], [("submit_medications", {"medications": facts_for(lines)})])
    meds, run, _ = normalize(llm, shown(case))
    assert [m["line"] for m in meds] == lines and run.calls == 2 and len(run.rejected) == 1
    back = llm.seen[1][-1]["content"]
    assert REJECTED in back and f"no entry for lines {lines[-2]}, {lines[-1]} of the medication list" in back and f"{len(lines)} in all" in back
    # nothing usable at all, twice: the second answer is taken as it is, and the trace says which lines have no facts
    empty = Checker([("submit_medications", {"medications": "the list could not be read"})], [("submit_medications", {"medications": []})])
    meds, run, _ = normalize(empty, shown(case))
    assert meds == [] and len(run.rejected) == 1 and "no entry for lines 1, 2" in empty.seen[1][-1]["content"]


def test_lines_without_facts_are_named_and_an_alert_on_one_goes_to_a_person(dev_cases, inputs):
    from conmed.fakes import ScriptedConmedLLM

    class Forgetful(ScriptedConmedLLM):
        """Never gives facts for the planted medication, whatever comes back."""
        def _medications(self, case, second=False):
            return {"medications": [m for m in super()._medications(case, True)["medications"] if m["line"] != case["target_line"]]}

    case = next(c for c in dev_cases if c["kind"] == "prohibited" and run_team_plain(ScriptedConmedLLM(dev_cases), *inputs[c["nct_id"]], shown(c)).decision == "violation")
    review = run_team_plain(Forgetful(dev_cases), *inputs[case["nct_id"]], shown(case))
    assert review.detail["medication_agent"] == {"sent_back": 1, "lines_missing": [case["target_line"]]}
    target = review.medications[case["target_line"] - 1]
    assert target["status"] == "needs_review" and "the medication agent did not identify this product" in target["reason"]
    assert review.decision == "needs_review"                      # never clear: the checker read the list itself


@pytest.mark.parametrize("system", ["single_no_tools", "single_tools"])
def test_a_single_agent_must_answer_every_line(system, dev_cases, inputs):
    case = pick(dev_cases, "prohibited")
    header, criteria = inputs[case["nct_id"]]
    lines = [m["line"] for m in case["medications"]]
    entry = lambda n: {"line": n, "ingredient": "x", "criterion": "", "evidence": "", "reason": "r", "status": "ok", "risk": 0.02}   # noqa: E731
    llm = Checker([("submit_review", {"medications": [entry(n) for n in lines[1:]]})], [("submit_review", {"medications": [entry(n) for n in lines]})])
    review = make_reviewer(system, llm)(header, criteria, shown(case))
    assert all(m["listed"] for m in review.medications) and review.detail["sent_back"] == 1 and review.calls == 2
    assert f"no entry for line {lines[0]} of the medication list" in llm.seen[1][-1]["content"]
    # left out twice: the line counts as ok, as the analysis plan says, and is marked as not answered
    llm = Checker(*[[("submit_review", {"medications": [entry(n) for n in lines[1:]]})]] * 2)
    review = make_reviewer(system, llm)(header, criteria, shown(case))
    assert [m["listed"] for m in review.medications] == [False] + [True] * (len(lines) - 1) and review.medications[0]["status"] == "ok"


# --- the guardrail inside a checker ---------------------------------------------------------------------------------------

TEXT = "Systemic corticosteroids above 10 mg of prednisone a day. Warfarin may be allowed after discussion with the Sponsor."
LIST = {"text": "Participant P-1, a 60-year-old man\nReference date: 2027-03-01.\nMedication list:\n"
                "1. Medrol 16 mg once daily; ongoing, started 2026-01-01\n2. apixaban 5 mg twice daily; ongoing since May 2025\n"
                "3. prednisolone (dose not recorded) once daily; ongoing since May 2025",
        "reference_date": "2027-03-01"}
MEDS = [{"line": 1, "written": "Medrol", "ingredients": ["methylprednisolone"], "route": "oral", "systemic": True, "daily_dose_mg": 16.0,
         "state": "ongoing", "last_dose_date": None, "start_date": "2026-01-01", "not_recorded": [], "note": ""},
        {"line": 2, "written": "apixaban", "ingredients": ["apixaban"], "route": "oral", "systemic": True, "daily_dose_mg": 10.0,
         "state": "ongoing", "last_dose_date": None, "start_date": None, "not_recorded": [], "note": ""},
        {"line": 3, "written": "prednisolone", "ingredients": ["prednisolone"], "route": "oral", "systemic": True, "daily_dose_mg": None,
         "state": "ongoing", "last_dose_date": None, "start_date": None, "not_recorded": ["dose"], "note": ""}]
RULE = {"criterion": "E1", "restricts": "systemic corticosteroids above 10 mg", "checklist": "Exclude patients on steroids above 10 mg"}
QUOTE = "Systemic corticosteroids above 10 mg of prednisone a day"


class Checker:
    """A checker that plays a script: each turn is a list of tool calls."""

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def chat(self, messages, tools=None, tool_choice=None):
        self.seen.append([dict(m) for m in messages])
        calls = self.turns.pop(0)
        return LLMResponse(None, [ToolCall(f"c{len(self.seen)}_{n}", name, args) for n, (name, args) in enumerate(calls)], {"total_tokens": 1})


def answer(*findings, applies=True):
    return [("submit_findings", {"applies": applies, "findings": list(findings)})]


def finding(line, status, evidence=QUOTE, **more):
    return {"line": line, "evidence": evidence, "reason": "r", "status": status, "risk": {"prohibited": 0.9}.get(status, 0.3), **more}


LOOKUP = [("drug_facts", {"ingredient": "methylprednisolone"})]   # the criterion does not name this drug


def run_checker(*turns):
    llm = Checker(*turns)
    findings, run, receipts, trace = check_rule(llm, RULE, TEXT, MEDS, LIST)
    sent_back = [m["content"] for m in llm.seen[-1] if m["role"] == "tool" and REJECTED in m["content"]]
    return findings, run, trace, sent_back


def test_an_alert_that_code_can_trace_is_taken_at_once():
    findings, run, trace, sent_back = run_checker(LOOKUP, answer(finding(1, "prohibited", prednisone_mg_per_day=20)))
    assert [f["status"] for f in findings] == ["prohibited"] and run.calls == 2 and not sent_back
    assert trace == {"criterion": "E1", "applies": True, "first_answer": findings, "returned": []}


def test_a_quote_from_the_notes_comes_back_once_and_is_corrected():
    """Round 1: checkers quoted the rule reader's checklist, and the verifier sent six right alerts to a person."""
    findings, run, trace, sent_back = run_checker(
        LOOKUP, answer(finding(1, "prohibited", evidence="Exclude patients on steroids above 10 mg")), answer(finding(1, "prohibited")))
    assert len(sent_back) == 1 and "Line 1, prohibited: the words it quotes are not in the criterion." in sent_back[0]
    assert "four or more consecutive words copied from the criterion's own text" in sent_back[0] and "call submit_findings again by itself" in sent_back[0]
    assert findings[0]["status"] == "prohibited" and findings[0]["evidence"] == QUOTE and run.calls == 3
    assert trace["returned"] == [{"criterion": "E1", "line": 1, "was": "prohibited", "failed": ["quote"], "now": "prohibited",
                                  "still_failing": False}]
    assert trace["first_answer"][0]["evidence"] == "Exclude patients on steroids above 10 mg"   # kept, for the comparison without checks


def test_an_alert_without_a_lookup_comes_back_and_the_checker_looks_the_drug_up():
    """Round 1: six right alerts rested on memory or on the dose converter alone."""
    findings, run, trace, sent_back = run_checker(answer(finding(1, "prohibited")), LOOKUP, answer(finding(1, "prohibited")))
    assert "the drug was not looked up in the reference" in sent_back[0] and "Look the drug up with drug_facts" in sent_back[0]
    assert findings[0]["status"] == "prohibited" and (run.calls, run.lookups) == (3, 1)
    assert trace["returned"][0]["failed"] == ["lookup"] and trace["returned"][0]["still_failing"] is False
    # the dose converter is a lookup of the drug too: it answers only for a steroid the reference has
    convert = [("prednisone_equivalent", {"ingredient": "methylprednisolone", "mg_per_day": 16})]
    findings, run, trace, sent_back = run_checker(convert, answer(finding(1, "prohibited", prednisone_mg_per_day=20)))
    assert findings[0]["status"] == "prohibited" and not sent_back


def test_an_alert_that_the_checker_takes_back_goes_to_a_person_and_is_never_cleared():
    wrong = finding(1, "prohibited", prednisone_mg_per_day=60)
    for second in (answer(finding(1, "ok")), answer(), answer(applies=False)):
        findings, run, trace, sent_back = run_checker(LOOKUP, answer(wrong), second)
        assert "it states 60 mg of prednisone a day; the dose on the list gives 20" in sent_back[0]
        assert [(f["line"], f["status"], f.get("withdrawn")) for f in findings] == [(1, "needs_review", True)]
        assert "Taken back by the checker after the code check" in findings[0]["reason"]
        assert trace["returned"] == [{"criterion": "E1", "line": 1, "was": "prohibited", "failed": ["numbers"], "now": "withdrawn",
                                      "still_failing": False}]


def test_the_second_answer_is_taken_as_it_is_and_the_gate_deals_with_the_rest():
    bad = finding(1, "prohibited", evidence="Exclude patients on steroids above 10 mg")
    findings, run, trace, sent_back = run_checker(LOOKUP, answer(bad), answer(bad))
    assert len(sent_back) == 1 and run.calls == 3 and findings[0]["status"] == "prohibited"
    assert trace["returned"][0] == {"criterion": "E1", "line": 1, "was": "prohibited", "failed": ["quote"], "now": "prohibited",
                                    "still_failing": True}


def test_needs_review_must_have_a_basis():
    hedge = finding(2, "needs_review", evidence="Systemic corticosteroids")            # no basis: a hedge
    findings, run, trace, sent_back = run_checker(LOOKUP, answer(hedge), answer(finding(2, "ok")))
    assert "Line 2, needs_review: it does not say why a person must decide." in sent_back[0]
    assert "put your doubt into the risk" in sent_back[0]
    assert findings[0]["status"] == "ok" and trace["returned"][0] == {
        "criterion": "E1", "line": 2, "was": "needs_review", "failed": ["basis"], "now": "ok", "still_failing": False}
    # a hedge that the checker keeps stays a question for a person: code does not clear it
    findings, _, trace, _ = run_checker(LOOKUP, answer(hedge), answer(hedge))
    assert findings[0]["status"] == "needs_review" and trace["returned"][0]["still_failing"] is True
    # the criterion's own discretion, quoted
    discretion = finding(2, "needs_review", evidence="may be allowed after discussion with the Sponsor", basis="discretion")
    findings, run, trace, sent_back = run_checker(LOOKUP, answer(discretion))
    assert findings[0]["status"] == "needs_review" and findings[0]["basis"] == "discretion" and not sent_back
    # a fact the list marks as not recorded: taken whatever basis is named, because code can see it on the line
    for basis in ("not_recorded", ""):
        findings, run, trace, sent_back = run_checker(LOOKUP, answer(finding(3, "needs_review", basis=basis)))
        assert findings[0]["status"] == "needs_review" and not sent_back
    # "not recorded" claimed for a line that records everything
    _, _, _, sent_back = run_checker(LOOKUP, answer(finding(1, "needs_review", basis="not_recorded")), answer(finding(1, "prohibited")))
    assert "the list does not mark a dose or a date on this line as not recorded" in sent_back[0]


def test_a_checker_can_say_its_criterion_is_not_a_medication_rule():
    lines = [1, 2, 3]
    args = {"applies": False, "findings": [finding(1, "prohibited"), finding(2, "needs_review"), finding(3, "ok")]}
    assert [(f["line"], f["status"]) for f in clean_findings(args, "E1", lines)] == [(1, "prohibited")]   # an alert is never dropped
    assert [f["line"] for f in clean_findings({**args, "applies": True}, "E1", lines)] == lines
    assert [f["line"] for f in clean_findings({"findings": args["findings"]}, "E1", lines)] == lines      # not said: it applies
    assert clean_findings({**args, "applies": "false"}, "E1", lines) == clean_findings(args, "E1", lines)
    findings, run, trace, sent_back = run_checker(answer(applies=False))
    assert findings == [] and trace["applies"] is False and run.calls == 1 and not sent_back


def test_the_dry_run_model_exercises_every_path_of_the_guardrail(scripted, dev_cases, inputs):
    seen = set()
    for case in dev_cases:
        review = run_team_plain(scripted, *inputs[case["nct_id"]], shown(case))
        handoff = review.detail["medication_agent"]
        seen.add(("medication agent", bool(handoff["sent_back"]), bool(handoff["lines_missing"])))
        if case["decoy_line"]:
            seen.add(("decoy", review.medications[case["decoy_line"] - 1]["status"]))
        for checker in review.detail["checkers"]:
            seen.add("not a medication rule" if not checker["applies"] else "applies")
            seen |= {(r["was"], r["now"], r["still_failing"]) for r in checker["returned"]}
        assert not any(m["status"] == "prohibited" and c["failed"] for m, c in
                       ((m, c) for c in review.detail["verifier"] for m in review.medications if m["line"] == c["line"]))
    assert seen >= {"applies", "not a medication rule", ("prohibited", "prohibited", False), ("prohibited", "prohibited", True),
                    ("prohibited", "withdrawn", False), ("needs_review", "ok", False), ("needs_review", "needs_review", True),
                    ("medication agent", False, False), ("medication agent", True, False), ("medication agent", True, True),
                    ("decoy", "ok"), ("decoy", "needs_review")}
    single = [make_reviewer(system, scripted)(*inputs[c["nct_id"]], shown(c)) for c in dev_cases for system in ("single_no_tools", "single_tools")]
    assert 0 < sum(r.detail["sent_back"] for r in single) < 40 and all(m["listed"] for r in single for m in r.medications)


def test_no_system_is_shown_the_answer_key(dev_cases, inputs):
    """Everything a model receives, for every system, must come from the trial and the list text."""
    case = pick(dev_cases, "near_miss")
    header, criteria = inputs[case["nct_id"]]
    from conmed.fakes import ScriptedConmedLLM
    inner, sent = ScriptedConmedLLM(dev_cases), []

    class Recorder:
        def chat(self, messages, tools=None, tool_choice=None):
            sent.append(json.dumps(messages) + json.dumps(tools))
            return inner.chat(messages, tools, tool_choice)

    for system in SYSTEMS:
        make_reviewer(system, Recorder())(header, criteria, shown(case))
    everything = "\n".join(sent)
    for secret in (case["case_id"], case["sub_kind"], '"target_line"', '"expected"', "near_miss", "curated"):
        assert secret not in everything, secret


# --- LangGraph -------------------------------------------------------------------------------------------------------

def comparable(review):
    return (review.decision, json.dumps(review.medications, sort_keys=True), review.calls, review.lookups, json.dumps(review.usage, sort_keys=True),
            *(json.dumps(review.detail[key], sort_keys=True) for key in ("unchecked", "first_pass", "verifier", "findings", "rules", "checkers",
                                                                         "medication_agent", "medications")))


def test_langgraph_team_matches_the_plain_team(scripted, dev_cases, inputs):
    pytest.importorskip("langgraph")
    from conmed.graph import run_team_graph

    cases = sample(dev_cases, per_kind=5)
    assert len(cases) >= 20
    came_back = 0
    for case in dev_cases:   # the sample, and every case in which the code check sent an answer back
        header, criteria = inputs[case["nct_id"]]
        plain = run_team_plain(scripted, header, criteria, shown(case))
        returned = any(c["returned"] for c in plain.detail["checkers"]) or bool(plain.detail["medication_agent"]["sent_back"])
        if case not in cases and not returned:
            continue
        came_back += returned
        graph = run_team_graph(scripted, header, criteria, shown(case))
        assert comparable(plain) == comparable(graph), case["case_id"]
        assert sorted(json.dumps(r, sort_keys=True) for r in plain.detail["receipts"]) == sorted(json.dumps(r, sort_keys=True) for r in graph.detail["receipts"])
    assert came_back >= 10


def test_graph_has_the_documented_shape(scripted):
    pytest.importorskip("langgraph")
    from conmed.graph import build_team_graph, memory_checkpointer

    nodes = set(build_team_graph(scripted).get_graph().nodes)
    assert {"read_rules", "normalize", "dispatch", "check", "finish"} <= nodes and "human_review" not in nodes
    assert "human_review" in set(build_team_graph(scripted, human_review=True, checkpointer=memory_checkpointer()).get_graph().nodes)


def test_a_trial_without_medication_rules_skips_the_checkers(dev_cases, inputs):
    pytest.importorskip("langgraph")
    from conmed.fakes import ScriptedConmedLLM
    from conmed.graph import run_team_graph

    class NoRules(ScriptedConmedLLM):
        def _rules(self, user):
            return {"rules": []}

    case = pick(dev_cases, "prohibited")
    header, criteria = inputs[case["nct_id"]]
    for run in (run_team_graph, run_team_plain):
        review = run(NoRules(dev_cases), header, criteria, shown(case))
        assert review.decision == "clear" and review.detail["findings"] == [] and review.calls == 3   # reader, and the medication agent's two


def test_human_review_pauses_on_an_alert_and_resumes_with_a_persons_decision(scripted, dev_cases, inputs):
    pytest.importorskip("langgraph")
    from conmed.graph import final_decision, memory_checkpointer, resume_with_decisions, start_with_human_review

    case = next(c for c in dev_cases if c["kind"] == "prohibited"
                and run_team_plain(scripted, *inputs[c["nct_id"]], shown(c)).decision == "violation")
    header, criteria = inputs[case["nct_id"]]
    calls_before = []
    original = scripted.chat
    scripted.chat = lambda *a, **k: (calls_before.append(1), original(*a, **k))[1]

    graph, config, state, question = start_with_human_review(scripted, header, criteria, shown(case), "thread-1", memory_checkpointer())
    assert question is not None and [a["line"] for a in question["alerts"]] == [case["target_line"]]
    assert question["alerts"][0]["status"] == "prohibited" and graph.get_state(config).next == ("human_review",)
    made = len(calls_before)

    state = resume_with_decisions(graph, config, {case["target_line"]: "ok"})
    assert len(calls_before) == made, "resuming must not call any agent again"
    target = state["medications"][case["target_line"] - 1]
    assert (target["status"], target["decided_by"]) == ("ok", "person") and final_decision(state) == "clear"
    assert state["human"] == {str(case["target_line"]): "ok"} and graph.get_state(config).next == ()


def test_human_review_is_skipped_when_nothing_is_flagged(scripted, dev_cases, inputs):
    pytest.importorskip("langgraph")
    from conmed.graph import final_decision, memory_checkpointer, start_with_human_review

    case = pick(dev_cases, "clean")
    header, criteria = inputs[case["nct_id"]]
    _, _, state, question = start_with_human_review(scripted, header, criteria, shown(case), "thread-2", memory_checkpointer())
    assert question is None and final_decision(state) == "clear"


def test_prompts_carry_their_version(monkeypatch):
    assert agents.PROMPT_VERSION and all(isinstance(p, str) and len(p) > 200 for p in (
        agents.SINGLE_NO_TOOLS_PROMPT, agents.SINGLE_TOOLS_PROMPT, agents.READER_PROMPT, agents.NORMALIZER_PROMPT, agents.CHECKER_PROMPT))
    assert "copied exactly" in agents.CHECKER_PROMPT and "copied exactly" in agents.ANSWER
    # one definition of a medication rule, shared by every role that needs it
    assert all(agents.SCOPE in p for p in (agents.SINGLE_NO_TOOLS_PROMPT, agents.SINGLE_TOOLS_PROMPT, agents.READER_PROMPT, agents.CHECKER_PROMPT))
    assert set(agents.ADVICE) == {"quote", "lookup", "table", "route", "numbers", "basis"}


@pytest.mark.parametrize("which", ["dev", "test"])
def test_a_model_that_makes_no_mistakes_gets_every_case_right_in_every_system(which, dev_cases, test_cases, inputs):
    """The pipeline must not bend a right answer: with a stand-in that answers by the key, every line of every list
    comes out as the key has it, in both sets. This covers the lists with a "not recorded" that does not matter, and
    it would catch a gate that stops a traceable alert or a merge that loses one."""
    from conmed.fakes import ScriptedConmedLLM

    cases = dev_cases if which == "dev" else test_cases
    flawless = ScriptedConmedLLM(cases, faults=False)
    for system in SYSTEMS:
        review_case = make_reviewer(system, flawless)
        for case in cases:
            review = review_case(*inputs[case["nct_id"]], shown(case))
            assert [m["status"] for m in review.medications] == [e["status"] for e in case["expected"]], (system, case["case_id"])
            assert review.decision == case["decision"]
            if system == "team":
                assert not any(c["returned"] for c in review.detail["checkers"]) and review.detail["unchecked"] == review.detail["first_pass"]
                assert review.detail["medication_agent"] == {"sent_back": 0, "lines_missing": []}
