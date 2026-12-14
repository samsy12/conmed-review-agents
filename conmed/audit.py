"""A person's check of the answer key: every rule spec beside the criterion it was read from.

    python -m conmed.audit sheet                       # write the records and the sheet (answers given are kept)
    python -m conmed.audit record --reviewer "A. B."   # read the filled sheet and record the result
    python -m conmed.audit status
    python -m conmed.audit check                       # exit code 0 only when every rule is confirmed

The rule specs in data/rules/curated_rules.json decide every right answer in the study, and they were drafted with an
AI assistant. A person can read each one against its criterion. Nothing waits for that check, and until it is
recorded every report says that no person has checked the answer key. The check has three steps:

1. `sheet` writes docs/rule_audit_records.md (each rule: the criterion word for word, how the answer key reads it in
   plain words, and two medications from the cases) and data/rules/rule_audit_sheet.csv.
2. The reviewer fills in the sheet: reading_correct (yes or no) and notes for every rule.
3. `record` writes data/rules/rule_audit.json. The reports quote it. It is tied to the exact rule file by a hash, so
   an audit of earlier specs is reported as out of date.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

from .cases import build_cases
from .rules import RULES_PATH, load_rules
from .tools import class_name

ROOT = Path(__file__).parent.parent
RECORDS = ROOT / "docs" / "rule_audit_records.md"
SHEET = RULES_PATH.parent / "rule_audit_sheet.csv"
RESULT = RULES_PATH.parent / "rule_audit.json"
# The sheet stands on its own: each row has the criterion, the answer key's reading and example medications beside the
# two columns the reviewer fills in. `spec` is a mark of the rule's spec, and comes last because nobody reads it.
COLUMNS = ["rule_id", "set", "criterion", "label", "criterion_text", "answer_key_reading", "examples", "reading_correct", "notes", "spec"]


def specs_hash() -> str:
    """A hash of the rule specs alone, so that the audit stays valid when only comments or notes change."""
    rules = [[r["rule_id"], r["criterion_text"], r["clauses"]] for t in load_rules().values() for r in t["rules"]]
    return hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()[:16]


def rule_hash(rule: dict[str, Any]) -> str:
    """A mark of one rule's criterion and clauses. An answer on the sheet counts only for the spec it was given for.
    The leading letter keeps spreadsheet programs from reading a mark such as 123e4567 as a number."""
    return "s" + hashlib.sha256(json.dumps([rule["criterion_text"], rule["clauses"]], sort_keys=True).encode()).hexdigest()[:8]


def _either(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


def _a(name: str) -> str:
    return ("an " if name[0].lower() in "aeiou" else "a ") + name


def _ordered(rules: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """Development trials first, then test trials, each by NCT id: the order of the records and of the sheet."""
    return sorted(rules.items(), key=lambda item: (item[1]["set"] != "dev", item[0]))


def describe_clause(clause: dict[str, Any]) -> str:
    """One clause in plain words."""
    match, when = clause["match"], clause.get("when", {})
    what = []
    if "classes_any" in match:
        what.append(_either([_a(class_name(c)) for c in match["classes_any"]]))
    if "ingredients_any" in match:
        what.append(_either(match["ingredients_any"]))
    for row in match.get("fda", []):
        strengths = (_either(row["strengths"]) + " ") if row.get("strengths") else ""
        what.append(f"a {strengths}{row['system']} {row['role']} in FDA's table")
    subject = " that is also ".join(what) or "any medication"
    if "systemic" in match:
        subject += " taken systemically (by mouth or injection)" if match["systemic"] else " that is not systemic (skin, nose, lung or joint)"
    conditions = []
    if "within_days" in when:
        conditions.append(f"still taken, or last taken {when['within_days']} days or fewer before the reference date")
    else:
        conditions.append("still being taken")
    if "duration_gt_days" in when:
        conditions.append(f"for more than {when['duration_gt_days']} days")
    for key, text in (("pred_eq_gt", "above {} mg of prednisone a day or its equivalent"), ("pred_eq_lte", "at or under {} mg of prednisone a day or its equivalent"),
                      ("daily_dose_gt", "above {} mg a day"), ("daily_dose_lte", "at or under {} mg a day")):
        if key in when:
            conditions.append(text.format(f"{when[key]:g}"))
    outcome = {"prohibited": "Prohibited", "allowed": "Allowed",
               "review": "Needs a person (the criterion leaves it to the sponsor or the investigator)"}[clause["outcome"]]
    return f"{outcome}: {subject}; {', '.join(conditions)}."


def _examples(cases: list[dict[str, Any]], rule_id: str) -> list[str]:
    out = []
    for kind, name in (("prohibited", "prohibited"), ("discretion", "needs a person"), ("near_miss", "allowed (a near miss)")):
        case = next((c for c in cases if c["rule_id"] == rule_id and c["kind"] == kind), None)
        if case:
            line = case["medications"][case["target_line"] - 1]["text"].split(". ", 1)[1]
            extra = f" [{case['sub_kind']}]" if kind == "near_miss" else ""
            out.append(f"- {name}{extra}: `{line}` (case {case['case_id']}, reference date {case['reference_date']})")
    return out


def kept_out(trial: dict[str, Any]) -> str:
    """What a trial's lists avoid and why, in one sentence, or nothing."""
    avoided = [class_name(c.split(":")[0]) + (f" ({c.split(':')[1]} only)" if ":" in c else "") for c in trial["avoid_classes"]]
    avoided += [i.replace(":", " ") + (" mg" if ":" in i else "") for i in trial["avoid_ingredients"]]
    if not avoided and not trial["note"]:
        return ""
    return f"Kept out of this trial's lists: {', '.join(avoided) or 'nothing'}." + (f" Why: {trial['note']}." if trial["note"] else "")


