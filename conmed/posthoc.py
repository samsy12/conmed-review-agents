"""After the run: which criterion is behind every line that a system graded against the answer key?

    python -m conmed.posthoc                     # the test set
    python -m conmed.posthoc --set constructed

This is not one of the analyses fixed in advance. It was added on 12 December 2026, after the test run had been read
(`docs/analysis_plan.md` says so), to answer a question that the reading raised: did the team's wrong decisions come
from the rules of the answer key, or from other criteria of the protocol? It counts; it grades nothing again, and no
number of the reports changes.

For every medication line whose status differs from the key, the criterion that the system cited is one of three
things: a rule of the answer key, another criterion of the protocol, or none (the line was called ok). For the team
it also asks what the checker of the criterion under test said about the planted medication, apart from what the
other checkers said, and lists every other criterion that a checker applied against the key.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pandas as pd

from . import agents
from .evaluate import LABELS, ROOT, load, slug
from .run import latest_ok, rules_for, trial_inputs

KEY_RULE, OTHER, NONE = "a rule of the answer key", "another criterion of the protocol", "no criterion (the line was called ok)"
STRICT = {"ok": 0, "needs_review": 1, "prohibited": 2}
FILES = ("posthoc_lines.csv", "posthoc_where.csv", "posthoc_own_checker.csv", "posthoc_other_criteria.csv", "posthoc.md")


def key_criteria(set_name: str) -> dict[str, set[str]]:
    """For every trial of the set's rule specs, the ids of the criteria that are rules of the answer key."""
    return {nct: {rule["criterion"] for rule in trial["rules"]} for nct, trial in rules_for(set_name).items()}


def reviewed(data: dict[str, Any], model: str, prompt_version: str) -> tuple[list[dict[str, Any]], dict, list[str]]:
    """The cases that every system reviewed, their reviews and the systems: the same selection as the reports."""
    done = latest_ok(data["reviews"], model, data["cases"], prompt_version)
    systems = [s for s in agents.SYSTEMS if any(key[1] == s for key in done)]
    cases = [c for c in data["cases"] if all((c["case_id"], s) in done for s in systems)] if systems else []
    return cases, done, systems


def lines_against_key(cases: list[dict[str, Any]], done: dict, systems: list[str], key: dict[str, set[str]]) -> pd.DataFrame:
    """One row for every medication line that a system graded otherwise than the answer key."""
    rows = []
    for case in cases:
        rules = key.get(case["nct_id"], set())
        for system in systems:
            review = done[(case["case_id"], system)]
            got = {m["line"]: m for m in review["medications"]}
            for want in case["expected"]:
                med = got.get(want["line"], {})
                status = med.get("status", "ok")
                if status == want["status"]:
                    continue
                cited = med.get("criterion") or ""
                role = ("planted" if want["line"] == case.get("target_line") else
                        "everyday, a fact not recorded" if want["line"] == case.get("decoy_line") else "everyday")
                rows.append({"case_id": case["case_id"], "nct_id": case["nct_id"], "system": system, "line": want["line"],
                             "medication": role, "key": want["status"], "answer": status, "criterion_cited": cited,
                             "cited_is": NONE if not cited else KEY_RULE if cited in rules else OTHER,
                             "decision_right": review["decision"] == case["decision"]})
    columns = ["case_id", "nct_id", "system", "line", "medication", "key", "answer", "criterion_cited", "cited_is", "decision_right"]
    return pd.DataFrame(rows, columns=columns)


def where_table(cases: list[dict[str, Any]], done: dict, systems: list[str], lines: pd.DataFrame) -> pd.DataFrame:
    """For each system: its lines against the key by what they cite, and its wrong decisions that rest on other criteria."""
    rows = []
    for system in systems:
        part = lines[lines["system"] == system]
        wrong = [c["case_id"] for c in cases if done[(c["case_id"], system)]["decision"] != c["decision"]]
        of_wrong = part[part["case_id"].isin(wrong)]
        only_other = sum(1 for _, group in of_wrong.groupby("case_id") if (group["cited_is"] == OTHER).all())
        rows.append({"System": LABELS[system], "Lines graded against the key": len(part),
                     "Citing a rule of the answer key": int((part["cited_is"] == KEY_RULE).sum()),
                     "Citing another criterion of the protocol": int((part["cited_is"] == OTHER).sum()),
                     "Citing none (called ok)": int((part["cited_is"] == NONE).sum()),
                     "Wrong decisions": len(wrong),
                     "Wrong decisions in which every such line cites another criterion": only_other})
    return pd.DataFrame(rows)


