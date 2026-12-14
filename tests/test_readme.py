"""The numbers in the README are the numbers in the committed results."""

import csv
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
RUN = "claude-haiku-5-5/prompts-2026-12-10b"
NAMES = {"single_no_tools": "One agent, no tools", "single_tools": "One agent with tools", "team": "Team"}


def table(path):
    path = ROOT / "results" / path
    if not path.exists():
        pytest.skip("the study's results are not in this copy")
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


@pytest.fixture(scope="module")
def readme():
    return (ROOT / "README.md").read_text(encoding="utf-8")


def right(set_name):
    """System -> 'n of N' right decisions, counted from the scored reviews."""
    out = {}
    for row in table(f"{set_name}/{RUN}/reviews_scored.csv"):
        if row["system"] in NAMES:
            done = out.setdefault(NAMES[row["system"]], [0, 0])
            done[0] += row["right"] == "True"
            done[1] += 1
    return {name: f"{n} of {total}" for name, (n, total) in out.items()}


def with_interval(count, cell):
    """'335 of 336' and '100% (99 to 100)' -> the README's cell; a system that got every list right has no interval there."""
    n, total = count.split(" of ")
    return count if n == total else f"{count}, {cell}"


def test_the_test_set_table(readme):
    summary = {row["System"]: row for row in table(f"test/{RUN}/summary.csv")}
    traced = {row["System"]: row["Traced in full"] for row in table(f"test/{RUN}/traced.csv")}
    referred = {row["System"]: f'{row["Called needs review"]} of {row["Cases"]}' for row in table(f"test/{RUN}/decisions.csv")
                if row["The list has"] == "nothing restricted"}
    counts = right("test")
    for system in NAMES.values():
        row = summary[system]
        line = (f'| {system} | {counts[system]}, {row["Right decision (95% CI)"]} | {row["Unsafe clears"]} | {row["Wrong exclusions"]} | '
                f'{referred[system]} | {traced[system]} | {row["Tokens per case"]} | {row["Seconds per case, median"]} |')
        assert line in readme, line
    assert "one agent with lookup tools decided 335 lists" in readme and "one agent without tools 332, and the team 309" in readme
    assert (counts["One agent with tools"], counts["One agent, no tools"], counts["Team"]) == ("335 of 336", "332 of 336", "309 of 336")
    tokens = {name: int(summary[name]["Tokens per case"].replace(",", "")) for name in NAMES.values()}
    assert round(tokens["Team"] / tokens["One agent with tools"], 1) == 4.5 and "4.5 times the tokens" in readme


def test_the_two_comparisons(readme):
    rows = table(f"test/{RUN}/comparisons.csv")
    labels = ["One agent with tools against one agent without", "Team against one agent with tools"]
    for label, row in zip(labels, rows):
        difference = row["Difference in right decisions (95% CI)"].replace("+1 points", "+1 point")
        line = f'| {label} | {difference} | {row["Only the first right"]} | {row["Only the second right"]} | {row["p, Holm-adjusted"]} |'
        assert line in readme, line
    assert rows[1]["Difference in right decisions (95% CI)"] == "-8 points (-15 to -1)" and "by 8 points (95% CI\n> 1 to 15)" in readme


def test_the_constructed_set_table(readme):
    summary = {row["System"]: row for row in table(f"constructed/{RUN}/summary.csv")}
    counts = right("constructed")
    for system in NAMES.values():
        row = summary[system]
        line = f'| {system} | {with_interval(counts[system], row["Right decision (95% CI)"])} | {row["Unsafe clears"]} | {row["Wrong exclusions"]} |'
        assert line in readme, line


def test_the_reliability_table(readme):
    rows = table(f"reliability/{RUN}/summary.csv")
    for system in NAMES.values():
        mine = [row for row in rows if row["System"] == system]
        same = [row["Same decision (95% CI)"].split(":")[0] for row in mine]
        kept = sum(int(row["Lines the same"].split(" of ")[0]) for row in mine)
        lines = sum(int(row["Lines the same"].split(" of ")[1]) for row in mine)
        line = f"| {system} | " + " | ".join(same) + f" | {kept:,} of {lines:,} |"
        assert line in readme, line
    assert [row["Variant"] for row in rows[:4]] == ["The same list again", "Lines in another order", "Other names for the same products",
                                                    "One more everyday medication"]


