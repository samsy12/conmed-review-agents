"""The tables added after the test run: which criterion is behind a line that a system graded against the key."""

import csv
import json
from pathlib import Path

import pytest

from conmed import agents, evaluate, posthoc
from conmed.cases import fingerprint
from conmed.rules import decide

MODEL = "model-under-test"
SYSTEMS = ("single_no_tools", "single_tools", "team")
ROOT = Path(__file__).parent.parent


def write(folder, cases, reviews):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cases))
    (folder / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in reviews))
    return folder


def review(case, system, graded=None, detail=None):
    """A stored review. `graded` maps a line to (status, criterion cited); None means the answer key's own answer."""
    if graded is None:
        graded = {e["line"]: (e["status"], e["criterion"]) for e in case["expected"] if e["status"] != "ok"}
    meds = [{"line": m["line"], "status": graded.get(m["line"], ("ok", ""))[0], "criterion": graded.get(m["line"], ("ok", ""))[1],
             "reason": "", "evidence": "", "risk": 0.5, "risk_given": True, "listed": True} for m in case["medications"]]
    row = {"case_id": case["case_id"], "case_hash": fingerprint(case), "prompt_version": agents.PROMPT_VERSION, "nct_id": case["nct_id"],
           "set": case["set"], "system": system, "model": MODEL, "status": "ok", "decision": decide([m["status"] for m in meds]),
           "medications": meds, "calls": 1, "lookups": 0, "usage": {"total_tokens": 100}, "seconds": 1.0, "detail": detail or {}}
    if system == "team" and detail is None:
        own = [{"criterion": case["criterion"], "restricts": "", "checklist": ""}] if case["criterion"] else []
        row["detail"] = {"rules": own, "medications": [], "findings": [], "first_pass": [dict(m) for m in meds], "verifier": [],
                         "receipts": [], "checkers": [{"criterion": r["criterion"], "applies": True, "returned": []} for r in own]}
    return row


@pytest.fixture(scope="module")
def pair(dev_cases):
    """A list whose planted medication is allowed and one whose planted medication is prohibited, from one trial."""
    for near in dev_cases:
        if near["kind"] != "near_miss":
            continue
        for bad in dev_cases:
            if bad["kind"] == "prohibited" and bad["nct_id"] == near["nct_id"]:
                return near, bad
    raise AssertionError("no such pair in the development set")


def everyday(case):
    return next(m["line"] for m in case["medications"] if m["line"] not in (case["target_line"], case.get("decoy_line", 0)))


def tables(tmp_path, cases, reviews):
    return posthoc.write(write(tmp_path / "data", cases, reviews), tmp_path / "out", MODEL, agents.PROMPT_VERSION, "dev")


def test_a_line_against_the_key_is_put_down_to_what_it_cites(tmp_path, pair):
    near, bad = pair
    reviews = [
        review(near, "single_no_tools"), review(bad, "single_no_tools", {}),                              # missed it: cites nothing
        review(near, "single_tools", {near["target_line"]: ("prohibited", near["criterion"])}), review(bad, "single_tools"),
        # the team: the allowed medication sent to a person under E99, an everyday one called prohibited under E98
        review(near, "team", {near["target_line"]: ("needs_review", "E99"), everyday(near): ("prohibited", "E98")}),
        review(bad, "team", {bad["target_line"]: ("prohibited", bad["criterion"]), everyday(bad): ("needs_review", "E99")}),
    ]
    out = tables(tmp_path, [near, bad], reviews)
    where = out["posthoc_where"].set_index("System")
    assert list(where.loc["One agent, no tools"])[:6] == [1, 0, 0, 1, 1, 0]
    assert list(where.loc["One agent with tools"])[:6] == [1, 1, 0, 0, 1, 0]
    assert list(where.loc["Team"]) == [3, 0, 3, 0, 1, 1]      # the second list is still a violation: a right decision
    other = out["posthoc_other_criteria"].set_index("Criterion")
    assert other.loc["E98", "Wrong decisions put down to it"] == 1 and other.loc["E99", "Wrong decisions put down to it"] == 0
    assert other.loc["E99", "Lines"] == 2 and other.loc["E99", "Of these, the planted medication"] == 1
    assert other.loc["E99", "Lists with a line graded against the key under it"] == 2
    lines = out["posthoc_lines"]
    assert set(lines[lines["system"] == "team"]["medication"]) == {"planted", "everyday"}
    text = (tmp_path / "out" / "posthoc.md").read_text()
    assert "not fixed in advance" in text and "| Team | 3 | 0 | 3 | 0 | 1 | 1 |" in text


