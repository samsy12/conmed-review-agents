"""Scoring: counts that can be checked by hand, a report that says when a run is incomplete, and probabilities that
are scored against the answer key."""

import argparse
import json
import math

import pandas as pd
import pytest

from conmed import agents, evaluate, run
from conmed.cases import fingerprint
from conmed.rules import decide

MODEL = "model-under-test"


def write(tmp_path, cases, reviews, name="data"):
    folder = tmp_path / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cases))
    (folder / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in reviews))
    return folder


def review(case, system, statuses, model=MODEL, risks=None, detail=None, **extra):
    """A stored review row whose medications have the given statuses (a dict line -> status; other lines are ok)."""
    meds = [{"line": m["line"], "status": statuses.get(m["line"], "ok"), "criterion": case["criterion"] if statuses.get(m["line"], "ok") != "ok" else "",
             "reason": "", "evidence": "", "risk": (risks or {}).get(m["line"], {"ok": 0.05, "needs_review": 0.5, "prohibited": 0.9}[statuses.get(m["line"], "ok")]),
             "risk_given": True, "listed": True} for m in case["medications"]]
    row = {"case_id": case["case_id"], "case_hash": fingerprint(case), "prompt_version": agents.PROMPT_VERSION, "nct_id": case["nct_id"],
           "set": case["set"], "system": system, "model": model, "status": "ok",
           "decision": decide([m["status"] for m in meds]), "medications": meds, "calls": 1, "lookups": 0, "usage": {"total_tokens": 100},
           "seconds": 1.0, "detail": detail or {}}
    if system == "team" and detail is None:
        row["detail"] = {"rules": [{"criterion": case["criterion"], "checklist": ""}] if case["criterion"] else [], "medications": facts(case),
                         "first_pass": [dict(m) for m in meds], "verifier": [], "findings": [], "receipts": []}
    return {**row, **extra}


def facts(case):
    """What a faultless medication agent would have recorded."""
    return [{"line": m["line"], "ingredients": m["ingredients"], "systemic": m["route"] in ("oral", "intravenous", "subcutaneous", "intramuscular"),
             "daily_dose_mg": m["daily_dose"], "last_dose_date": m["last"]} for m in case["medications"]]


def key(case):
    return {e["line"]: e["status"] for e in case["expected"]}


@pytest.fixture(scope="module")
def some(dev_cases):
    """Forty dev cases with every kind in them."""
    chosen = []
    for kind in ("prohibited", "near_miss", "missing", "discretion", "clean"):
        chosen += [c for c in dev_cases if c["kind"] == kind][:12]
    return chosen


def test_counts_can_be_checked_by_hand(tmp_path, some):
    """single_no_tools answers with the key, single_tools calls everything ok, the team calls every planted medication prohibited."""
    reviews = []
    for case in some:
        reviews.append(review(case, "single_no_tools", key(case)))
        reviews.append(review(case, "single_tools", {}))
        reviews.append(review(case, "team", {case["target_line"]: "prohibited"} if case["target_line"] else {}))
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    table = result["table"]
    n = len(some)
    restricted = sum(c["decision"] != "clear" for c in some)
    violations = sum(c["decision"] == "violation" for c in some)
    planted = sum(bool(c["target_line"]) for c in some)

    def total(system, column):
        return int(table[table["system"] == system][column].sum())

    assert (total("single_no_tools", "right"), total("single_no_tools", "unsafe_clear"), total("single_no_tools", "wrong_exclusion")) == (n, 0, 0)
    assert (total("single_tools", "right"), total("single_tools", "unsafe_clear"), total("single_tools", "wrong_exclusion")) == (n - restricted, restricted, 0)
    assert (total("team", "right"), total("team", "unsafe_clear"), total("team", "wrong_exclusion")) == (violations + (n - planted), 0, planted - violations)
    summary = result["tables"]["summary"].set_index("System")
    assert summary.loc["One agent, no tools", "Right decision (95% CI)"].startswith("100%")
    assert summary.loc["One agent with tools", "Unsafe clears"] == f"{restricted} of {restricted}"
    assert summary.loc["Team", "Wrong exclusions"] == f"{planted - violations} of {n - violations}"
    decisions = result["tables"]["decisions"]
    assert decisions[["Called violation", "Called needs review", "Called clear"]].sum().sum() == 4 * n   # three systems and the first pass
    assert result["completeness"].endswith("Complete.") and result["counts"]["compared"] == n


def test_comparisons_are_the_two_fixed_in_advance(tmp_path, some):
    reviews = [review(c, s, key(c) if s != "single_no_tools" or n % 3 else {}) for n, c in enumerate(some) for s in ("single_no_tools", "single_tools", "team")]
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    comparisons = result["tables"]["comparisons"]
    assert list(comparisons["Comparison"]) == ["One agent with tools vs One agent, no tools", "Team vs One agent with tools"]
    first = comparisons.iloc[0]
    wrong = sum(1 for n, c in enumerate(some) if n % 3 == 0 and c["decision"] != "clear")
    assert (first["Only the first right"], first["Only the second right"]) == (wrong, 0)
    assert comparisons.iloc[1]["p"] == "1.000" and float(first["p, Holm-adjusted"].lstrip("<")) >= float(first["p"].lstrip("<"))
    assert [c[:2] for c in evaluate.COMPARISONS] == [("single_tools", "single_no_tools"), ("team", "single_tools")]