def test_the_development_rounds(readme):
    first = {row["System"]: row["Right decision (95% CI)"] for row in table("history/round1/summary.csv")}
    second, third = right_history("history/round2"), right("dev")
    for system in NAMES.values():
        assert f"| {system} | {first[system]} | {second[system]} | {third[system]} |" in readme


def right_history(folder):
    out = {}
    for row in table(f"{folder}/reviews_scored.csv"):
        if row["system"] in NAMES:
            done = out.setdefault(NAMES[row["system"]], [0, 0])
            done[0] += row["right"] == "True"
            done[1] += 1
    return {name: f"{n} of {total}" for name, (n, total) in out.items()}


def test_why_the_team_lost(readme):
    team = next(row for row in table(f"test/{RUN}/posthoc_where.csv") if row["System"] == "Team")
    own = {row["Measure"]: row["Result"] for row in table(f"test/{RUN}/posthoc_own_checker.csv")}
    other = {(row["Trial"], row["Criterion"]): row for row in table(f"test/{RUN}/posthoc_other_criteria.csv")}
    blamed = {key: int(row["Wrong decisions put down to it"]) for key, row in other.items()}
    kinds = {12: [("NCT06673329", "E16"), ("NCT07469683", "E23"), ("NCT05770037", "E20")],      # catch-alls
             9: [("NCT07469683", "E2"), ("NCT07737925", "E8")],                                 # about a disease
             6: [("NCT06673329", "E20"), ("NCT05361798", "E8")]}                                # immunosuppression, left to judgment
    assert all(sum(blamed[key] for key in keys) == total for total, keys in kinds.items())
    assert sum(blamed.values()) == int(team["Wrong decisions"]) == 27 and "All 27 wrong decisions come from seven other criteria, in 5 of the 20 trials" in readme
    assert team["Lines graded against the key"] == "121" and "The team graded 121 medication" in readme
    assert own["Rule reader picked the criterion under test"] == "296 of 296" and "in 296 of 296 lists" in readme
    assert own["The checker of that criterion graded the planted medication as the key has it"] == "296 of 296"
    e16 = other[("NCT06673329", "E16")]
    assert (e16["Lists with a line graded against the key under it"], e16["Lists of the trial"]) == ("19", "22") and "in 19 of that trial's 22 lists" in readme
    for cells in ("| A catch-all that leaves \"any condition or treatment\" to the investigator | 12 |", "| A criterion about a disease | 9 |",
                  "| A criterion on immunosuppression that leaves the time frame or the effect to judgment | 6 |"):
        assert cells in readme
    gate = table(f"test/{RUN}/verifier.csv")
    checked = next(row for row in gate if row[""] == "- passed every check")
    assert (checked["Alerts"], checked["Wrong alerts (the medication is not prohibited)"]) == ("136", "12") and "examined 136 alerts and passed them all, 12 of them wrong" in readme


def test_the_count_of_reviews_and_the_freeze(readme):
    stored = 0
    for name in ("dev", "test", "constructed", "reliability"):
        path = ROOT / "data" / name / "reviews.jsonl"
        if not path.exists():
            pytest.skip("the study's reviews are not in this copy")
        with path.open(encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
        assert all(row["status"] == "ok" and row["prompt_version"] == "2026-12-10b" and row["model"] == "claude-haiku-5-5" for row in rows)
        assert len({(row["case_id"], row["system"]) for row in rows}) == len(rows)
        stored += len(rows)
    assert stored == 2634 and "2,634 reviews" in readme and "No call failed" in readme
    freeze = json.loads((ROOT / "data" / "test" / "freeze.json").read_text())
    assert (freeze["prompt_version"], freeze["code_version"], freeze["answer_key_checked_by_a_person"]) == ("2026-12-10b", "2026-12-10.3", False)
    first = min(json.loads(line)["timestamp_utc"] for line in (ROOT / "data" / "test" / "reviews.jsonl").open(encoding="utf-8") if line.strip())
    assert first >= freeze["frozen_utc"]       # no test-set review is older than the freeze
