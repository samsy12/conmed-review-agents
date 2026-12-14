"""Score a case set: every system on the same cases, with the analysis fixed in docs/analysis_plan.md.

    python -m conmed.evaluate --set dev
    python -m conmed.evaluate --set test
    python -m conmed.evaluate --set constructed
    python -m conmed.evaluate --data-dir dryrun/data --outdir dryrun/results
    python -m conmed.evaluate --rescore        # redo every committed result from the stored reviews

Writes tables, figures, report.md and the prompts to results/<set>/<model>/prompts-<version>/, so the results of
earlier prompts stay beside the current ones. Nothing here calls a model, so it can be rerun freely.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from . import agents, constructed
from .audit import state as key_check, status_line
from .cases import KINDS
from .knowledge import catalog
from .rules import decide
from .run import latest_ok, rules_for, trial_inputs
from .stats import (INK, INK_2, SERIES, cluster_bootstrap_difference, cluster_bootstrap_rate, holm, mcnemar_exact, md_table,
                    style_axes)
from .tools import ALL_TOOLS, Toolbox
from .utils import load_jsonl
from .verify import alert_problems

ROOT = Path(__file__).parent.parent
UNCHECKED = "team_unchecked"   # the team's answer before any code check, scored as a system of its own
LABELS = {"single_no_tools": "One agent, no tools", "single_tools": "One agent with tools", "team": "Team",
          UNCHECKED: "Team without the code checks"}
DESCRIPTIONS = {
    "single_no_tools": "one agent reads the criteria and the list and answers from what the model knows.",
    "single_tools": "the same agent with four lookup tools: a medication finder, drug facts (classes and FDA's "
                    "interaction table), a prednisone-equivalent converter and a date counter.",
    "team": "a rule reader picks out the criteria that restrict medications; a medication agent identifies every "
            "product with the lookup tool; one checker per rule, in parallel, applies that rule with the reference tools; "
            "code checks each alert (its quote, its lookup, its arithmetic) and each referral to a person (its basis), "
            "inside the checker and again on the merged answer.",
}
KIND_NAMES = {"prohibited": "Prohibited medication", "discretion": "Left to sponsor or investigator",
              "missing": "A needed fact is missing", "near_miss": "Near miss (allowed)", "clean": "Nothing planted"}
DECISIONS = {"violation": "a prohibited medication", "needs_review": "a medication that needs a person", "clear": "nothing restricted"}
CHECKS = {"quote": "Quote is not the criterion's words", "lookup": "Drug not looked up, and not named by the criterion",
          "table": "FDA's table does not list the drug that way", "route": "Quote says systemic; product is not",
          "numbers": "Stated number differs from the computed one"}
# What a person is sent under each policy, from a line's status and stated risk (docs/analysis_plan.md). Fixed in advance.
POLICIES = [
    ("As answered", None),
    ("Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8", ("doubt", 0.2, 0.8)),
    ("Also to a person: ok at risk 0.1 or more, prohibited at risk under 0.9", ("doubt", 0.1, 0.9)),
    ("By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person", ("bands", 0.2, 0.8)),
]
# The comparisons fixed before any model was run (docs/analysis_plan.md): (system, compared with, question).
COMPARISONS = [
    ("single_tools", "single_no_tools", "Do lookup tools help one agent?"),
    ("team", "single_tools", "Does the team beat one agent that has the same tools?"),
]


def slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-") or "model"


def family(label: str) -> str:
    text = label.lower()
    if "cyp" in text:
        return "CYP3A, P-gp, BCRP"
    if "vaccine" in text:
        return "Vaccines"
    if "steroid" in text or "immunosuppress" in text or "glucocorticoid" in text:
        return "Steroids, immunosuppressants"
    if "coag" in text or "warfarin" in text or "antiplatelet" in text:
        return "Anticoagulants, antiplatelets"
    if "g-csf" in text or "erythropoietin" in text:
        return "Blood growth factors"
    return "Other (herbal, probiotic, antibiotic, antiviral)"


def load(data_dir: Path) -> dict[str, Any]:
    cases = load_jsonl(data_dir / "cases.jsonl")
    reviews = load_jsonl(data_dir / "reviews.jsonl")
    models = sorted({r.get("model", "") for r in reviews if r.get("status") == "ok"})
    return {"cases": cases, "reviews": reviews, "models": models}


def _truth(med: dict[str, Any], given: dict[str, Any] | None) -> dict[str, bool]:
    """How the medication agent's facts for one line compare with the case. Ingredient names are compared as the
    reference writes them, so that a salt name ("metoprolol succinate") is not counted as a wrong ingredient."""
    if given is None:
        return {"listed": False}
    out = {"listed": True, "ingredients": sorted(catalog().canonical(given["ingredients"])) == sorted(med["ingredients"])}
    out["systemic"] = given["systemic"] == (med["route"] in ("oral", "intravenous", "subcutaneous", "intramuscular"))
    if med["daily_dose"] is not None:
        out["dose"] = given["daily_dose_mg"] is not None and abs(given["daily_dose_mg"] - med["daily_dose"]) < 0.01
    if med["last"] is not None:
        out["last_date"] = given["last_dose_date"] == med["last"]
    return out


def _receipts(review: dict[str, Any], case: dict[str, Any]) -> list[dict[str, Any]]:
    """A review's lookups with their results. Reviews of round 1 stored the calls only; the tools read a fixed
    reference, so calling them again gives the results."""
    stored = (review.get("detail") or {}).get("receipts") or []
    if all("result" in r for r in stored):
        return stored
    box = Toolbox(ALL_TOOLS, case["reference_date"], owner="replay")
    return [{**r, "result": box.call(r["tool"], r.get("args") or {})} for r in stored]


def _traced(review: dict[str, Any], case: dict[str, Any], criteria: dict[str, Any]) -> list[dict[str, bool]]:
    """For every alert in a system's final answer: can code trace it? The same three checks for every system: the
    quote is the criterion's words; the drug on that line was looked up in the reference during the review, or the
    criterion names it; and FDA's table, as looked up, lists the drug the way the quoted words say."""
    receipts, out = None, []
    for entry in review["medications"]:
        if entry["status"] != "prohibited":
            continue
        receipts = _receipts(review, case) if receipts is None else receipts
        criterion = criteria.get(entry.get("criterion", ""))
        med = {"ingredients": case["medications"][entry["line"] - 1]["ingredients"]}
        failed = {check for check, _ in alert_problems({"evidence": entry.get("evidence", "")}, criterion.text if criterion else None,
                                                       med, receipts, case["reference_date"])}
        out.append({"quote": "quote" not in failed, "lookup": "lookup" not in failed, "table": "table" not in failed,
                    "all": not failed, "right_alert": case["expected"][entry["line"] - 1]["status"] == "prohibited"})
    return out


