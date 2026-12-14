"""The audit of the answer key: every rule gets a record and a row, and the result is tied to the exact specs."""

import csv
import json

import pytest

from conmed import audit


@pytest.fixture()
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "RECORDS", tmp_path / "docs" / "records.md")
    monkeypatch.setattr(audit, "SHEET", tmp_path / "sheet.csv")
    monkeypatch.setattr(audit, "RESULT", tmp_path / "audit.json")
    monkeypatch.setattr(audit, "ROOT", tmp_path)
    return tmp_path


def fill(path, answers):
    rows = audit.read_sheet(path)
    for row in rows:
        row["reading_correct"], row["notes"] = answers(row["rule_id"])
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=audit.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def test_clauses_read_in_plain_words():
    steroid = {"match": {"classes_any": ["glucocorticoid"], "systemic": True}, "when": {"pred_eq_gt": 10}, "outcome": "prohibited"}
    assert audit.describe_clause(steroid) == ("Prohibited: a glucocorticoid taken systemically (by mouth or injection); still being taken, "
                                              "above 10 mg of prednisone a day or its equivalent.")
    vaccine = {"match": {"classes_any": ["live_vaccine"]}, "when": {"within_days": 30}, "outcome": "prohibited"}
    assert "a live vaccine; still taken, or last taken 30 days or fewer before the reference date" in audit.describe_clause(vaccine)
    cyp = {"match": {"fda": [{"system": "CYP3A", "role": "inhibitor", "strengths": ["strong", "moderate"]}]}, "outcome": "prohibited"}
    assert "a strong or moderate CYP3A inhibitor in FDA's table; still being taken" in audit.describe_clause(cyp)
    named = {"match": {"ingredients_any": ["warfarin", "apixaban", "rivaroxaban"]}, "outcome": "review"}
    assert audit.describe_clause(named).startswith("Needs a person") and "warfarin, apixaban or rivaroxaban" in audit.describe_clause(named)
    local = {"match": {"classes_any": ["anticoagulant", "glucocorticoid"], "systemic": False}, "when": {"duration_gt_days": 21, "daily_dose_lte": 5}, "outcome": "allowed"}
    assert audit.describe_clause(local) == ("Allowed: an anticoagulant or a glucocorticoid that is not systemic (skin, nose, lung or joint); "
                                            "still being taken, for more than 21 days, at or under 5 mg a day.")


def test_every_rule_has_a_record_with_its_criterion_and_examples(rules, paths):
    message = audit.write_sheet()
    text = audit.RECORDS.read_text()
    assert "answers kept" not in message and text.count("\n### ") == 44 and f"Rule specs hash: `{audit.specs_hash()}`" in text
    for trial in rules.values():
        for rule in trial["rules"]:
            assert f"### {rule['rule_id']}: {rule['label']}" in text and f"> {rule['criterion_text']}" in text
    assert text.count("- prohibited: `") + text.count("- needs a person: `") >= 44
    rows = audit.read_sheet(audit.SHEET)
    assert len(rows) == 44 and list(rows[0]) == audit.COLUMNS and rows[0]["set"] == "dev" and rows[-1]["set"] == "test"
    # the sheet stands on its own: the criterion, the reading in numbered lines and graded examples are in every row
    by_id = {rule["rule_id"]: rule for trial in rules.values() for rule in trial["rules"]}
    for row in rows:
        rule = by_id[row["rule_id"]]
        assert row["criterion_text"] == rule["criterion_text"].strip() and row["answer_key_reading"].startswith("1. ")
        assert row["answer_key_reading"].count("\n") >= len(rule["clauses"]) - 1 and "prohibited: " in row["examples"] + "prohibited: "
        assert row["reading_correct"] == "" and row["notes"] == "" and row["spec"] == audit.rule_hash(rule)
    assert sum("Kept out of this trial's lists" in row["answer_key_reading"] for row in rows) > 20
    assert all("case " in row["examples"] for row in rows)
    assert all(row["reading_correct"] == "" for row in rows)


def test_recording_a_filled_sheet(paths, capsys):
    audit.write_sheet()
    assert audit.status_line().startswith("No person has checked the rule specs against their criteria")
    fill(audit.SHEET, lambda rule_id: ("yes", ""))
    result = audit.record("A. Reviewer")
    assert (result["confirmed"], result["not_confirmed"], result["not_answered"], result["rules"]) == (44, [], [], 44)
    assert audit.status_line().startswith("44 of 44 rule specs were confirmed against their criteria by A. Reviewer on ")
    assert "44 answers kept" in audit.write_sheet()                    # writing the sheet again keeps what was answered
    assert all(row["reading_correct"] == "yes" for row in audit.read_sheet(audit.SHEET))

    first = audit.read_sheet(audit.SHEET)[0]["rule_id"]
    second = audit.read_sheet(audit.SHEET)[1]["rule_id"]
    fill(audit.SHEET, lambda rule_id: ("No", "the limit is read the wrong way") if rule_id == first else ("", "") if rule_id == second else ("YES", ""))
    result = audit.record("A. Reviewer")
    assert result["confirmed"] == 42 and result["not_confirmed"] == [{"rule_id": first, "notes": "the limit is read the wrong way"}]
    assert result["not_answered"] == [second]
    assert f"not confirmed: {first}; not yet checked: 1." in audit.status_line()