def test_the_checker_of_the_criterion_under_test_is_read_apart_from_the_others(tmp_path, pair):
    near, bad = pair
    target = near["target_line"]
    picked = [{"criterion": near["criterion"], "restricts": "", "checklist": ""}, {"criterion": "E99", "restricts": "", "checklist": ""}]
    detail = {"rules": picked, "medications": [], "first_pass": [], "verifier": [], "receipts": [],
              "findings": [{"line": target, "criterion": near["criterion"], "status": "ok"},      # its own checker: allowed, as the key has it
                           {"line": target, "criterion": "E99", "status": "prohibited"}],          # another checker: prohibited
              "checkers": [{"criterion": near["criterion"], "applies": True, "returned": []}, {"criterion": "E99", "applies": True, "returned": []}]}
    never_picked = {"rules": [], "medications": [], "findings": [], "first_pass": [], "verifier": [], "receipts": [], "checkers": []}
    reviews = [review(c, s) for c in (near, bad) for s in ("single_no_tools", "single_tools")]
    reviews += [review(near, "team", {target: ("prohibited", "E99")}, detail=detail), review(bad, "team", {}, detail=never_picked)]
    out = tables(tmp_path, [near, bad], reviews)
    own = dict(out["posthoc_own_checker"].values.tolist())
    assert own["Planted medications"] == "2"
    assert own["Rule reader picked the criterion under test"] == "1 of 2"
    assert own["The checker of that criterion graded the planted medication as the key has it"] == "1 of 1"
    assert own["Planted medications whose final status differs from the key"] == "2 of 2"
    assert own["- the final status comes from a finding under another criterion"] == "1"
    assert own["- the criterion under test was not picked, so nothing checked it"] == "1"
    other = out["posthoc_other_criteria"]
    assert list(other["Criterion"]) == ["E99"] and int(other["Picked by the rule reader"].iloc[0]) == 1
    assert int(other["Its checker called it a medication rule"].iloc[0]) == 1 and int(other["Lists of the trial"].iloc[0]) == 2


def test_it_changes_no_number_of_the_report_and_rescoring_redoes_it_where_it_was_made(tmp_path, pair):
    near, bad = pair
    data = tmp_path / "data"
    reviews = [review(c, s) for c in (near, bad) for s in SYSTEMS]
    write(data / "dev", [near, bad], reviews)
    with_it = tmp_path / "results" / "dev" / MODEL / f"prompts-{agents.PROMPT_VERSION}"
    without = tmp_path / "results" / "dev" / MODEL / "prompts-kept-plain"
    evaluate.analyze(data / "dev", with_it, set_name="dev")
    before = {p.name: p.read_bytes() for p in with_it.glob("*.csv")}
    posthoc.write(data / "dev", with_it, MODEL, agents.PROMPT_VERSION, "dev")
    assert {p.name: p.read_bytes() for p in with_it.glob("*.csv") if not p.name.startswith("posthoc")} == before
    made = {name: (with_it / name).read_bytes() for name in posthoc.FILES}
    without.mkdir(parents=True)
    (without / "run.json").write_text((with_it / "run.json").read_text())
    for name in posthoc.FILES[:-1]:
        (with_it / name).unlink()
    assert set(evaluate.rescore(tmp_path / "results", data)) == {with_it, without}
    assert {name: (with_it / name).read_bytes() for name in posthoc.FILES} == made
    assert not any((without / name).exists() for name in posthoc.FILES)       # only where it had been made


def test_a_run_without_a_single_review_is_refused(tmp_path, pair):
    with pytest.raises(SystemExit):
        posthoc.write(write(tmp_path / "data", list(pair), []), tmp_path / "out", MODEL, agents.PROMPT_VERSION, "dev")


def committed(name):
    path = ROOT / "results" / "test" / "claude-haiku-5-5" / f"prompts-{agents.PROMPT_VERSION}" / name
    if not path.exists():
        pytest.skip("the test run's results are not in this copy")
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_the_committed_test_run_says_what_the_readme_says_about_the_team():
    """The README's account of why the team lost rests on these four numbers."""
    team = next(row for row in committed("posthoc_where.csv") if row["System"] == "Team")
    assert (team["Lines graded against the key"], team["Citing a rule of the answer key"], team["Wrong decisions"],
            team["Wrong decisions in which every such line cites another criterion"]) == ("121", "0", "27", "27")
    own = {row["Measure"]: row["Result"] for row in committed("posthoc_own_checker.csv")}
    assert own["The checker of that criterion graded the planted medication as the key has it"] == "296 of 296"
    blamed = {(row["Trial"], row["Criterion"]): int(row["Wrong decisions put down to it"]) for row in committed("posthoc_other_criteria.csv")}
    assert sum(blamed.values()) == 27 and sum(1 for n in blamed.values() if n) == 7 and len({t for (t, _), n in blamed.items() if n}) == 5