def build(data: dict[str, Any], model: str, prompt_version: str | None = None) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """(one row per case and system, for cases every system reviewed; one row per medication line; the systems).
    Only reviews made on the lists as they are now, with the given prompts (default: the current ones), count."""
    done = latest_ok(data["reviews"], model, data["cases"], prompt_version or agents.PROMPT_VERSION)
    systems = [s for s in agents.SYSTEMS if any(key[1] == s for key in done)]
    set_name = data["cases"][0]["set"] if data["cases"] else ""
    curated = rules_for(set_name)
    labels = {r["rule_id"]: r["label"] for t in curated.values() for r in t["rules"]}
    inputs = trial_inputs(set_name)
    cat = catalog()
    rows, lines = [], []
    for case in data["cases"]:
        reviews = {s: done.get((case["case_id"], s)) for s in systems}
        if any(r is None for r in reviews.values()):
            continue  # compare systems on the same cases only
        variants = dict(reviews)
        if reviews.get("team"):   # the team's answer before any code check, as a system of its own
            detail = reviews["team"]["detail"]
            first = detail.get("unchecked") or detail.get("first_pass") or reviews["team"]["medications"]
            variants[UNCHECKED] = {**reviews["team"], "medications": first, "decision": decide([m["status"] for m in first])}
        target, expected = case["target_line"], {e["line"]: e for e in case["expected"]}
        criteria = inputs[case["nct_id"]][1].by_id() if case["nct_id"] in inputs else {}
        for system, review in variants.items():
            got = {m["line"]: m for m in review["medications"]}
            flagged = [line for line, m in got.items() if m["status"] != "ok"]
            decoy = case.get("decoy_line", 0)   # a fact marked "not recorded" that no rule needs (0: none on this list)
            detail = review.get("detail") or {}
            if system in ("team", UNCHECKED):   # the hand-off inside the team: the medication agent's facts
                sent_back = (detail.get("medication_agent") or {}).get("sent_back", 0)
                incomplete = len(detail.get("medications", [])) < len(case["medications"])
            else:
                sent_back = detail.get("sent_back", 0)
                incomplete = any(not m.get("listed", True) for m in review["medications"])
            row = {
                "case_id": case["case_id"], "nct_id": case["nct_id"], "kind": case["kind"], "sub_kind": case["sub_kind"],
                "rule_id": case["rule_id"], "family": family(labels[case["rule_id"]]) if case["rule_id"] else "",
                "system": system, "expected": case["decision"], "decision": review["decision"],
                "right": review["decision"] == case["decision"],
                "all_lines_right": all(got.get(line, {}).get("status", "ok") == e["status"] for line, e in expected.items()),
                "decoy": "yes" if decoy else "no", "decoy_ok": bool(decoy) and got.get(decoy, {}).get("status", "ok") == "ok",
                "sent_back": int(bool(sent_back)), "incomplete": incomplete,
                "unsafe_clear": case["decision"] != "clear" and review["decision"] == "clear",
                "wrong_exclusion": case["decision"] != "violation" and review["decision"] == "violation",
                "needless_review": case["decision"] == "clear" and review["decision"] == "needs_review",
                "target_flagged": bool(target) and target in flagged,
                "right_criterion": bool(target) and got.get(target, {}).get("criterion", "") == expected.get(target, {}).get("criterion", "?"),
                "extra_flags": len([line for line in flagged if line != target]),
                "calls": review.get("calls", 0), "lookups": review.get("lookups", 0),
                "tokens": (review.get("usage") or {}).get("total_tokens", 0), "seconds": review.get("seconds", 0.0),
                "alerts": _traced(review, case, criteria) if system != UNCHECKED else [],
            }
            if system == "team":
                detail = review["detail"]
                selected = [r["criterion"] for r in detail.get("rules", [])]
                rule_criteria = {r["criterion"] for r in curated.get(case["nct_id"], {}).get("rules", [])}
                facts = {m["line"]: m for m in detail.get("medications", [])}
                truth = _truth(case["medications"][target - 1], facts.get(target)) if target else {}
                first = {m["line"]: m for m in variants[UNCHECKED]["medications"]}
                checkers = detail.get("checkers")
                row.update({
                    "rules_selected": len(selected), "rule_found": bool(case["criterion"]) and case["criterion"] in selected,
                    "rules_curated": len([c for c in selected if c in rule_criteria]),
                    "rules_dismissed": sum(not c["applies"] for c in checkers) if checkers is not None else None,
                    "target_facts_right": all(truth.values()) if truth else None, "target_facts": truth,
                    "expected_target": expected[target]["status"] if target else "",
                    "first_pass_target": first.get(target, {}).get("status", "") if target else "",
                    "final_target": got.get(target, {}).get("status", "") if target else "",
                    "verifier_checks": [{"failed": c.get("failed", []), "right_alert": expected[c["line"]]["status"] == "prohibited"}
                                        for c in detail.get("verifier", [])],
                    "returned": [{**r, "truth": expected[r["line"]]["status"]} for c in checkers or [] for r in c["returned"]],
                    "guarded": checkers is not None,
                    "lines_identified": sum(sorted(cat.canonical(facts.get(m["line"], {}).get("ingredients", []))) == sorted(m["ingredients"])
                                            for m in case["medications"]), "n_lines": len(case["medications"]),
                })
            rows.append(row)
            if system != UNCHECKED:
                for med in case["medications"]:
                    truth_status = expected[med["line"]]["status"]
                    lines.append({"case_id": case["case_id"], "nct_id": case["nct_id"], "system": system, "line": med["line"],
                                  "text": med["text"], "planted": med["line"] == target,
                                  "truth": truth_status, "status": got.get(med["line"], {}).get("status", "ok"),
                                  "risk": got.get(med["line"], {}).get("risk", agents.DEFAULT_RISK["ok"]),
                                  "risk_given": bool(got.get(med["line"], {}).get("risk_given"))})
    return pd.DataFrame(rows), pd.DataFrame(lines), systems


def _ci(values: pd.Series, clusters: pd.Series) -> str:
    rate, low, high = cluster_bootstrap_rate([float(v) for v in values], list(clusters))
    return f"{100 * rate:.0f}% ({100 * low:.0f} to {100 * high:.0f})"


def summary_table(table: pd.DataFrame, systems: list[str]) -> pd.DataFrame:
    rows = []
    for system in systems:
        part = table[table["system"] == system]
        restricted, not_violation = part[part["expected"] != "clear"], part[part["expected"] != "violation"]
        rows.append({
            "System": LABELS[system], "Cases": len(part), "Right decision (95% CI)": _ci(part["right"], part["nct_id"]),
            "Every line right": f"{int(part['all_lines_right'].sum())} of {len(part)}",
            "Unsafe clears": f"{int(restricted['unsafe_clear'].sum())} of {len(restricted)}",
            "Wrong exclusions": f"{int(not_violation['wrong_exclusion'].sum())} of {len(not_violation)}",
            "Other medications flagged per case": f"{part['extra_flags'].mean():.2f}",
            "Model calls per case": f"{part['calls'].mean():.1f}", "Lookups per case": f"{part['lookups'].mean():.1f}",
            "Tokens per case": f"{part['tokens'].mean():,.0f}", "Seconds per case, median": f"{part['seconds'].median():.1f}",
        })
    return pd.DataFrame(rows)


def decisions_table(table: pd.DataFrame, systems: list[str]) -> pd.DataFrame:
    """Every decision against the answer key: one row per system and kind of participant."""
    rows = []
    for system in systems:
        part = table[table["system"] == system]
        for expected, name in DECISIONS.items():
            sub = part[part["expected"] == expected]
            if len(sub):
                rows.append({"System": LABELS[system], "The list has": name, "Cases": len(sub),
                             **{f"Called {d.replace('_', ' ')}": int((sub["decision"] == d).sum()) for d in DECISIONS}})
    return pd.DataFrame(rows)