def reading(rule: dict[str, Any]) -> list[str]:
    """How the answer key reads a rule: its clauses in plain words, in the order they are tried."""
    return [f"{n}. {describe_clause(c)}" + (f" ({c['why']})" if c.get("why") else "") for n, c in enumerate(rule["clauses"], start=1)]


def records_text(cases: list[dict[str, Any]] | None = None) -> str:
    rules = load_rules()
    cases = cases or build_cases(rules, "dev") + build_cases(rules, "test")
    n_rules = sum(len(t["rules"]) for t in rules.values())
    parts = [f"""# Rule audit records

{n_rules} medication rules from {len(rules)} trials, each beside the criterion it was read from. Generated by
`python -m conmed.audit sheet`; do not edit by hand. Rule specs hash: `{specs_hash()}`.

**How to check a rule.** Read the criterion. Then read the numbered lines: they are tried in order, and the first
line that fits a medication decides. A medication that fits no line is not restricted by this rule. Ask:

1. Does each line say what the criterion says? Look at limits (is ">10 mg" read as above 10, not 10 and above?), at
   routes, at named exceptions and at time windows.
2. Is anything the criterion clearly forbids missing from the lines? (Parts that a medication list cannot settle are
   left out on purpose and named under "Kept out of this trial's lists".)
3. Are the example medications graded the way you would grade them?

In `data/rules/rule_audit_sheet.csv`, write **yes** or **no** in `reading_correct`, and for a no, what is wrong. The
sheet has the same three things for every rule (the criterion, the reading, the examples), so the check can be done
in the sheet alone.
"""]
    for nct, trial in _ordered(rules):
        parts.append(f"\n## {nct} ({trial['set']} set)\n\n{trial['title']}\n")
        if kept_out(trial):
            parts.append(kept_out(trial) + "\n")
        for rule in trial["rules"]:
            lines = "\n".join(f"{n}. {describe_clause(c)}" + (f" *({c['why']})*" if c.get("why") else "") for n, c in enumerate(rule["clauses"], start=1))
            examples = "\n".join(_examples(cases, rule["rule_id"]))
            parts.append(f"### {rule['rule_id']}: {rule['label']}\n\n**Criterion {rule['criterion']}, word for word:**\n\n"
                         f"> {rule['criterion_text']}\n\n**How the answer key reads it:**\n\n{lines}\n\n"
                         f"**From the cases:**\n\n{examples or '- (no example)'}\n")
    return "\n".join(parts)