def test_an_incomplete_run_is_scored_on_shared_cases_and_says_so(tmp_path, some):
    reviews = [review(c, s, key(c)) for c in some for s in ("single_no_tools", "single_tools", "team")]
    reviews = [r for r in reviews if not (r["case_id"] == some[0]["case_id"] and r["system"] == "team")]
    reviews.append({"case_id": some[0]["case_id"], "system": "team", "model": MODEL, "status": "error", "error": "LLMError: 529"})
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    assert result["counts"] == {"cases": len(some), "compared": len(some) - 1, "trials": result["counts"]["trials"], "rules": result["counts"]["rules"]}
    assert "INCOMPLETE: 1 cases lack a review" in result["completeness"]
    assert some[0]["case_id"] not in set(result["table"]["case_id"])           # dropped for every system, not only the team
    report = result["report"].read_text()
    assert "**Incomplete run.**" in report and "1." in report


def test_a_later_review_replaces_an_earlier_one(tmp_path, some):
    reviews = [review(c, s, {}) for c in some for s in ("single_no_tools", "single_tools", "team")]
    reviews += [review(c, "single_tools", key(c)) for c in some]                # the redo, written later
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    table = result["table"]
    assert table[table["system"] == "single_tools"]["right"].all() and not table[table["system"] == "single_no_tools"]["right"].all()


def test_two_models_need_a_choice(tmp_path, some):
    reviews = [review(c, s, key(c), model=m) for c in some[:5] for s in ("single_no_tools", "single_tools", "team") for m in ("a", "b")]
    folder = write(tmp_path, some[:5], reviews)
    with pytest.raises(SystemExit, match="more than one model"):
        evaluate.analyze(folder, tmp_path / "out")
    assert evaluate.analyze(folder, tmp_path / "out", model="b")["model"] == "b"
    with pytest.raises(SystemExit, match="No reviews"):
        evaluate.analyze(write(tmp_path, some[:5], [], name="empty"), tmp_path / "out2")


def test_reviews_of_other_prompts_or_of_changed_lists_do_not_count(tmp_path, some):
    cases = some[:6]
    good = [review(c, s, key(c)) for c in cases for s in ("single_no_tools", "single_tools", "team")]
    old_prompts = [review(c, s, {}, prompt_version="2020-01-01") for c in cases for s in ("single_no_tools", "single_tools", "team")]
    stale = [review(c, s, {}, case_hash="0" * 12) for c in cases for s in ("single_no_tools", "single_tools", "team")]
    result = evaluate.analyze(write(tmp_path, cases, good + old_prompts + stale), tmp_path / "out")     # the others were written later
    assert result["table"]["right"].all() and result["counts"]["compared"] == 6
    assert f"prompt version {agents.PROMPT_VERSION}" in result["report"].read_text()
    older = evaluate.analyze(write(tmp_path, cases, good + old_prompts, name="d2"), tmp_path / "out2", prompt_version="2020-01-01")
    assert not older["table"]["right"].all()
    with pytest.raises(SystemExit, match="Prompt versions in the file: 2020-01-01"):
        evaluate.analyze(write(tmp_path, cases, old_prompts, name="d3"), tmp_path / "out3")


def test_every_line_right_is_stricter_than_a_right_decision(tmp_path, some):
    """A violation called on the wrong medication is a right decision for the wrong reason."""
    reviews, lucky = [], 0
    for case in some:
        reviews += [review(case, "single_no_tools", key(case)), review(case, "team", key(case))]
        other = next(m["line"] for m in case["medications"] if m["line"] != case["target_line"])
        if case["decision"] == "violation":
            reviews.append(review(case, "single_tools", {other: "prohibited"}))       # the planted line is missed, another is blamed
            lucky += 1
        else:
            reviews.append(review(case, "single_tools", key(case)))
    summary = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")["tables"]["summary"].set_index("System")
    assert summary.loc["One agent with tools", "Right decision (95% CI)"].startswith("100%")
    assert summary.loc["One agent with tools", "Every line right"] == f"{len(some) - lucky} of {len(some)}" and lucky > 0
    assert summary.loc["One agent, no tools", "Every line right"] == f"{len(some)} of {len(some)}"