def own_checker_table(cases: list[dict[str, Any]], done: dict) -> pd.DataFrame:
    """The team only: the checker of the criterion under test, apart from the other checkers. A medication that this
    checker does not list counts as ok, which is what leaving it out means."""
    planted = picked = agrees = final_differs = by_other = not_picked_differs = 0
    for case in cases:
        target = case.get("target_line")
        if not target:
            continue
        review = done[(case["case_id"], "team")]
        detail = review.get("detail") or {}
        want = next(e["status"] for e in case["expected"] if e["line"] == target)
        final = next((m for m in review["medications"] if m["line"] == target), {})
        planted += 1
        was_picked = any(r["criterion"] == case["criterion"] for r in detail.get("rules", []))
        picked += was_picked
        own = [f for f in detail.get("findings", []) if f["line"] == target and f["criterion"] == case["criterion"]]
        own_status = max((f["status"] for f in own), key=lambda s: STRICT.get(s, 1), default="ok")
        agrees += was_picked and own_status == want
        if final.get("status", "ok") != want:
            final_differs += 1
            by_other += bool(final.get("criterion")) and final.get("criterion") != case["criterion"]
            not_picked_differs += not was_picked
    rows = [("Planted medications", str(planted)),
            ("Rule reader picked the criterion under test", f"{picked} of {planted}"),
            ("The checker of that criterion graded the planted medication as the key has it", f"{agrees} of {picked}"),
            ("Planted medications whose final status differs from the key", f"{final_differs} of {planted}"),
            ("- the final status comes from a finding under another criterion", str(by_other)),
            ("- the criterion under test was not picked, so nothing checked it", str(not_picked_differs))]
    return pd.DataFrame(rows, columns=["Measure", "Result"])


def other_criteria_table(cases: list[dict[str, Any]], done: dict, lines: pd.DataFrame, texts: dict[str, dict[str, str]]) -> pd.DataFrame:
    """The team only: every criterion outside the answer key under which a checker graded a line against the key. A
    wrong decision is put down to the criterion behind its strictest such line (the planted line first on a tie, then
    the lowest line number), so each wrong decision is counted once."""
    part = lines[(lines["system"] == "team") & (lines["cited_is"] == OTHER)]
    blamed: dict[tuple[str, str], int] = {}
    for _, group in part[~part["decision_right"].astype(bool)].groupby("case_id"):
        order = group.assign(rank=group["answer"].map(STRICT), planted=group["medication"] == "planted")
        top = order.sort_values(["rank", "planted", "line"], ascending=[False, False, True]).iloc[0]
        blamed[(top["nct_id"], top["criterion_cited"])] = blamed.get((top["nct_id"], top["criterion_cited"]), 0) + 1
    rows = []
    for (nct, criterion), group in part.groupby(["nct_id", "criterion_cited"]):
        of_trial = [c for c in cases if c["nct_id"] == nct]
        details = [done[(c["case_id"], "team")].get("detail") or {} for c in of_trial]
        rows.append({
            "Trial": nct, "Criterion": criterion, "Lists of the trial": len(of_trial),
            "Picked by the rule reader": sum(any(r["criterion"] == criterion for r in d.get("rules", [])) for d in details),
            "Its checker called it a medication rule": sum(any(c["criterion"] == criterion and c.get("applies") for c in d.get("checkers") or []) for d in details),
            "Lists with a line graded against the key under it": group["case_id"].nunique(),
            "Lines": len(group), "Of these, the planted medication": int((group["medication"] == "planted").sum()),
            "Wrong decisions put down to it": blamed.get((nct, criterion), 0),
            "Text": texts.get(nct, {}).get(criterion, ""),
        })
    columns = ["Trial", "Criterion", "Lists of the trial", "Picked by the rule reader", "Its checker called it a medication rule",
               "Lists with a line graded against the key under it", "Lines", "Of these, the planted medication",
               "Wrong decisions put down to it", "Text"]
    out = pd.DataFrame(rows, columns=columns)
    return out.sort_values(["Wrong decisions put down to it", "Lines"], ascending=False).reset_index(drop=True)


def _markdown(frame: pd.DataFrame) -> str:
    head = "| " + " | ".join(str(c) for c in frame.columns) + " |\n| " + " | ".join("---" for _ in frame.columns) + " |\n"
    return head + "".join("| " + " | ".join(str(v).replace("|", "\\|") for v in row) + " |\n" for row in frame.itertuples(index=False))