def read_sheet(path: Path) -> list[dict[str, str]]:
    """The sheet's rows. Refuses, in plain words, a file that is not the sheet saved as CSV (a spreadsheet file, or
    a sheet whose header row was changed)."""
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            rows = [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(handle)]
    except (UnicodeDecodeError, csv.Error):
        rows = []
    if not rows or not {"rule_id", "spec", "reading_correct"} <= set(rows[0]):
        raise SystemExit(f"{path.name} is not the audit sheet saved as CSV: it needs the columns {', '.join(COLUMNS)}. In Google "
                         "Sheets use File > Download > Comma-separated values (.csv), and leave the first row as it is.")
    return rows


def write_sheet() -> str:
    """Write the records and the sheet. Answers already on the sheet are kept for every rule whose spec has not
    changed since; a rule that changed, or is new, gets an empty row."""
    rules = load_rules()
    cases = build_cases(rules, "dev") + build_cases(rules, "test")
    RECORDS.parent.mkdir(parents=True, exist_ok=True)
    RECORDS.write_text(records_text(cases), encoding="utf-8")
    earlier = {row.get("rule_id", ""): row for row in read_sheet(SHEET)} if SHEET.exists() else {}
    kept = reset = 0
    with SHEET.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        for _, trial in _ordered(load_rules()):
            for rule in trial["rules"]:
                before = earlier.get(rule["rule_id"], {})
                same = before.get("spec") == rule_hash(rule)
                answered = bool(before.get("reading_correct"))
                kept += same and answered
                reset += answered and not same
                writer.writerow({"rule_id": rule["rule_id"], "set": trial["set"], "criterion": rule["criterion"], "label": rule["label"],
                                 "criterion_text": rule["criterion_text"],
                                 "answer_key_reading": "\n".join(reading(rule) + ([kept_out(trial)] if kept_out(trial) else [])),
                                 "examples": "\n".join(line.lstrip("- ").replace("`", "") for line in _examples(cases, rule["rule_id"])),
                                 "spec": rule_hash(rule), "reading_correct": before.get("reading_correct", "") if same else "",
                                 "notes": before.get("notes", "") if same else ""})
    text = f"Wrote {RECORDS.relative_to(ROOT)} and {SHEET.relative_to(ROOT)}"
    if kept or reset:
        text += f": {kept} answers kept" + (f", {reset} cleared because the rule changed since they were given" if reset else "")
    return text + "."


def record(reviewer: str, sheet: Path | None = None) -> dict[str, Any]:
    sheet = sheet or SHEET
    if not sheet.exists():
        raise SystemExit(f"{sheet} does not exist. Run: python -m conmed.audit sheet")
    known = {r["rule_id"] for t in load_rules().values() for r in t["rules"]}
    rows = {row.get("rule_id", ""): row for row in read_sheet(sheet)}
    unknown = sorted(set(rows) - known)
    if unknown:
        raise SystemExit(f"The sheet has rules that the rule file does not: {', '.join(unknown[:5])}. Is it the sheet of another version?")
    current = {r["rule_id"]: rule_hash(r) for t in load_rules().values() for r in t["rules"]}
    outdated = sorted(rule_id for rule_id, row in rows.items() if row.get("reading_correct") and row.get("spec") != current[rule_id])
    if outdated:
        raise SystemExit(f"The sheet's answers for {', '.join(outdated[:5])} were given for an earlier version of those rules. Run "
                         "`python -m conmed.audit sheet` (it keeps the answers that still apply), check the rules it cleared, "
                         "and record again.")
    answers = {rule_id: rows.get(rule_id, {}).get("reading_correct", "").lower() for rule_id in sorted(known)}
    bad = sorted(rule_id for rule_id, answer in answers.items() if answer not in ("yes", "no", ""))
    if bad:
        raise SystemExit(f"reading_correct must be yes or no. Check: {', '.join(bad[:5])}")
    result = {
        "reviewer": reviewer, "date": date.today().isoformat(), "specs_hash": specs_hash(), "rules": len(known),
        "confirmed": sum(a == "yes" for a in answers.values()),
        "not_confirmed": [{"rule_id": rule_id, "notes": rows[rule_id].get("notes", "")} for rule_id, a in answers.items() if a == "no"],
        "not_answered": sorted(rule_id for rule_id, a in answers.items() if not a),
    }
    RESULT.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return result