def test_lists_that_every_system_decides_the_same_way_against_the_key_are_named(tmp_path, some, monkeypatch):
    """Three lists get the same wrong answer from every system; a fourth is missed by two systems of three."""
    from conmed import audit

    monkeypatch.setattr(audit, "RESULT", tmp_path / "rule_audit.json")                    # no check of the answer key is recorded
    violations = [c for c in some if c["decision"] == "violation"]
    clean = next(c for c in some if c["kind"] == "clean")
    shared = {violations[0]["case_id"]: {violations[0]["target_line"]: "needs_review"},    # the planted medication goes to a person
              violations[1]["case_id"]: {},                                                # the list is cleared
              clean["case_id"]: {2: "prohibited"}}                                         # an everyday medication gets an alert
    split = violations[2]["case_id"]
    reviews = []
    for case in some:
        for system in ("single_no_tools", "single_tools", "team"):
            statuses = shared.get(case["case_id"], key(case))
            reviews.append(review(case, system, {} if case["case_id"] == split and system != "team" else statuses))
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    lists = result["tables"]["disputed_lists"].set_index("Case")
    assert set(lists.index) == set(shared)                                                 # the list two systems missed is not one of them
    assert tuple(lists.loc[violations[0]["case_id"], ["Kind of case", "Answer key", "Every system"]]) == ("Prohibited medication", "violation", "needs review")
    assert tuple(lists.loc[violations[1]["case_id"], ["Answer key", "Every system"]]) == ("violation", "clear")
    assert tuple(lists.loc[clean["case_id"], ["Rule under test", "Answer key", "Every system"]]) == ("none", "clear", "violation")
    assert lists.loc[violations[0]["case_id"], "Rule under test"].startswith(violations[0]["rule_id"] + ": ")
    meds = result["tables"]["disputed_lines"].set_index(["Case", "Line"])
    assert len(meds) == 3
    assert tuple(meds.loc[(violations[0]["case_id"], violations[0]["target_line"]), ["Planted", "Answer key", "Every system"]]) == ("yes", "prohibited", "needs review")
    assert tuple(meds.loc[(violations[1]["case_id"], violations[1]["target_line"]), ["Planted", "Answer key", "Every system"]]) == ("yes", "prohibited", "ok")
    everyday = meds.loc[(clean["case_id"], 2)]
    assert (everyday["Planted"], everyday["Answer key"], everyday["Every system"]) == ("no", "ok", "prohibited")
    assert everyday["Medication"] == clean["medications"][1]["text"]
    n = len(some)
    without = result["tables"]["without_disputed"].set_index("System")
    assert without.loc["One agent, no tools", "Right decisions, every list"].startswith(f"{n - 4} of {n} ")
    assert without.loc["One agent, no tools", "With those lists left out"].startswith(f"{n - 4} of {n - 3} ")
    assert without.loc["Team", "With those lists left out"] == f"{n - 3} of {n - 3} (100%)"
    report = result["report"].read_text()
    assert "**No person has checked the answer key.**" in report and "nothing is rescored: every list counts as the answer key has it." in report
    assert "Table 13. Lists that every system decides the same way, against the answer key." in report
    assert "the right decisions with those 3 lists left out" in report
    assert "against the key: 3 (`disputed_lines.csv`). The planted medication: 2. Another medication on the list: 1." in report
    for name in ("disputed_lists", "disputed_lines", "without_disputed"):
        assert (tmp_path / "out" / f"{name}.csv").stat().st_size > 0, name

    # the comparisons do not depend on those lists: scored without them, both tests come out the same
    kept = [c for c in some if c["case_id"] not in shared]
    again = evaluate.analyze(write(tmp_path, kept, [r for r in reviews if r["case_id"] not in shared], "kept"), tmp_path / "out2")
    columns = ["Only the first right", "Only the second right", "p", "p, Holm-adjusted"]
    assert result["tables"]["comparisons"][columns].equals(again["tables"]["comparisons"][columns])
    assert len(again["tables"]["disputed_lists"]) == 0 and "There is no such list." in again["report"].read_text()
    assert not (tmp_path / "out2" / "disputed_lists.csv").exists()


def test_a_report_says_whether_a_person_checked_the_answer_key(tmp_path, some, monkeypatch):
    from conmed import audit

    monkeypatch.setattr(audit, "RESULT", tmp_path / "rule_audit.json")
    reviews = [review(case, system, key(case)) for case in some for system in ("single_no_tools", "single_tools", "team")]
    folder = write(tmp_path, some, reviews)
    report = evaluate.analyze(folder, tmp_path / "out")["report"].read_text()
    assert "**No person has checked the answer key.**" in report and "No person has checked the rule specs against their criteria" in report
    assert "There is no such list. No medication line is graded the same way by every system against the key." in report
    audit.RESULT.write_text(json.dumps({"reviewer": "A. B.", "date": "2026-12-11", "specs_hash": audit.specs_hash(), "rules": 44, "confirmed": 44,
                                        "not_confirmed": [], "not_answered": []}))
    report = evaluate.analyze(folder, tmp_path / "out")["report"].read_text()
    assert "No person has" not in report and "44 of 44 rule specs were confirmed against their criteria by A. B." in report
    assert "is not complete" not in report and audit.state() == "complete"
    audit.RESULT.write_text(json.dumps({"reviewer": "A. B.", "date": "2026-12-11", "specs_hash": audit.specs_hash(), "rules": 44, "confirmed": 43,
                                        "not_confirmed": [{"rule_id": "NCT04606446-E6", "notes": "too strict"}], "not_answered": []}))
    report = evaluate.analyze(folder, tmp_path / "out")["report"].read_text()
    assert audit.state() == "open" and "**A person's check of the answer key is not complete.** 43 of 44 rule specs were confirmed" in report
    assert "not confirmed: NCT04606446-E6." in report and "**No person has checked the answer key.**" not in report
    one = evaluate.analyze(write(tmp_path, some, [r for r in reviews if r["system"] == "team"], "one"), tmp_path / "out3")
    assert len(one["tables"]["disputed_lists"]) == 0 and "Not shown: it needs more than one system." in one["report"].read_text()