def report_text(set_name: str, model: str, prompt_version: str, n_cases: int, where: pd.DataFrame, own: pd.DataFrame | None,
                other: pd.DataFrame | None) -> str:
    parts = [
        f"# After the run: where the lines against the answer key came from ({set_name} set, {model})\n",
        f"_Written by `conmed/posthoc.py`, prompt version {prompt_version}, {n_cases} cases. **This analysis was not fixed in "
        "advance.** It was added after the results had been read (`docs/analysis_plan.md`, 12 December 2026). It counts "
        "what the stored reviews say; it grades nothing again, and every number of `report.md` stands as it is._\n",
        "**Table A. Lines graded against the answer key, by the criterion the system cited.** A rule of the answer key is "
        "a criterion that the key treats as a medication rule. Another criterion of the protocol is any other one. "
        "A line that a system called ok cites none.\n",
        _markdown(where),
    ]
    if own is not None:
        parts += ["\n**Table B. The team's checker of the criterion under test, apart from the other checkers.** Each "
                  "checker applies one criterion, and the merge keeps the strictest status for a line, so a planted "
                  "medication that its own checker graded as the key has it can still end up otherwise.\n", _markdown(own)]
    if other is not None:
        if len(other):
            parts += ["\n**Table C. The other criteria under which the team's checkers graded a line against the key.** "
                      "None of them is a rule of the answer key. A wrong decision is put down to the criterion behind its "
                      "strictest such line, so each is counted once.\n", _markdown(other.drop(columns=["Text"])),
                      "\nThe criteria of Table C, word for word:\n"]
            parts += [f"- **{row.Trial} {row.Criterion}.** {row.Text}\n" for row in other.itertuples(index=False)]
        else:
            parts.append("\n**Table C.** No checker of the team graded a line against the key under a criterion outside the key.\n")
    parts.append("\n**How to read it.** A line under \"another criterion\" is counted as wrong because the answer key holds "
                 "that this criterion restricts no medication. The key takes only rules that can be read one way, and no "
                 "person has checked it. Where such a criterion leaves a medication to someone's judgment, a reader may "
                 "side with the system; the criteria are printed above so that this can be judged.\n")
    return "\n".join(parts)


def write(data_dir: Path, outdir: Path, model: str, prompt_version: str, set_name: str | None = None) -> dict[str, pd.DataFrame]:
    """Write the tables of this module beside the report of a scored run, and return them."""
    data = load(data_dir)
    cases, done, systems = reviewed(data, model, prompt_version)
    if not cases:
        raise SystemExit(f"No case in {data_dir} has been reviewed by every system with {model} and prompts {prompt_version}.")
    set_name = set_name or cases[0]["set"]
    lines = lines_against_key(cases, done, systems, key_criteria(set_name))
    texts = {nct: {c.id: c.text for c in list(criteria.inclusion) + list(criteria.exclusion)} for nct, (_, criteria) in trial_inputs(set_name).items()}
    tables = {"posthoc_lines": lines, "posthoc_where": where_table(cases, done, systems, lines)}
    if "team" in systems:
        tables["posthoc_own_checker"] = own_checker_table(cases, done)
        tables["posthoc_other_criteria"] = other_criteria_table(cases, done, lines, texts)
    outdir.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        frame.to_csv(outdir / f"{name}.csv", index=False)
    (outdir / "posthoc.md").write_text(
        report_text(set_name, model, prompt_version, len(cases), tables["posthoc_where"], tables.get("posthoc_own_checker"),
                    tables.get("posthoc_other_criteria")), encoding="utf-8")
    return tables


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--set", default="test", choices=["dev", "test", "constructed"])
    parser.add_argument("--data-dir", type=Path, default=None, help="default: data/<set>")
    parser.add_argument("--outdir", type=Path, default=None, help="default: results/<set>/<model>/prompts-<version>")
    parser.add_argument("--model", default=None)
    parser.add_argument("--prompt-version", default=None, help="default: the current prompts")
    args = parser.parse_args()
    data_dir = args.data_dir or ROOT / "data" / args.set
    models = load(data_dir)["models"]
    model = args.model or (models[0] if models else "")
    version = args.prompt_version or agents.PROMPT_VERSION
    outdir = args.outdir or ROOT / "results" / args.set / slug(model) / f"prompts-{version}"
    tables = write(data_dir, outdir, model, version, args.set)
    print(tables["posthoc_where"].to_string(index=False))
    if "posthoc_own_checker" in tables:
        print()
        print(tables["posthoc_own_checker"].to_string(index=False))
        print()
        print(tables["posthoc_other_criteria"].drop(columns=["Text"]).to_string(index=False))
    print(f"\nWritten to {outdir}: " + ", ".join(FILES))


if __name__ == "__main__":
    main()