def test_an_answer_counts_only_for_the_spec_it_was_given_for(paths, rules, monkeypatch):
    audit.write_sheet()
    fill(audit.SHEET, lambda rule_id: ("yes", "checked"))
    changed = audit.read_sheet(audit.SHEET)[3]["rule_id"]
    edited = json.loads(json.dumps(rules))
    for trial in edited.values():
        for rule in trial["rules"]:
            if rule["rule_id"] == changed:
                rule["clauses"][0]["outcome"] = "review"          # the rule is corrected after it was checked
    monkeypatch.setattr(audit, "load_rules", lambda: edited)
    monkeypatch.setattr(audit, "records_text", lambda cases=None: "records")
    with pytest.raises(SystemExit, match=f"{changed} were given for an earlier version"):
        audit.record("A. Reviewer")
    assert "43 answers kept, 1 cleared because the rule changed" in audit.write_sheet()
    rows = {row["rule_id"]: row for row in audit.read_sheet(audit.SHEET)}
    assert rows[changed]["reading_correct"] == "" and rows[changed]["notes"] == ""
    assert sum(row["reading_correct"] == "yes" for row in rows.values()) == 43
    assert audit.record("A. Reviewer")["not_answered"] == [changed]


def test_an_audit_of_other_specs_is_out_of_date(paths):
    audit.write_sheet()
    fill(audit.SHEET, lambda rule_id: ("yes", ""))
    audit.record("A. Reviewer")
    saved = json.loads(audit.RESULT.read_text())
    audit.RESULT.write_text(json.dumps({**saved, "specs_hash": "an-earlier-version"}))
    assert "earlier version of the specs and has to be repeated" in audit.status_line()


def test_unreadable_sheets_are_refused(paths):
    with pytest.raises(SystemExit, match="does not exist"):
        audit.record("A. Reviewer")
    audit.write_sheet()
    fill(audit.SHEET, lambda rule_id: ("maybe", ""))
    with pytest.raises(SystemExit, match="must be yes or no"):
        audit.record("A. Reviewer")
    with audit.SHEET.open("a", newline="") as handle:
        handle.write("NCT00000000-E1,dev,E1,another study,abcd1234,yes,\n")
    with pytest.raises(SystemExit, match="rules that the rule file does not"):
        audit.record("A. Reviewer")


def test_the_committed_records_are_current(rules):
    """docs/rule_audit_records.md is generated; if the rules or the cases change, it must be generated again."""
    from pathlib import Path

    committed = Path(audit.__file__).parent.parent / "docs" / "rule_audit_records.md"
    assert committed.read_text() == audit.records_text(), "run: python -m conmed.audit sheet"


def test_a_file_that_is_not_the_sheet_is_refused_in_plain_words(paths):
    audit.write_sheet()
    as_saved_by_a_spreadsheet = paths / "rule_audit_sheet - Sheet1.csv"
    as_saved_by_a_spreadsheet.write_bytes(b"\xef\xbb\xbf" + audit.SHEET.read_bytes())          # with a byte-order mark
    assert [r["rule_id"] for r in audit.read_sheet(as_saved_by_a_spreadsheet)] == [r["rule_id"] for r in audit.read_sheet(audit.SHEET)]
    workbook = paths / "rule_audit_sheet.xlsx"
    workbook.write_bytes(b"PK\x03\x04\x14\x00\x06\x00\x08\x00\xff\xfe not text at all \x00\x9c")
    renamed = paths / "renamed.csv"
    renamed.write_text("Rule,Correct?\nNCT1-E2,yes\n")
    empty = paths / "empty.csv"
    empty.write_text("")
    for wrong in (workbook, renamed, empty):
        with pytest.raises(SystemExit, match="is not the audit sheet saved as CSV.*Comma-separated values"):
            audit.record("A. B.", wrong)
    assert not audit.RESULT.exists()


def test_the_check_for_scripts_passes_only_when_every_rule_is_confirmed(paths, monkeypatch, capsys):
    import sys

    def check():
        monkeypatch.setattr(sys, "argv", ["audit", "check"])
        with pytest.raises(SystemExit) as stop:
            audit.main()
        return stop.value.code, capsys.readouterr().out

    audit.write_sheet()
    assert check()[0] == 2 and audit.gap().startswith("the check of the rule specs has not been recorded")
    fill(audit.SHEET, lambda rule_id: ("yes", "") if rule_id != "NCT04606446-E6" else ("", ""))
    audit.record("A. B.")
    assert check() == (2, "Not complete: 1 rule specs have not been checked yet.\n")
    fill(audit.SHEET, lambda rule_id: ("yes", "") if rule_id != "NCT04606446-E6" else ("no", "too strict"))
    audit.record("A. B.")
    assert check()[0] == 2 and "did not confirm NCT04606446-E6" in audit.gap()
    fill(audit.SHEET, lambda rule_id: ("yes", ""))
    audit.record("A. B.")
    code, text = check()
    assert code == 0 and text.startswith("Complete: 44 of 44 rule specs were confirmed") and audit.gap() is None