def test_a_fact_that_is_not_recorded_and_does_not_matter_is_scored(tmp_path, some):
    """single_no_tools answers with the key. single_tools also sends every such line to a person."""
    with_decoy = [c for c in some if c["decoy_line"]]
    clear = sum(c["decision"] == "clear" for c in with_decoy)
    assert with_decoy and clear and len(with_decoy) < len(some)
    reviews = []
    for case in some:
        hedged = {**key(case), **({case["decoy_line"]: "needs_review"} if case["decoy_line"] else {})}
        reviews += [review(case, "single_no_tools", key(case)), review(case, "single_tools", hedged), review(case, "team", key(case))]
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    decoys = result["tables"]["decoys"].set_index("System")
    n = len(with_decoy)
    assert list(decoys.loc["One agent, no tools"]) == [n, f"{n} of {n}", f"{n} of {n}"]
    assert list(decoys.loc["One agent with tools"]) == [n, f"{n - clear} of {n}", f"0 of {n}"]      # a clear list becomes a question
    summary = result["tables"]["summary"].set_index("System")
    assert summary.loc["One agent with tools", "Every line right"] == f"{len(some) - n} of {len(some)}"
    assert "a fact marked \"not recorded\" that no rule needs" in result["report"].read_text()
    # cases made before the decoys (no such field) have no such table
    old = [{k: v for k, v in c.items() if k != "decoy_line"} for c in some]
    assert len(evaluate.analyze(write(tmp_path, old, reviews, name="old"), tmp_path / "out2")["tables"]["decoys"]) == 0


def test_answers_that_left_lines_out_are_counted(tmp_path, some):
    cases = some[:6]
    reviews = []
    for n, case in enumerate(cases):
        first = review(case, "single_no_tools", key(case), detail={"sent_back": 1 if n < 2 else 0, "receipts": []})
        second = review(case, "single_tools", key(case), detail={"sent_back": 0, "receipts": []})
        if n == 0:
            second["medications"][-1]["listed"] = False                     # left out twice: counted ok, and marked
        team = review(case, "team", key(case))
        team["detail"]["medication_agent"] = {"sent_back": 1 if n < 3 else 0, "lines_missing": [1] if n == 0 else []}
        if n == 0:
            team["detail"]["medications"] = team["detail"]["medications"][1:]
        reviews += [first, second, team]
    table = evaluate.analyze(write(tmp_path, cases, reviews), tmp_path / "out")["tables"]["handoffs"].set_index("Answer")
    assert list(table.loc["One agent, no tools: its review"]) == [6, 2, 0]
    assert list(table.loc["One agent with tools: its review"]) == [6, 0, 1]
    assert list(table.loc["Team: the medication agent's facts"]) == [6, 3, 1]


# --- the team's diagnostics ---------------------------------------------------------------------------------------------

def blame(**changes):
    base = {"rule_id": "NCT1-E2", "expected": "violation", "expected_target": "prohibited", "first_pass_target": "prohibited",
            "final_target": "prohibited", "rule_found": True, "target_facts_right": True}
    return evaluate._blame({**base, **changes})


def test_blame_names_the_first_step_that_went_wrong():
    assert blame(rule_found=False, first_pass_target="ok", final_target="ok").startswith("Rule reader")
    assert blame(target_facts_right=False, first_pass_target="ok", final_target="ok").startswith("Medication agent")
    assert blame(first_pass_target="ok", final_target="ok") == "Checkers: missed or mis-graded the planted medication"
    assert blame(final_target="needs_review") == "Code checks: sent a right alert to a person"
    near_miss = dict(expected="clear", expected_target="ok")
    assert blame(**near_miss, first_pass_target="prohibited", final_target="prohibited") == "Checkers: flagged the near miss"
    assert blame(**near_miss, first_pass_target="prohibited", final_target="needs_review", target_facts_right=False).startswith("Medication agent")
    assert blame(**near_miss, first_pass_target="ok", final_target="ok") == "Checkers: flagged another medication on the list"
    assert blame(expected="needs_review", expected_target="needs_review", first_pass_target="needs_review",
                 final_target="needs_review") == "Checkers: flagged another medication on the list"
    assert blame(rule_id="").startswith("Checkers: flagged a medication on a list with nothing planted")


def test_verifier_table_counts_what_was_stopped_against_the_answer_key(tmp_path, some):
    reviews = []
    stopped_right = stopped_wrong = passed = 0
    for n, case in enumerate(some):
        reviews += [review(case, "single_no_tools", key(case)), review(case, "single_tools", key(case))]
        target, truth = case["target_line"], key(case).get(case["target_line"])
        if not target or truth == "needs_review":
            reviews.append(review(case, "team", key(case)))
            continue
        fails = n % 2 == 0                                   # the verifier stops every second alert
        first = review(case, "team", {target: "prohibited"})["medications"]
        final = {target: "needs_review" if fails else "prohibited"}
        detail = {"rules": [{"criterion": case["criterion"], "checklist": ""}], "medications": facts(case), "findings": [], "receipts": [],
                  "first_pass": first, "verifier": [{"line": target, "criterion": case["criterion"], "problems": ["x"] if fails else [],
                                                     "failed": ["quote"] if fails else []}]}
        reviews.append(review(case, "team", final, detail=detail))
        stopped_right += fails and truth == "prohibited"
        stopped_wrong += fails and truth == "ok"
        passed += not fails
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    table = result["tables"]["verifier"].set_index("")
    wrong_column = "Wrong alerts (the medication is not prohibited)"
    assert table.loc["- sent to a person", "Alerts"] == stopped_right + stopped_wrong
    assert (table.loc["- sent to a person", wrong_column], table.loc["- sent to a person", "Right alerts"]) == (stopped_wrong, stopped_right)
    assert table.loc["- passed every check", "Alerts"] == passed
    assert table.loc["Checked by the gate on the merged answer", "Alerts"] == passed + stopped_right + stopped_wrong
    assert table.loc["  - Quote is not the criterion's words", "Alerts"] == stopped_right + stopped_wrong
    assert table.loc["  - Stated number differs from the computed one", "Alerts"] == 0
    assert not any("guardrail" in name for name in table.index)            # these reviews were made without one
    wrong = result["tables"]["team_wrong"].set_index("Where the wrong decision came from")["Cases"]
    assert wrong["Code checks: sent a right alert to a person"] == stopped_right
    assert "a verifier (code) sends to a person" in result["report"].read_text()   # the team is described as it was run