def by_group(table: pd.DataFrame, systems: list[str], column: str, names: dict[str, str] | None = None, order: list[str] | None = None
             ) -> pd.DataFrame:
    rows = []
    groups = [g for g in (order or sorted(table[column].unique())) if g and (table[column] == g).any()]
    for group in groups:
        part = table[table[column] == group]
        row: dict[str, Any] = {column.replace("_", " ").capitalize(): (names or {}).get(group, group),
                               "Cases": part["case_id"].nunique()}
        for system in systems:
            s = part[part["system"] == system]
            row[LABELS[system]] = f"{int(s['right'].sum())} of {len(s)} ({100 * s['right'].mean():.0f}%)"
        rows.append(row)
    return pd.DataFrame(rows)


def decoy_table(table: pd.DataFrame, systems: list[str]) -> pd.DataFrame:
    """The lists in which an everyday medication has a fact marked "not recorded" that no rule needs: is the list
    still decided right, and is that line left alone?"""
    part = table[table["decoy"] == "yes"]
    if part.empty:
        return pd.DataFrame()
    rows = []
    for system in systems:
        s = part[part["system"] == system]
        rows.append({"System": LABELS[system], "Lists with such a line": len(s),
                     "Right decision": f"{int(s['right'].sum())} of {len(s)}", "The line itself called ok": f"{int(s['decoy_ok'].sum())} of {len(s)}"})
    return pd.DataFrame(rows)


def handoff_table(table: pd.DataFrame, systems: list[str]) -> pd.DataFrame:
    """Answers that must have one entry per line of the list: how many left lines out and went back once, and how
    many were still incomplete in the end."""
    names = {"single_no_tools": "One agent, no tools: its review", "single_tools": "One agent with tools: its review",
             "team": "Team: the medication agent's facts"}
    rows = []
    for system in systems:
        s = table[table["system"] == system]
        rows.append({"Answer": names[system], "Answers": len(s), "Sent back once for lines left out": int(s["sent_back"].sum()),
                     "Still incomplete in the end": int(s["incomplete"].sum())})
    return pd.DataFrame(rows)