def gap() -> str | None:
    """What is still missing from a person's check of the answer key, or None when it is complete and current."""
    if not RESULT.exists():
        return "the check of the rule specs has not been recorded"
    result = json.loads(RESULT.read_text(encoding="utf-8"))
    if result.get("specs_hash") != specs_hash():
        return "the check of the rule specs was made on an earlier version of the specs and has to be repeated"
    if result.get("not_answered"):
        return f"{len(result['not_answered'])} rule specs have not been checked yet"
    if result.get("not_confirmed"):
        return ("the check did not confirm " + ", ".join(item["rule_id"] for item in result["not_confirmed"])
                + "; those rules have to be corrected and checked again")
    return None


def state() -> str:
    """Where a person's check of the rule specs stands: "none" (nothing recorded), "open" (recorded, but made on
    earlier specs, unfinished, or with a rule not confirmed) or "complete"."""
    if not RESULT.exists():
        return "none"
    return "complete" if gap() is None else "open"


def status_line() -> str:
    """One sentence for the reports: how far a person's check of the rule specs has got."""
    if not RESULT.exists():
        return ("No person has checked the rule specs against their criteria (`docs/rule_audit_records.md` shows every "
                "rule beside its criterion, and `python -m conmed.audit` records such a check).")
    result = json.loads(RESULT.read_text(encoding="utf-8"))
    if result.get("specs_hash") != specs_hash():
        return (f"A check of the rule specs by {result['reviewer']} on {result['date']} was made on an earlier version of "
                "the specs and has to be repeated.")
    text = f"{result['confirmed']} of {result['rules']} rule specs were confirmed against their criteria by {result['reviewer']} on {result['date']}"
    if result["not_confirmed"]:
        text += f"; not confirmed: {', '.join(item['rule_id'] for item in result['not_confirmed'])}"
    if result["not_answered"]:
        text += f"; not yet checked: {len(result['not_answered'])}"
    return text + "."


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["sheet", "record", "status", "check"])
    parser.add_argument("--reviewer", default=None, help="who checked the rules (for record)")
    parser.add_argument("--sheet", type=Path, default=None, help="the filled sheet (default: data/rules/rule_audit_sheet.csv)")
    args = parser.parse_args()
    if args.step == "check":   # for scripts: exit code 0 when the check is complete and current, 2 when it is not
        missing = gap()
        print(f"Not complete: {missing}." if missing else "Complete: " + status_line())
        raise SystemExit(2 if missing else 0)
    if args.step == "sheet":
        print(write_sheet())
    elif args.step == "record":
        if not args.reviewer:
            raise SystemExit('Say who checked the rules: --reviewer "Your Name"')
        result = record(args.reviewer, args.sheet)
        print(f"Recorded: {result['confirmed']} of {result['rules']} confirmed, {len(result['not_confirmed'])} not confirmed, "
              f"{len(result['not_answered'])} not answered -> {RESULT.relative_to(ROOT)}")
    print(status_line())


if __name__ == "__main__":
    main()