def guarded(case, final, unchecked, returned):
    """A team review made with the guardrail: its first answers, its final answer and what was sent back. The rule
    reader picked the criterion under test, if there is one, and one criterion (E99) that its checker dismissed."""
    first = review(case, "team", unchecked)["medications"]
    after = review(case, "team", final)["medications"]
    own = [case["criterion"]] if case["criterion"] else []
    detail = {"rules": [{"criterion": c, "restricts": "", "checklist": ""} for c in own + ["E99"]], "medications": facts(case), "findings": [],
              "receipts": [], "unchecked": first, "first_pass": after, "verifier": [],
              "checkers": [{"criterion": c, "applies": True, "returned": returned} for c in own] + [{"criterion": "E99", "applies": False, "returned": []}]}
    return review(case, "team", final, detail=detail)


def test_the_guardrail_is_followed_from_the_first_answer_to_the_last(tmp_path, some):
    """Every planted medication is called prohibited at first and sent back. Right alerts are then corrected; wrong
    ones are taken back, which sends them to a person; a needs_review without a basis is decided."""
    reviews, right, wrong, hedges = [], 0, 0, 0
    for case in some:
        reviews += [review(case, "single_no_tools", key(case)), review(case, "single_tools", key(case))]
        target, truth = case["target_line"], key(case).get(case["target_line"])
        back = {"criterion": case["criterion"], "line": target, "failed": ["quote"], "still_failing": False}
        if truth == "prohibited":
            reviews.append(guarded(case, {target: "prohibited"}, {target: "prohibited"}, [{**back, "was": "prohibited", "now": "prohibited"}]))
            right += 1
        elif truth == "ok" and target:
            reviews.append(guarded(case, {target: "needs_review"}, {target: "prohibited"}, [{**back, "was": "prohibited", "now": "withdrawn"}]))
            wrong += 1
        elif truth == "needs_review":
            reviews.append(guarded(case, {}, {target: "needs_review"}, [{**back, "failed": ["basis"], "was": "needs_review", "now": "ok"}]))
            hedges += 1
        else:
            reviews.append(guarded(case, {}, {}, []))
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    table = result["tables"]["verifier"].set_index("")
    wrong_column = "Wrong alerts (the medication is not prohibited)"
    assert (table.loc["Sent back to its checker by the guardrail", "Alerts"], table.loc["Sent back to its checker by the guardrail", wrong_column]) == (right + wrong, wrong)
    assert (table.loc["- corrected by the checker: the alert stands", "Alerts"], table.loc["- corrected by the checker: the alert stands", "Right alerts"]) == (right, right)
    assert (table.loc["- taken back by the checker: sent to a person", "Alerts"], table.loc["- taken back by the checker: sent to a person", wrong_column]) == (wrong, wrong)
    assert table.loc["- not corrected: left to the gate", "Alerts"] == 0
    escalations = result["tables"]["escalations"].set_index("")
    assert escalations.loc["Sent back to its checker: needs review with no basis", "Findings"] == hedges
    assert (escalations.loc["- then decided ok", "Findings"], escalations.loc["- then decided ok", "Answer key: needs a person"]) == (hedges, hedges)
    summary = result["tables"]["summary"].set_index("System")
    assert list(summary.index) == ["One agent, no tools", "One agent with tools", "Team", "Team without the code checks"]
    agents_table = result["tables"]["team_agents"].set_index("Measure")["Result"]
    planted = sum(bool(c["target_line"]) for c in some)
    assert agents_table["Picked criteria that their checker called not a medication rule"] == f"{len(some)} of {planted + len(some)}"
    assert agents_table["Picked criteria that are rules of the answer key"] == f"{planted} of {planted + len(some)}"
    report = result["report"].read_text()
    assert "A referral to a person must name its basis" in report and "inside the checker and again on the merged answer" in report