def comparisons(table: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for a, b, question in COMPARISONS:
        left, right = table[table["system"] == a].set_index("case_id"), table[table["system"] == b].set_index("case_id")
        if left.empty or right.empty:
            continue
        right = right.loc[left.index]
        only_a = int((left["right"] & ~right["right"]).sum())
        only_b = int((~left["right"] & right["right"]).sum())
        diff, low, high = cluster_bootstrap_difference([float(v) for v in left["right"]], [float(v) for v in right["right"]],
                                                       list(left["nct_id"]))
        rows.append({"Comparison": f"{LABELS[a]} vs {LABELS[b]}", "Question": question,
                     "Difference in right decisions (95% CI)": f"{100 * diff:+.0f} points ({100 * low:+.0f} to {100 * high:+.0f})",
                     "Only the first right": only_a, "Only the second right": only_b, "p": mcnemar_exact(only_a, only_b)})
    out = pd.DataFrame(rows)
    if len(out):
        out["p, Holm-adjusted"] = [f"{p:.3f}" if p >= 0.001 else "<0.001" for p in holm(list(out["p"]))]
        out["p"] = [f"{p:.3f}" if p >= 0.001 else "<0.001" for p in out["p"]]
    return out


def team_table(table: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(what each agent of the team got right; where the team's wrong decisions came from)."""
    team = table[table["system"] == "team"]
    if team.empty:
        return pd.DataFrame(), pd.DataFrame()
    planted = team[team["rule_id"] != ""]
    facts = [f for f in planted["target_facts"] if f]
    def share(key: str) -> str:
        values = [f[key] for f in facts if key in f]
        return f"{sum(values)} of {len(values)}" if values else "n/a"
    picked = int(team["rules_selected"].sum())
    agents_rows = [
        {"Agent": "Rule reader", "Measure": "Found the criterion under test", "Result": f"{int(planted['rule_found'].sum())} of {len(planted)}"},
        {"Agent": "Rule reader", "Measure": "Criteria picked per case, mean", "Result": f"{team['rules_selected'].mean():.1f}"},
        {"Agent": "Rule reader", "Measure": "Picked criteria that are rules of the answer key", "Result": f"{int(team['rules_curated'].sum())} of {picked}"},
    ]
    if team["guarded"].any():
        agents_rows.append({"Agent": "Checkers", "Measure": "Picked criteria that their checker called not a medication rule",
                            "Result": f"{int(team['rules_dismissed'].sum())} of {picked}"})
    agents_rows += [
        {"Agent": "Medication agent", "Measure": "Lines with the right ingredients", "Result": f"{int(team['lines_identified'].sum())} of {int(team['n_lines'].sum())}"},
        {"Agent": "Medication agent", "Measure": "Planted medication: systemic or not", "Result": share("systemic")},
        {"Agent": "Medication agent", "Measure": "Planted medication: daily dose", "Result": share("dose")},
        {"Agent": "Medication agent", "Measure": "Planted medication: date of last dose", "Result": share("last_date")},
        {"Agent": "Checkers", "Measure": "Planted medication graded right in their first answers",
         "Result": f"{int((planted['first_pass_target'] == planted['expected_target']).sum())} of {len(planted)}"},
        {"Agent": "Checkers and code checks", "Measure": "Planted medication graded right in the final answer",
         "Result": f"{int((planted['final_target'] == planted['expected_target']).sum())} of {len(planted)}"},
    ]
    sources: dict[str, int] = {}
    for row in team[~team["right"]].to_dict("records"):
        sources[_blame(row)] = sources.get(_blame(row), 0) + 1
    wrong = pd.DataFrame([{"Where the wrong decision came from": k, "Cases": v} for k, v in sorted(sources.items(), key=lambda x: -x[1])])
    return pd.DataFrame(agents_rows), wrong


def _blame(row: dict[str, Any]) -> str:
    """The first step of the team that went wrong in a case it decided wrongly."""
    if not row["rule_id"]:
        return "Checkers: flagged a medication on a list with nothing planted"
    wanted, first, final = row["expected_target"], row["first_pass_target"], row["final_target"]
    if wanted == "ok":   # a near miss
        if final == "ok":
            return "Checkers: flagged another medication on the list"
        if row["target_facts_right"] is False:
            return "Medication agent: a wrong fact about the planted medication"
        return "Checkers: flagged the near miss"
    if not row["rule_found"]:
        return "Rule reader: did not pick the criterion"
    if row["target_facts_right"] is False:
        return "Medication agent: a wrong fact about the planted medication"
    if first == wanted:
        return "Code checks: sent a right alert to a person" if final != first else "Checkers: flagged another medication on the list"
    return "Checkers: missed or mis-graded the planted medication"


def verifier_table(table: pd.DataFrame) -> pd.DataFrame:
    """What the code checks did with the checkers' alerts. They can only send an alert to a person, so they are judged
    by what they stopped: wrong alerts (repaired) against right ones (the cost: a person looks at a true violation).
    With the guardrail, an alert that fails is first sent back to its checker; the table follows it from there."""
    team = table[table["system"] == "team"]
    checks = [c for row in team["verifier_checks"] for c in row] if len(team) else []
    back = [r for row in team["returned"] for r in row if r["was"] == "prohibited"] if len(team) else []
    if not checks and not back:
        return pd.DataFrame()

    def row(name: str, chosen: list[dict[str, Any]]) -> dict[str, Any]:
        wrong = sum(1 for c in chosen if not c["right_alert"])
        return {"": name, "Alerts": len(chosen), "Wrong alerts (the medication is not prohibited)": wrong,
                "Right alerts": len(chosen) - wrong}

    rows = []
    if len(team) and team["guarded"].any():
        back = [{**r, "right_alert": r["truth"] == "prohibited"} for r in back]
        rows += [row("Sent back to its checker by the guardrail", back),
                 row("- corrected by the checker: the alert stands", [r for r in back if r["now"] == "prohibited" and not r["still_failing"]]),
                 row("- taken back by the checker: sent to a person", [r for r in back if r["now"] == "withdrawn"]),
                 row("- not corrected: left to the gate", [r for r in back if r["now"] == "prohibited" and r["still_failing"]])]
    stopped = [c for c in checks if c["failed"]]
    rows += [row("Checked by the gate on the merged answer", checks), row("- passed every check", [c for c in checks if not c["failed"]]),
             row("- sent to a person", stopped)]
    rows += [row(f"  - {text}", [c for c in stopped if key in c["failed"]]) for key, text in CHECKS.items()]
    return pd.DataFrame(rows)


def escalations_table(table: pd.DataFrame) -> pd.DataFrame:
    """What became of the needs_review findings that named no basis and were sent back to their checker."""
    team = table[table["system"] == "team"]
    back = [r for row in team["returned"] for r in row if r["was"] == "needs_review"] if len(team) else []
    if not back:
        return pd.DataFrame()

    def row(name: str, chosen: list[dict[str, Any]]) -> dict[str, Any]:
        return {"": name, "Findings": len(chosen), **{f"Answer key: {label}": sum(1 for r in chosen if r["truth"] == status)
                                                      for status, label in (("ok", "ok"), ("needs_review", "needs a person"), ("prohibited", "prohibited"))}}

    return pd.DataFrame([
        row("Sent back to its checker: needs review with no basis", back),
        row("- then decided ok", [r for r in back if r["now"] == "ok"]),
        row("- then decided prohibited", [r for r in back if r["now"] in ("prohibited", "withdrawn")]),
        row("- then given a basis", [r for r in back if r["now"] == "needs_review" and not r["still_failing"]]),
        row("- kept without a basis (still goes to a person)", [r for r in back if r["now"] == "needs_review" and r["still_failing"]])])


def traced_table(table: pd.DataFrame, systems: list[str]) -> pd.DataFrame:
    """For every system, how many of its alerts code can trace. The team's gate lets through only alerts that pass its
    own checks, so its last column is full by construction; the other systems show what an agent does unasked."""
    rows = []
    for system in systems:
        alerts = [a for row in table[table["system"] == system]["alerts"] for a in row]
        n = len(alerts)
        count = lambda key: f"{sum(a[key] for a in alerts)} of {n}"   # noqa: E731
        rows.append({"System": LABELS[system], "Alerts in the final answer": n, "Right alerts": count("right_alert"),
                     "Quote is the criterion's words": count("quote"), "Drug looked up, or named by the criterion": count("lookup"),
                     "Traced in full": count("all")})
    return pd.DataFrame(rows)


def disputed_tables(table: pd.DataFrame, lines: pd.DataFrame, systems: list[str], labels: dict[str, str] | None = None
                    ) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Where every system gives the same answer and the answer key gives another: (the lists; the medication lines;
    right decisions with those lists left out). Such a place is a mistake in the answer key or in the way the case
    was built, or a mistake that every system makes. The tables cannot tell which; they say where to look first. The
    third table is what each system would score if every such list were a mistake in the key: a bound, not a
    corrected result."""
    empty = pd.DataFrame()
    core = table[table["system"].isin(systems)] if len(table) else table
    if len(systems) < 2 or core.empty:
        return empty, empty, empty
    labels = labels or {}
    facts = core.drop_duplicates("case_id").set_index("case_id")
    decisions = core.pivot(index="case_id", columns="system", values="decision")
    agreed = decisions[decisions.nunique(axis=1) == 1].iloc[:, 0]
    ids = [case_id for case_id, decision in agreed.items() if decision != facts.loc[case_id, "expected"]]
    lists = pd.DataFrame([{
        "Case": case_id, "Rule under test": f"{facts.loc[case_id, 'rule_id']}: {labels.get(facts.loc[case_id, 'rule_id'], '')}"
        if facts.loc[case_id, "rule_id"] else "none",
        "Kind of case": KIND_NAMES[facts.loc[case_id, "kind"]], "Answer key": facts.loc[case_id, "expected"].replace("_", " "),
        "Every system": agreed[case_id].replace("_", " ")} for case_id in ids])
    part = lines[lines["system"].isin(systems)]
    statuses = part.pivot(index=["case_id", "line"], columns="system", values="status")
    same = statuses[statuses.nunique(axis=1) == 1].iloc[:, 0]
    first = part.drop_duplicates(["case_id", "line"]).set_index(["case_id", "line"])
    meds = pd.DataFrame([{
        "Case": key[0], "Line": key[1], "Medication": first.loc[key, "text"], "Planted": "yes" if first.loc[key, "planted"] else "no",
        "Answer key": first.loc[key, "truth"].replace("_", " "), "Every system": status.replace("_", " ")}
        for key, status in same.items() if status != first.loc[key, "truth"]])
    rows = []
    for system in systems:
        every = core[core["system"] == system]
        kept = every[~every["case_id"].isin(ids)]
        share = lambda part: f"{int(part['right'].sum())} of {len(part)} ({100 * part['right'].mean():.0f}%)" if len(part) else "none left"   # noqa: E731
        rows.append({"System": LABELS[system], "Right decisions, every list": share(every), "With those lists left out": share(kept)})
    return lists, meds, pd.DataFrame(rows)


def apply_policy(status: str, risk: float, policy: tuple[str, float, float] | None) -> str:
    if policy is None:
        return status
    kind, low, high = policy
    if kind == "doubt":
        return "needs_review" if (status == "ok" and risk >= low) or (status == "prohibited" and risk < high) else status
    return "ok" if risk < low else ("prohibited" if risk >= high else "needs_review")


def policy_table(table: pd.DataFrame, lines: pd.DataFrame, systems: list[str]) -> pd.DataFrame:
    """The participant-level result of each way of using the stated risk to decide what a person looks at."""
    rows = []
    expected = table.drop_duplicates("case_id").set_index("case_id")["expected"]
    for system in systems:
        part = lines[lines["system"] == system]
        if part.empty:
            continue
        for name, policy in POLICIES:
            statuses = [apply_policy(s, r, policy) for s, r in zip(part["status"], part["risk"])]
            decisions = pd.Series(statuses, index=part.index).groupby(part["case_id"]).agg(lambda group: decide(list(group)))
            truth = expected.loc[decisions.index]
            restricted, not_violation = truth != "clear", truth != "violation"
            rows.append({"System": LABELS[system], "What goes to a person": name,
                         "Right decisions": f"{int((decisions == truth).sum())} of {len(truth)} ({100 * (decisions == truth).mean():.0f}%)",
                         "Unsafe clears": f"{int(((decisions == 'clear') & restricted).sum())} of {int(restricted.sum())}",
                         "Wrong exclusions": f"{int(((decisions == 'violation') & not_violation).sum())} of {int(not_violation.sum())}",
                         "Lists sent to a person": f"{int((decisions == 'needs_review').sum())} of {len(truth)}"})
    return pd.DataFrame(rows)


# --- probabilities -----------------------------------------------------------------------------------------------------

def _ece(risk: list[float], truth: list[int], bins: int = 10) -> float:
    total, n = 0.0, len(risk)
    for b in range(bins):
        low, high = b / bins, (b + 1) / bins
        inside = [i for i, r in enumerate(risk) if (low <= r < high) or (b == bins - 1 and r == 1.0)]
        if inside:
            total += len(inside) / n * abs(sum(risk[i] for i in inside) / len(inside) - sum(truth[i] for i in inside) / len(inside))
    return total


def _auc(risk: list[float], truth: list[int]) -> float:
    positives, negatives = [r for r, t in zip(risk, truth) if t], [r for r, t in zip(risk, truth) if not t]
    if not positives or not negatives:
        return float("nan")
    wins = sum((p > q) + 0.5 * (p == q) for p in positives for q in negatives)
    return wins / (len(positives) * len(negatives))


def fit_calibrator(lines: pd.DataFrame):
    """Isotonic regression from stated risk to observed frequency, one per system, fitted on a set's medication lines."""
    from sklearn.isotonic import IsotonicRegression

    out = {}
    usable = lines[lines["truth"].isin(["ok", "prohibited"])]
    for system, part in usable.groupby("system"):
        if part["truth"].nunique() == 2:
            out[system] = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(
                list(part["risk"]), [int(t == "prohibited") for t in part["truth"]])
    return out


def probability_table(lines: pd.DataFrame, systems: list[str], calibrators: dict[str, Any] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(how good the stated risks are; what sending medications above a risk threshold to a person would do).

    A medication counts as 1 if the answer key says prohibited and 0 if it says ok; lines whose right answer is
    needs_review are left out, because their risk has no right value."""
    usable = lines[lines["truth"].isin(["ok", "prohibited"])]
    quality, workload = [], []
    for system in systems:
        part = usable[usable["system"] == system]
        if part.empty:
            continue
        truth = [int(t == "prohibited") for t in part["truth"]]
        versions = [("as stated", list(part["risk"]))]
        if calibrators and system in calibrators:
            versions.append(("recalibrated on the development set", [float(v) for v in calibrators[system].predict(list(part["risk"]))]))
        for name, risk in versions:
            quality.append({"System": LABELS[system], "Risk": name, "Medications": len(part), "Prohibited": sum(truth),
                            "Brier score": f"{sum((r - t) ** 2 for r, t in zip(risk, truth)) / len(truth):.3f}",
                            "Calibration error (ECE)": f"{_ece(risk, truth):.3f}", "AUROC": f"{_auc(risk, truth):.3f}",
                            "Risks given by the model": f"{100 * part['risk_given'].mean():.0f}%"})
        risk = versions[-1][1]
        for threshold in (0.05, 0.2, 0.5):
            sent = [r >= threshold for r in risk]
            caught = sum(s and t for s, t in zip(sent, truth))
            workload.append({"System": LABELS[system], "Risk used": versions[-1][0], "Send to a person at risk of": f"{threshold:g} or more",
                             "Medications sent": f"{sum(sent)} of {len(sent)} ({100 * sum(sent) / len(sent):.0f}%)",
                             "Prohibited medications caught": f"{caught} of {sum(truth)}"})
    return pd.DataFrame(quality), pd.DataFrame(workload)


# --- figures -----------------------------------------------------------------------------------------------------------

def figures(table: pd.DataFrame, lines: pd.DataFrame, systems: list[str], outdir: Path, model: str, set_name: str) -> list[str]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    shown = [s for s in systems]
    rates = [cluster_bootstrap_rate([float(v) for v in table[table["system"] == s]["right"]], list(table[table["system"] == s]["nct_id"])) for s in shown]
    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=200)
    xs = range(len(shown))
    ax.bar(xs, [100 * r[0] for r in rates], width=0.56, color=SERIES, zorder=2)
    ax.errorbar(xs, [100 * r[0] for r in rates], yerr=[[max(0.0, 100 * (r[0] - r[1])) for r in rates], [max(0.0, 100 * (r[2] - r[0])) for r in rates]],
                fmt="none", ecolor=INK, elinewidth=1, capsize=3, zorder=3)
    for x, r in zip(xs, rates):
        ax.text(x, min(100 * r[2] + 3, 104), f"{100 * r[0]:.0f}%", ha="center", va="bottom", fontsize=10, color=INK)
    ax.set_xticks(list(xs))
    ax.set_xticklabels([LABELS[s] for s in shown], fontsize=9, color=INK)
    ax.set_ylim(0, 112)
    ax.set_yticks([0, 25, 50, 75, 100])
    n_cases, n_trials = table["case_id"].nunique(), table["nct_id"].nunique()
    style_axes(ax, "Right decisions (%)", f"Right decision for the participant, {set_name} set, {model}")
    ax.text(0, -0.2, f"{n_cases} cases from {n_trials} trials; bars show 95% intervals from resampling trials.", transform=ax.transAxes, fontsize=8, color=INK_2)
    fig.tight_layout()
    fig.savefig(outdir / "right_decisions.png")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(6.4, 3.6), dpi=200)
    for s, r in zip(shown, rates):
        calls = table[table["system"] == s]["calls"].mean()
        ax.scatter([calls], [100 * r[0]], s=46, color=SERIES, zorder=3)
        ax.annotate(LABELS[s], (calls, 100 * r[0]), textcoords="offset points", xytext=(8, -3), fontsize=9, color=INK)
    ax.set_xlabel("Model calls per case", color=INK_2, fontsize=9)
    ax.set_xlim(0, max(table[table["system"].isin(shown)].groupby("system")["calls"].mean()) * 1.45 + 1)
    low = min(100 * r[0] for r in rates)
    ax.set_ylim(max(0, low - 15), 103)
    style_axes(ax, "Right decisions (%)", f"Cost and accuracy, {set_name} set, {model}")
    fig.tight_layout()
    fig.savefig(outdir / "cost_accuracy.png")
    plt.close(fig)

    usable = lines[lines["truth"].isin(["ok", "prohibited"])]
    fig, axes = plt.subplots(1, len(shown), figsize=(3.1 * len(shown), 3.3), dpi=200, sharey=True)
    for ax, s in zip([axes] if len(shown) == 1 else list(axes), shown):
        part = usable[usable["system"] == s]
        ax.plot([0, 1], [0, 1], color="#bdbdbd", linewidth=1, zorder=1)
        edges = [0, 0.05, 0.2, 0.4, 0.6, 0.8, 1.0001]
        for low_edge, high_edge in zip(edges, edges[1:]):
            inside = part[(part["risk"] >= low_edge) & (part["risk"] < high_edge)]
            if len(inside):
                ax.scatter([inside["risk"].mean()], [(inside["truth"] == "prohibited").mean()], s=12 + 2.2 * len(inside) ** 0.5 * 4,
                           color=SERIES, zorder=3, edgecolor="white", linewidth=1)
        ax.set_xlim(-0.03, 1.03)
        ax.set_ylim(-0.03, 1.03)
        ax.set_xlabel("Stated risk", color=INK_2, fontsize=9)
        style_axes(ax, "Share actually prohibited" if s == shown[0] else "", LABELS[s])
    fig.suptitle(f"Are the stated risks right? {set_name} set, {model}", fontsize=10, color=INK, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(outdir / "calibration.png")
    plt.close(fig)
    return ["right_decisions.png", "cost_accuracy.png", "calibration.png"]


# --- report ----------------------------------------------------------------------------------------------------------

VERIFIER_ONLY = ("a rule reader picks out the criteria that restrict medications; a medication agent identifies every "
                 "product with the lookup tool; one checker per rule, in parallel, applies that rule with the reference tools; "
                 "code merges the findings; a verifier (code) sends to a person any alert whose quote, lookup or arithmetic "
                 "cannot be traced.")   # the team of round 1, before the checkers had a guardrail


def prompts_text() -> str:
    parts = [("One agent, no tools", agents.SINGLE_NO_TOOLS_PROMPT), ("One agent with tools", agents.SINGLE_TOOLS_PROMPT),
             ("Team: rule reader", agents.READER_PROMPT), ("Team: medication agent", agents.NORMALIZER_PROMPT),
             ("Team: checker (one per rule)", agents.CHECKER_PROMPT)]
    return "\n\n".join(f"{name}:\n\n```\n{text}\n```" for name, text in parts) + "\n"


def stored_prompts(outdir: Path, prompt_version: str) -> str:
    """The prompts these results were made with. They are written beside the results when the results are scored
    with the prompts still current, and read from there ever after, so that an old report never shows new prompts."""
    path = outdir / "prompts.md"
    if prompt_version == agents.PROMPT_VERSION:
        path.write_text(prompts_text(), encoding="utf-8")
    if path.exists():
        return path.read_text(encoding="utf-8")
    return f"The prompts of version {prompt_version} were not stored with these results.\n"


def write_report(outdir: Path, set_name: str, model: str, table: pd.DataFrame, tables: dict[str, pd.DataFrame], systems: list[str],
                 counts: dict[str, int], figure_files: list[str], recalibrated: bool, prompt_version: str) -> Path:
    dry = "scripted" in model
    banner = ("\n> **Dry run.** A scripted stand-in model reviewed these cases, with mistakes planted on purpose, to test the "
              "pipeline. The numbers below are not study results.\n" if dry else "")
    summ = tables["summary"]
    kinds = table.drop_duplicates("case_id")["kind"].value_counts()
    incomplete = (f"\n\n**Incomplete run.** Cases not in the tables because a review call failed for at least one system "
                  f"(systems are compared on the same cases only): {counts['cases'] - counts['compared']}." if counts["cases"] != counts["compared"] else "")
    made_up = set_name == constructed.SET
    purpose = {"dev": "This is the development set: prompts may be changed after reading these results, so the numbers "
                      "are optimistic.",
               "test": "This is the held-out test set: other trials than the development set, run once with the prompts "
                       "and code fixed beforehand.",
               constructed.SET: "This is the constructed set: made-up protocols whose medication rules were drawn first and "
                                "whose criteria were then written from the rules by code. It is run once, with the prompts "
                                "and code frozen for the test set."}.get(set_name, "")
    if made_up:
        rules_text = (f"{counts['rules']} medication rules in {counts['trials']} made-up protocols (`data/constructed/`). Each rule was "
                      "drawn from a small grammar (dose limits, time windows, drug classes, rows of FDA's table, named exceptions, "
                      "a medical monitor's approval) as clauses that code can apply. Code then wrote the criterion from the clauses, "
                      "one sentence for each clause (`conmed/constructed.py`; `docs/constructed_rules.md` shows every clause beside "
                      "its sentence). No medication fits two clauses of a rule with different outcomes, so each sentence can be read "
                      "alone. Every other criterion of a protocol is about age, laboratory values, pregnancy and the like and "
                      "restricts no medication. The systems never see the rule specs.")
        key_limit = ("The rules were written first and the criteria from them, so the answer key does not depend on a reading of "
                     "the criteria. It does depend on the drug reference, which was drafted with an AI assistant from public FDA "
                     "and CDC pages, for which products belong to a class. A pharmacist has not reviewed it.")
        scope_limit = ("The protocols are made up and far tidier than real ones: two medication rules in plain sentences, among "
                       "criteria that restrict no medication. A system that does well here has shown that it can apply a rule that "
                       "is written clearly, not that it can find and read one in a real protocol.")
    else:
        rules_text = (f"{counts['rules']} medication rules from {counts['trials']} recruiting urologic oncology trials on "
                      "ClinicalTrials.gov (`data/trials.jsonl`). Each criterion was written down as clauses that code can apply "
                      "(`data/rules/curated_rules.json`; `docs/rule_audit_records.md` shows every rule beside its criterion). Only "
                      "rules that can be read one way were used. The systems never see these specs.")
        key_limit = ("The answer key rests on rule specs and a drug reference that were drafted with an AI assistant from the "
                     f"criterion text and from public FDA and CDC pages. {status_line()} A pharmacist has not reviewed them.")
        scope_limit = "Only rules that read one way were used. Real protocols also have rules that need judgment."
    calibration_note = ("The second line for each system uses a recalibration fitted on the development set only "
                        "(isotonic regression) and applied here unchanged." if recalibrated else
                        "No recalibration is shown: it is fitted on the development set and applied to the test set.")
    team = table[table["system"] == "team"]
    guarded = bool(len(team) and team["guarded"].any())
    descriptions = {**DESCRIPTIONS, **({} if guarded else {"team": VERIFIER_ONLY})}
    unchecked = (f"\"{LABELS[UNCHECKED]}\" is the same run scored on the checkers' first answers, before any code check: "
                 "it shows what the checks changed." if "team" in systems else "")
    decoys = (f"\n\nLists in which an everyday medication has a fact marked \"not recorded\" that no rule needs. Sending that "
              f"line to a person is a mistake:\n\n{md_table(tables['decoys'])}" if len(tables["decoys"]) else "")
    escalations = (f"\n\nA referral to a person must name its basis: the criterion's own discretion, or a dose or date "
                   f"that the list marks as not recorded. What became of the referrals that named none:\n\n{md_table(tables['escalations'])}"
                   if len(tables["escalations"]) else "")
    drafted = ("The rule specs that decide every right answer were drafted by an AI assistant from the criterion texts, so "
               "\"right\" in this report means \"as that key says\". Table 13 shows where every system disagrees with the key.")
    key_note = {"complete": "", "none": f"\n\n**No person has checked the answer key.** {drafted}",
                "open": f"\n\n**A person's check of the answer key is not complete.** {status_line()} {drafted}"}[key_check()]
    if made_up:
        key_note = ("\n\n**The answer key of this set does not rest on a reading of the criteria.** Each criterion was written from "
                    "its rule, one sentence for each clause, so what a criterion means is the rule that decides the answer. Which "
                    "products belong to a drug class still comes from the drug reference.")
    lists, med_lines = tables["disputed_lists"], tables["disputed_lines"]
    n = len(systems)
    if len(lists):
        grouped = lists.groupby(["Rule under test", "Kind of case", "Answer key", "Every system"], sort=False).size().reset_index(name="Lists")
        those = "that list" if len(lists) == 1 else f"those {len(lists)} lists"
        disputed = (f"{md_table(grouped)}\n\nThe lists are named in `disputed_lists.csv`. Below are the right decisions with {those} "
                    "left out, which is what each system would score if every such list were a mistake in the key. That is a bound, "
                    "not a corrected result. The tests in Table 5 do not depend on these lists, because a list that every system "
                    f"gets wrong counts for neither side of a comparison.\n\n{md_table(tables['without_disputed'])}")
    else:
        disputed = "There is no such list." if n > 1 else "Not shown: it needs more than one system."
    if len(med_lines):
        planted = int((med_lines["Planted"] == "yes").sum())
        disputed += (f"\n\nBy medication, the lines that get the same grade from every system, against the key: {len(med_lines)} "
                     f"(`disputed_lines.csv`). The planted medication: {planted}. Another medication on the list: {len(med_lines) - planted}.")
    elif n > 1:
        disputed += " No medication line is graded the same way by every system against the key."
    text = f"""# Concomitant-medication review by agents: {set_name} set, {model}
{banner}
_Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d')} by `conmed/evaluate.py`, prompt version {prompt_version}. The
analysis follows `docs/analysis_plan.md`. The participants are made up and their medication lists were written by
code; no patient data was used. This is a research prototype and must not be used for patient care._

## Summary

{counts['compared']} cases from {table['nct_id'].nunique()} {'made-up protocols' if made_up else 'trials'} were reviewed by {len(systems)} systems. Right decisions:
{'; '.join(f"{row['System']} {row['Right decision (95% CI)']}" for _, row in summ.iterrows() if row['System'] != LABELS[UNCHECKED])}. {purpose}{key_note}

## Methods

**Task.** A coordinator screening someone for a trial must check the person's medications against the protocol: some
drugs are prohibited by name, some by class (for example strong CYP3A4 inhibitors), some above a dose (steroids
above 10 mg of prednisone a day), some within a time window (a live vaccine within 30 days). Each case gives a system
the trial's full eligibility criteria and one participant's medication list. The system returns, for every line of
the list, ok, prohibited or needs_review, with the criterion and a risk. One fixed rule then decides for the
participant: any prohibited medication means a violation; otherwise any needs_review sends the list to a person;
otherwise the list is clear.

**Rules.** {rules_text}

**Cases.** Made by code (`conmed/cases.py`), not by a model. Each list has four to seven everyday medications that no
rule of the trial restricts and at most one planted medication, written the way lists are written: brand names,
abbreviations, an occasional misspelling. The answer key is computed from the rule specs and a small drug reference
built from public FDA and CDC pages (`conmed/knowledge/catalog.json`). Kinds of case here:
{', '.join(f'{KIND_NAMES[k].lower()} {v}' for k, v in kinds.items())}.{incomplete}

**Systems**, all run with {model}:
{chr(10).join(f'- **{LABELS[s]}**: {descriptions[s]}' for s in systems)}

The lookup tools read the same drug reference as the answer key, so the comparison is about reading the criteria,
identifying the products, and knowing when and what to look up, not about who has the better drug database.
{unchecked}

**Analysis.** The primary outcome is a right decision for the participant. Two errors are counted apart because
they cost differently: an unsafe clear (a list with a restricted medication called clear) and a wrong exclusion (a
violation called for a participant who has none). "Every line right" is stricter than a right decision: every
medication on the list has the status the answer key gives it. Cases from one trial share its criteria, so 95% intervals resample
whole trials (cluster bootstrap, 2,000 draws). The two comparisons in Table 5 were fixed in advance; each has a
paired difference with a trial-level interval and an exact McNemar test, Holm-adjusted. The code checks can only turn
an alert into a question for a person, so they cannot add right decisions by themselves; they are judged by what they
stop and what they let a checker repair (Table 8), not by a test.

## Results

**Table 1. Outcomes by system**

{md_table(summ)}

**Table 2. Every decision against the answer key**

{md_table(tables['decisions'])}

**Table 3. Right decisions by kind of case**

{md_table(tables['by_kind'])}

Near misses by what makes the medication allowed:

{md_table(tables['by_sub_kind'])}{decoys}

**Table 4. Right decisions by family of rule**

{md_table(tables['by_family'])}

**Table 5. Pre-specified comparisons**

{md_table(tables['comparisons'])}

**Table 6. What each agent of the team did**

{md_table(tables['team_agents'])}

Answers that must have one entry for every line of the list. One that leaves lines out goes back once:

{md_table(tables['handoffs'])}

**Table 7. Where the team's wrong decisions came from** (the first step that went wrong)

{md_table(tables['team_wrong'])}

**Table 8. What the code checks did with the checkers' alerts**

{md_table(tables['verifier'])}

A wrong alert sent to a person is a wrong exclusion avoided. A right alert sent to a person costs a review, and the
violation still reaches a person.{escalations}

**Table 9. Can an alert be traced?** For every alert in a system's final answer, code asks three things: is the
quoted evidence made of the criterion's own words; was the drug looked up in the reference during the review, or does
the criterion name it; and, where the quote names an enzyme or a transporter, does FDA's table list the drug that way.

{md_table(tables['traced'])}

The team's gate lets through only alerts that pass its own checks, so its last column is full by construction. The
single agents are not asked to pass these checks; their rows show how often an agent's alert can be traced anyway.

**Table 10. How good are the stated risks?** Each medication's risk is the system's probability that it is prohibited.

{md_table(tables['risk_quality'])}

A lower Brier score and calibration error are better; an AUROC of 1 means every prohibited medication got a higher
risk than every allowed one. Medications whose right answer is "needs a person" are left out, because their risk has
no right value. Where a model gave no risk for a line, a default is used ({agents.DEFAULT_RISK['ok']} for ok); the
team's checkers report only the medications their rule could concern, so most of the team's lines carry the default.
{calibration_note}

**Table 11. Using the risk to decide what a person looks at, by medication**

{md_table(tables['risk_workload'])}

**Table 12. Using the risk to decide what a person looks at, by participant.** The first line of each system is its
answer as given. The others send more to a person, or go by the stated risk alone. The thresholds were fixed in
advance (`docs/analysis_plan.md`); none was chosen on these results.

{md_table(tables['policies'])}

**Table 13. Lists that every system decides the same way, against the answer key.** Each is a mistake in the answer
key or in the way the case was built, or a mistake that all {n} systems make. The table cannot tell which, and
nothing is rescored: every list counts as the answer key has it.

{disputed}

{chr(10).join(f'![{f}]({f})' for f in figure_files)}

## Limitations

- The medication lists are made by code. Real lists are messier: free text, missing doses, duplicates, combination
  products and drugs outside the small reference used here.
- {key_limit}
- {scope_limit}
- The lists give no diagnoses and no reasons for use, and every system is told to judge the medications alone. A real
  review would ask why a participant takes a steroid; this one does not.
- The tools and the answer key share one drug reference. This isolates reading and tool use, but it means the study
  says nothing about the quality of drug databases, and it favors any system that uses the tools.
- The reference follows FDA's table of examples, which FDA calls a guide and not a complete list.
- One model, and one run per case.

## Appendix. Prompts (verbatim)

{stored_prompts(outdir, prompt_version)}"""
    path = outdir / "report.md"
    path.write_text(text, encoding="utf-8")
    return path


def analyze(data_dir: Path, outdir: Path | None = None, model: str | None = None, set_name: str | None = None,
            calibrate_from: Path | None = None, prompt_version: str | None = None) -> dict[str, Any]:
    data = load(data_dir)
    if model is None:
        if len(data["models"]) > 1:
            raise SystemExit("Reviews from more than one model: " + ", ".join(data["models"]) + ". Choose one with --model.")
        model = data["models"][0] if data["models"] else ""
    if not model:
        raise SystemExit(f"No reviews in {data_dir}. Run: python -m conmed.run review")
    set_name = set_name or (data["cases"][0]["set"] if data["cases"] else "dev")
    prompt_version = prompt_version or agents.PROMPT_VERSION
    table, lines, systems = build(data, model, prompt_version)
    if table.empty:
        versions = sorted({str(r.get("prompt_version")) for r in data["reviews"] if r.get("status") == "ok" and r.get("model") == model})
        raise SystemExit(f"No case has been reviewed by every system with {model} and prompt version {prompt_version}, on the "
                         f"lists as they are now. Prompt versions in the file: {', '.join(versions) or 'none'}. "
                         "Run the review step, or choose a version with --prompt-version.")
    outdir = outdir or ROOT / "results" / set_name / slug(model) / f"prompts-{prompt_version}"
    outdir.mkdir(parents=True, exist_ok=True)
    info = {"set": set_name, "model": model, "prompt_version": prompt_version}
    if data_dir.resolve().is_relative_to(ROOT.resolve()) and data_dir.resolve() != (ROOT / "data" / set_name).resolve():
        info["data"] = data_dir.resolve().relative_to(ROOT.resolve()).as_posix()   # where --rescore finds the reviews
    (outdir / "run.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
    calibrators = None
    if calibrate_from is not None and (calibrate_from / "reviews.jsonl").exists():
        dev = load(calibrate_from)
        if model in dev["models"]:
            fit_on = build(dev, model, prompt_version)[1]
            calibrators = fit_calibrator(fit_on) if len(fit_on) else None
    core = table[table["system"].isin(systems)]
    agents_table, wrong_table = team_table(table)
    quality, workload = probability_table(lines, systems, calibrators)
    shown = systems + ([UNCHECKED] if "team" in systems else [])
    tables = {
        "summary": summary_table(table, shown), "decisions": decisions_table(table, shown),
        "by_kind": by_group(core, systems, "kind", KIND_NAMES, list(KINDS)),
        "by_sub_kind": by_group(core[core["kind"] == "near_miss"], systems, "sub_kind"),
        "decoys": decoy_table(core, systems), "handoffs": handoff_table(core, systems),
        "by_family": by_group(core, systems, "family"),
        "comparisons": comparisons(table), "team_agents": agents_table, "team_wrong": wrong_table,
        "verifier": verifier_table(table), "escalations": escalations_table(table), "traced": traced_table(table, systems),
        "risk_quality": quality, "risk_workload": workload, "policies": policy_table(core, lines, systems),
    }
    rules = rules_for(set_name)
    labels = {r["rule_id"]: r["label"] for t in rules.values() for r in t["rules"]}
    tables["disputed_lists"], tables["disputed_lines"], tables["without_disputed"] = disputed_tables(table, lines, systems, labels)
    hidden = [c for c in ("target_facts", "verifier_checks", "returned", "alerts") if c in table.columns]
    table.drop(columns=hidden).to_csv(outdir / "reviews_scored.csv", index=False)
    for name, t in tables.items():
        if len(t):
            t.to_csv(outdir / f"{name}.csv", index=False)
        elif (outdir / f"{name}.csv").exists():
            (outdir / f"{name}.csv").unlink()
    figure_files = figures(core, lines, systems, outdir, model, set_name)
    used = {c["nct_id"] for c in data["cases"]}
    counts = {"cases": len(data["cases"]), "compared": table["case_id"].nunique(), "trials": len(used),
              "rules": sum(len(rules[n]["rules"]) for n in used if n in rules)}
    report = write_report(outdir, set_name, model, core, tables, systems, counts, figure_files, bool(calibrators), prompt_version)
    complete = "Complete." if counts["cases"] == counts["compared"] else (
        f"INCOMPLETE: {counts['cases'] - counts['compared']} cases lack a review by at least one system (run the review step again).")
    return {"table": table, "lines": lines, "tables": tables, "systems": systems, "report": report, "model": model, "counts": counts,
            "completeness": f"Cases: {counts['cases']} in the set, {counts['compared']} reviewed by all {len(systems)} systems. {complete}"}


def rescore(results: Path | None = None, data: Path | None = None) -> list[Path]:
    """Score again every result folder that has a run.json, from the stored reviews. The tables must come out the same.
    A folder's reviews are in data/<set>, unless its run.json names another folder (an earlier round, kept aside). A
    folder whose reviews were made on earlier lists and were not kept aside cannot be rescored; it is named and left
    as it is."""
    results, data = results or ROOT / "results", data or ROOT / "data"
    done = []
    for path in sorted(results.rglob("run.json")):
        info = json.loads(path.read_text(encoding="utf-8"))
        calibrate_from = data / "dev" if info["set"] in ("test", constructed.SET) else None
        try:
            if info["set"] == "reliability":   # scored by its own module: each answer against the same system's earlier one
                from . import reliability

                reliability.score(ROOT / info["data"] if "data" in info else data / "reliability",
                                  ROOT / info["base"] if "base" in info else data / "test", path.parent, info["model"],
                                  info["prompt_version"])
                done.append(path.parent)
                continue
            source = ROOT / info["data"] if "data" in info else data / info["set"]
            analyze(source, path.parent, info["model"], info["set"], calibrate_from, info["prompt_version"])
            if (path.parent / "posthoc.md").exists():   # the tables added after the test run, where they were made
                from . import posthoc

                posthoc.write(source, path.parent, info["model"], info["prompt_version"], info["set"])
        except SystemExit as stop:
            print(f"Not rescored: {path.parent}\n  {stop}")
            continue
        done.append(path.parent)
    return done


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rescore", action="store_true", help="redo every result under results/ and stop")
    parser.add_argument("--set", default="dev", choices=["dev", "test", constructed.SET])
    parser.add_argument("--data-dir", type=Path, default=None, help="default: data/<set>")
    parser.add_argument("--outdir", type=Path, default=None, help="default: results/<set>/<model>")
    parser.add_argument("--model", default=None)
    parser.add_argument("--prompt-version", default=None, help="score reviews made with these prompts (default: the current ones)")
    parser.add_argument("--calibrate-from", type=Path, default=None,
                        help="a data folder whose reviews fit the recalibration (default for the test set: data/dev)")
    args = parser.parse_args()
    if args.rescore:
        folders = rescore()
        print(f"Rescored {len(folders)} result folder(s)" + ("" if folders else ": none are committed yet") + ".")
        for folder in folders:
            print(f"  {folder.relative_to(ROOT)}")
        return
    data_dir = args.data_dir or ROOT / "data" / args.set
    calibrate_from = args.calibrate_from or (ROOT / "data" / "dev" if args.set in ("test", constructed.SET) and args.data_dir is None else None)
    result = analyze(data_dir, args.outdir, args.model, None if args.data_dir else args.set, calibrate_from, args.prompt_version)
    print(f"{result['model']}. {result['completeness']}\n")
    print(result["tables"]["summary"].to_string(index=False))
    if len(result["tables"]["comparisons"]):
        print("\n" + result["tables"]["comparisons"].drop(columns=["Question"]).to_string(index=False))
    print(f"\nReport: {result['report']}")


if __name__ == "__main__":
    main()