def test_ingredients_are_compared_as_the_reference_writes_them(tmp_path, dev_cases):
    """Round 1 counted "metoprolol succinate" as a wrong ingredient and blamed the medication agent for two decisions."""
    cases = [c for c in dev_cases if c["kind"] == "prohibited"][:6]
    salts = {"metoprolol": "metoprolol succinate", "cholecalciferol": "Cholecalciferol (Vitamin D3)", "warfarin": "warfarin sodium"}
    reviews = []
    for case in cases:
        reviews += [review(case, "single_no_tools", key(case)), review(case, "single_tools", key(case))]
        row = review(case, "team", {})
        for fact in row["detail"]["medications"]:
            fact["ingredients"] = [salts.get(name, name) for name in fact["ingredients"]]
        reviews.append(row)
    assert any(name in salts for c in cases for m in c["medications"] for name in m["ingredients"])
    result = evaluate.analyze(write(tmp_path, cases, reviews), tmp_path / "out")
    agents_table = result["tables"]["team_agents"].set_index("Measure")["Result"]
    lines = sum(len(c["medications"]) for c in cases)
    assert agents_table["Lines with the right ingredients"] == f"{lines} of {lines}"
    assert not any("Medication agent" in source for source in result["tables"]["team_wrong"]["Where the wrong decision came from"])


def test_an_alert_is_traced_the_same_way_for_every_system(tmp_path, dev_cases, inputs):
    """One case: a planted drug that its criterion does not name. With a quote from the criterion, the alert is traced
    only if the drug was looked up; without a real quote it is not traced at all."""
    def unnamed(case):
        text = inputs[case["nct_id"]][1].by_id()[case["criterion"]].text.lower()
        return not any(name in text for name in case["medications"][case["target_line"] - 1]["ingredients"])

    case = next(c for c in dev_cases if c["kind"] == "prohibited" and unnamed(c))
    text = inputs[case["nct_id"]][1].by_id()[case["criterion"]].text
    ingredient = case["medications"][case["target_line"] - 1]["ingredients"][0]
    lookup = {"agent": "single", "tool": "drug_facts", "args": {"ingredient": ingredient}}       # stored as round 1 stored it: no result

    def alerting(system, evidence, receipts):
        row = review(case, system, {case["target_line"]: "prohibited"}, detail={"receipts": receipts} if system != "team" else None)
        row["medications"][case["target_line"] - 1]["evidence"] = evidence
        if system == "team":
            row["detail"]["receipts"] = receipts
        return row

    reviews = [alerting("single_no_tools", text[:60], []), alerting("single_tools", "words that are not in the criterion", [lookup]),
               alerting("team", text[:60], [{**lookup, "agent": f"checker {case['criterion']}"}])]
    traced = evaluate.analyze(write(tmp_path, [case], reviews), tmp_path / "out")["tables"]["traced"].set_index("System")
    columns = ["Alerts in the final answer", "Right alerts", "Quote is the criterion's words", "Drug looked up, or named by the criterion", "Traced in full"]
    assert list(traced.loc["One agent, no tools", columns]) == [1, "1 of 1", "1 of 1", "0 of 1", "0 of 1"]
    assert list(traced.loc["One agent with tools", columns]) == [1, "1 of 1", "0 of 1", "1 of 1", "0 of 1"]
    assert list(traced.loc["Team", columns]) == [1, "1 of 1", "1 of 1", "1 of 1", "1 of 1"]


def test_escalation_policies_are_applied_to_status_and_risk():
    assert [evaluate.apply_policy("ok", r, None) for r in (0.0, 0.99)] == ["ok", "ok"]
    doubt = ("doubt", 0.2, 0.8)
    assert [evaluate.apply_policy("ok", r, doubt) for r in (0.19, 0.2)] == ["ok", "needs_review"]
    assert [evaluate.apply_policy("prohibited", r, doubt) for r in (0.79, 0.8)] == ["needs_review", "prohibited"]
    assert evaluate.apply_policy("needs_review", 0.0, doubt) == "needs_review"
    bands = ("bands", 0.2, 0.8)
    assert [evaluate.apply_policy("needs_review", r, bands) for r in (0.1, 0.5, 0.9)] == ["ok", "needs_review", "prohibited"]
    assert [name for name, _ in evaluate.POLICIES][0] == "As answered" and len(evaluate.POLICIES) == 4


def test_the_policy_table_can_be_checked_by_hand(tmp_path, some):
    """Every system answers with the key, but gives a planted near miss a risk of 0.3 and every alert a risk of 0.7."""
    def risks(case):
        status = key(case).get(case["target_line"])
        return {case["target_line"]: {"ok": 0.3, "prohibited": 0.7}.get(status, 0.5)} if case["target_line"] else {}

    reviews = [review(c, s, key(c), risks=risks(c)) for c in some for s in ("single_no_tools", "single_tools", "team")]
    result = evaluate.analyze(write(tmp_path, some, reviews), tmp_path / "out")
    policies = result["tables"]["policies"]
    team = policies[policies["System"] == "Team"].set_index("What goes to a person")
    n = len(some)
    near, alerts = sum(c["kind"] == "near_miss" for c in some), sum(c["decision"] == "violation" for c in some)
    review_cases = sum(c["decision"] == "needs_review" for c in some)
    assert team.loc["As answered", "Right decisions"] == f"{n} of {n} (100%)" and team.loc["As answered", "Lists sent to a person"] == f"{review_cases} of {n}"
    doubt = team.loc["Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8"]
    assert doubt["Right decisions"].startswith(f"{n - near - alerts} of {n}") and doubt["Lists sent to a person"] == f"{review_cases + near + alerts} of {n}"
    assert doubt["Unsafe clears"].startswith("0 of") and doubt["Wrong exclusions"].startswith("0 of")
    by_risk = team.loc["By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person"]
    assert by_risk["Right decisions"].startswith(f"{n - near - alerts} of {n}")
    assert len(policies) == 3 * len(evaluate.POLICIES)


# --- probabilities -----------------------------------------------------------------------------------------------------

def test_calibration_measures():
    assert evaluate._ece([0.0, 0.0, 1.0, 1.0], [0, 0, 1, 1]) == 0
    assert evaluate._ece([0.9] * 10, [1] * 5 + [0] * 5) == pytest.approx(0.4)
    assert evaluate._auc([0.1, 0.2, 0.8, 0.9], [0, 0, 1, 1]) == 1.0
    assert evaluate._auc([0.9, 0.8, 0.2, 0.1], [0, 0, 1, 1]) == 0.0
    assert evaluate._auc([0.5, 0.5], [0, 1]) == 0.5
    assert math.isnan(evaluate._auc([0.5, 0.6], [1, 1]))          # no allowed medication to compare with


def test_risks_are_scored_against_the_key_and_recalibrated_from_another_set(tmp_path, some, dev_cases):
    """An overconfident system: every planted medication gets 0.9, but only the truly prohibited ones are prohibited."""
    def overconfident(case):
        return {m["line"]: 0.9 if m["line"] == case["target_line"] else 0.05 for m in case["medications"]}

    def rows(cases):
        return [review(c, s, key(c), risks=overconfident(c)) for c in cases for s in ("single_no_tools", "single_tools", "team")]

    other = [c for c in dev_cases if c not in some][:60]
    fit_on = write(tmp_path, other, rows(other), name="fit")
    plain = evaluate.analyze(write(tmp_path, some, rows(some)), tmp_path / "out")
    quality = plain["tables"]["risk_quality"]
    assert set(quality["Risk"]) == {"as stated"} and len(quality) == 3
    lines = plain["lines"]
    scored = lines[(lines["system"] == "team") & lines["truth"].isin(["ok", "prohibited"])]
    assert int(quality.iloc[0]["Medications"]) == len(scored) and int(quality.iloc[0]["Prohibited"]) == int((scored["truth"] == "prohibited").sum())
    assert "needs_review" in set(lines["truth"]) and "No recalibration is shown" in plain["report"].read_text()

    recalibrated = evaluate.analyze(write(tmp_path, some, rows(some), name="data2"), tmp_path / "out2", calibrate_from=fit_on)
    quality = recalibrated["tables"]["risk_quality"]
    assert list(quality["Risk"][:2]) == ["as stated", "recalibrated on the development set"]
    stated, fitted = quality.iloc[0], quality.iloc[1]
    assert float(fitted["Calibration error (ECE)"]) < float(stated["Calibration error (ECE)"])    # 0.9 was too sure; the fit knows
    assert float(fitted["Brier score"]) <= float(stated["Brier score"])
    workload = recalibrated["tables"]["risk_workload"]
    assert set(workload["Risk used"]) == {"recalibrated on the development set"} and len(workload) == 9
    assert "fitted on the development set only" in recalibrated["report"].read_text()


def test_committed_results_can_be_rescored_from_the_stored_reviews(tmp_path, some):
    data = tmp_path / "data"
    reviews = [review(c, s, key(c) if n % 2 else {}) for n, c in enumerate(some) for s in ("single_no_tools", "single_tools", "team")]
    write(data, some, reviews, name="dev")
    folder = tmp_path / "results" / "dev" / MODEL / f"prompts-{agents.PROMPT_VERSION}"
    evaluate.analyze(data / "dev", folder, set_name="dev")
    assert json.loads((folder / "run.json").read_text()) == {"set": "dev", "model": MODEL, "prompt_version": agents.PROMPT_VERSION}
    before = {path.name: path.read_text() for path in folder.glob("*.csv")}
    for path in folder.glob("*.csv"):
        path.unlink()
    assert evaluate.rescore(tmp_path / "results", data) == [folder]
    assert {path.name: path.read_text() for path in folder.glob("*.csv")} == before and len(before) >= 12
    assert evaluate.rescore(tmp_path / "nothing-here", data) == []


def test_a_folder_whose_reviews_are_gone_is_named_and_left_alone(tmp_path, some, capsys):
    """Results of earlier lists whose reviews were not kept aside: nothing to rebuild them from."""
    data = tmp_path / "data"
    write(data, some, [review(c, s, key(c)) for c in some for s in ("single_no_tools", "single_tools", "team")], name="dev")
    stale = tmp_path / "results" / "dev" / MODEL / "prompts-2020-01-01"
    stale.mkdir(parents=True)
    (stale / "run.json").write_text(json.dumps({"set": "dev", "model": MODEL, "prompt_version": "2020-01-01"}))
    (stale / "summary.csv").write_text("as it was\n")
    assert evaluate.rescore(tmp_path / "results", data) == []
    assert "Not rescored" in capsys.readouterr().out and (stale / "summary.csv").read_text() == "as it was\n"


def test_an_earlier_round_is_rescored_from_where_its_reviews_are_kept(tmp_path, some, monkeypatch):
    """Round 1 was run on cases with another header and with other prompts. Its cases and reviews are kept aside, its
    results say where, and its report keeps the prompts it was run with."""
    monkeypatch.setattr(evaluate, "ROOT", tmp_path)
    kept = tmp_path / "data" / "history" / "round1"
    reviews = [review(c, s, key(c), prompt_version="2020-01-01") for c in some for s in ("single_no_tools", "single_tools", "team")]
    write(kept.parent, some, reviews, name="round1")
    folder = tmp_path / "results" / "history" / "round1"
    folder.mkdir(parents=True)
    (folder / "prompts.md").write_text("The prompts of that round.\n")
    evaluate.analyze(kept, folder, set_name="dev", prompt_version="2020-01-01")
    assert json.loads((folder / "run.json").read_text()) == {"set": "dev", "model": MODEL, "prompt_version": "2020-01-01",
                                                               "data": "data/history/round1"}
    report = (folder / "report.md").read_text()
    assert report.rstrip().endswith("The prompts of that round.") and agents.CHECKER_PROMPT[:80] not in report
    before = (folder / "summary.csv").read_text()
    (folder / "summary.csv").unlink()
    assert evaluate.rescore(tmp_path / "results") == [folder] and (folder / "summary.csv").read_text() == before
    # results scored with the current prompts store them, and say nothing about where the data is when it is in its usual place
    usual = tmp_path / "data" / "dev"
    write(usual.parent, some, [review(c, s, key(c)) for c in some for s in ("single_no_tools", "single_tools", "team")], name="dev")
    current = tmp_path / "results" / "dev" / MODEL / f"prompts-{agents.PROMPT_VERSION}"
    evaluate.analyze(usual, current, set_name="dev")
    assert "data" not in json.loads((current / "run.json").read_text())
    assert (current / "prompts.md").read_text() == evaluate.prompts_text() and agents.CHECKER_PROMPT in (current / "report.md").read_text()


# --- the whole pipeline -------------------------------------------------------------------------------------------------

def test_dry_run_end_to_end(tmp_path):
    args = argparse.Namespace(data_dir=tmp_path / "data", set="dev", limit=None, workers=4, systems=None, engine="plain", scripted=True)
    cases = run.step_cases(args)
    run.step_review(args, run.SCRIPTED, cases)
    result = evaluate.analyze(tmp_path / "data", tmp_path / "results")
    report = result["report"].read_text()
    assert "**Dry run.**" in report and "not study results" in report and "must not be used for patient care" in report
    for heading in ("Table 1.", "Table 5. Pre-specified comparisons", "Table 8. What the code checks did", "Table 9. Can an alert be traced?",
                    "Table 12.", "Table 13. Lists that every system decides the same way", "## Limitations", "## Appendix. Prompts"):
        assert heading in report, heading
    for name in ("summary", "decisions", "by_kind", "by_sub_kind", "decoys", "handoffs", "by_family", "comparisons", "team_agents", "team_wrong",
                 "verifier", "escalations", "traced", "risk_quality", "risk_workload", "policies", "without_disputed", "reviews_scored"):
        assert (tmp_path / "results" / f"{name}.csv").stat().st_size > 0, name
    for figure in ("right_decisions.png", "cost_accuracy.png", "calibration.png"):
        assert (tmp_path / "results" / figure).stat().st_size > 5000
    summary = result["tables"]["summary"]
    assert list(summary["System"]) == ["One agent, no tools", "One agent with tools", "Team", "Team without the code checks"]
    assert set(summary["Cases"]) == {143} and result["completeness"] == "Cases: 143 in the set, 143 reviewed by all 3 systems. Complete."
    verifier = result["tables"]["verifier"].set_index("")
    wrong_column = "Wrong alerts (the medication is not prohibited)"
    # the stand-in plants bad quotes, skipped lookups and wrong numbers, and corrects some when they come back
    assert verifier.loc["- corrected by the checker: the alert stands", "Right alerts"] > 0
    assert verifier.loc["- taken back by the checker: sent to a person", wrong_column] > 0
    assert verifier.loc["- sent to a person", "Alerts"] == verifier.loc["- not corrected: left to the gate", "Alerts"] > 0
    assert result["tables"]["escalations"].iloc[0]["Findings"] > 0
    traced = result["tables"]["traced"].set_index("System")
    alerts = traced.loc["Team", "Alerts in the final answer"]
    assert traced.loc["Team", "Traced in full"] == f"{alerts} of {alerts}" and alerts > 20       # what the gate lets through
    agents_table = result["tables"]["team_agents"].set_index("Measure")["Result"]
    assert agents_table["Found the criterion under test"] == "123 of 123"
    handoffs = result["tables"]["handoffs"].set_index("Answer")
    assert handoffs.loc["Team: the medication agent's facts", "Sent back once for lines left out"] > handoffs.loc[
        "Team: the medication agent's facts", "Still incomplete in the end"] > 0          # most are completed when they come back
    assert handoffs.loc["One agent with tools: its review", "Still incomplete in the end"] == 0
    decoys = result["tables"]["decoys"].set_index("System")
    assert decoys.loc["Team", "Lists with such a line"] == 82
    assert all(int(decoys.loc[name, "The line itself called ok"].split(" of ")[0]) < 82 for name in decoys.index)   # the stand-in hedges on some
    assert "Every line right" in summary.columns
    scored = pd.read_csv(tmp_path / "results" / "reviews_scored.csv")
    assert len(scored) == 143 * 4 and {"right", "unsafe_clear", "wrong_exclusion"} <= set(scored.columns)
