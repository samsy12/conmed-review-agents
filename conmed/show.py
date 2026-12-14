"""Show what every system did on one case, with the team's trace.

    python -m conmed.show --set dev                         # the first reviewed case that has a prohibited medication
    python -m conmed.show --set dev --case NCT05665361-E12-P1
    python -m conmed.show --data-dir dryrun/data --wrong    # the first case the team decided wrongly

Reads the stored reviews; calls no model.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .agents import PROMPT_VERSION, SYSTEMS
from .run import ROOT, latest_ok
from .utils import load_jsonl


def _entry(entry: dict[str, Any]) -> str:
    text = f"line {entry['line']}: {entry['status']}"
    if entry.get("criterion"):
        text += f" under {entry['criterion']}"
    text += f", risk {entry.get('risk', 0):.2f}"
    if entry.get("evidence"):
        text += f'. Quote: "{entry["evidence"][:140]}"'
    if entry.get("reason"):
        text += f". Reason: {entry['reason'][:260]}"
    return text


def describe(case: dict[str, Any], reviews: dict[str, dict[str, Any]]) -> str:
    out = [f"Case {case['case_id']} ({case['set']} set, {case['kind'].replace('_', ' ')}"
           + (f": {case['sub_kind']}" if case["kind"] == "near_miss" else "") + ")", "", case["text"], ""]
    out.append(f"ANSWER KEY: {case['decision']}")
    for expected in case["expected"]:
        if expected["status"] != "ok" or expected["line"] == case["target_line"]:
            why = expected["why"] or ("allowed; planted as a near miss" if expected["status"] == "ok" else "")
            out.append(f"  line {expected['line']}: {expected['status']}" + (f" under {expected['criterion']}" if expected["criterion"] else "")
                       + (f" ({why})" if why else ""))
    for system in SYSTEMS:
        review = reviews.get(system)
        if review is None:
            continue
        verdict = "right" if review["decision"] == case["decision"] else "WRONG"
        tokens = (review.get("usage") or {}).get("total_tokens", 0)
        out += ["", f"{system.upper()}: {review['decision']} ({verdict}) | {review['calls']} model call{'' if review['calls'] == 1 else 's'}, "
                    f"{review['lookups']} lookups, {tokens:,} tokens, {review['seconds']:.0f} s"]
        if system != "team":
            flagged = [m for m in review["medications"] if m["status"] != "ok" or m["line"] == case["target_line"]]
            out += [f"  {_entry(m)}" for m in flagged] or ["  every line ok"]
            continue
        detail = review["detail"]
        out.append("  Rule reader picked: " + (", ".join(r["criterion"] for r in detail["rules"]) or "nothing"))
        for rule in detail["rules"]:
            out.append(f"    {rule['criterion']}: " + "; ".join(part for part in (rule.get("restricts", ""), rule["checklist"][:300]) if part))
        facts = {m["line"]: m for m in detail["medications"]}
        shown = sorted({f["line"] for f in detail["findings"]} | ({case["target_line"]} if case["target_line"] else set()))
        out.append("  Medication agent (the lines a checker reported on):")
        for line in shown:
            m = facts.get(line)
            if m is None:
                out.append(f"    line {line}: not in its answer")
                continue
            dose = "dose not given" if m["daily_dose_mg"] is None else f"{m['daily_dose_mg']:g} mg a day"
            out.append(f"    line {line}: {', '.join(m['ingredients']) or '?'}; {m['route'] or '?'}; {'systemic' if m['systemic'] else 'not systemic'}; "
                       f"{dose}; {m['state']}" + (f", last dose {m['last_dose_date']}" if m["last_dose_date"] else "")
                       + (f"; not recorded: {', '.join(m['not_recorded'])}" if m["not_recorded"] else ""))
        checkers = {c["criterion"]: c for c in detail.get("checkers", [])}
        dismissed = [c for c, record in checkers.items() if not record["applies"]]
        out.append("  Checkers:" + (f" ({', '.join(dismissed)}: not a medication rule, said its checker)" if dismissed else ""))
        out += [f"    {f['criterion']}, {_entry(f)}" + (f". Numbers: {f['numbers']}" if f.get("numbers") else "") for f in detail["findings"]] or ["    no findings"]
        back = [r for record in checkers.values() for r in record["returned"]]
        if back:
            out.append("  Sent back to its checker by the code check:")
            for r in back:
                then = {"withdrawn": "the checker took the alert back, so it goes to a person"}.get(
                    r["now"], f"then {r['now']}" + (", still failing" if r["still_failing"] else ", accepted"))
                out.append(f"    {r['criterion']}, line {r['line']}: {r['was']} failed {', '.join(r['failed'])}; {then}")
        lookups: dict[str, int] = {}
        for receipt in detail["receipts"]:
            lookups[f"{receipt['agent']}: {receipt['tool']}"] = lookups.get(f"{receipt['agent']}: {receipt['tool']}", 0) + 1
        out.append("  Lookups: " + ("; ".join(f"{k} x{v}" for k, v in lookups.items()) or "none"))
        out.append("  Gate on the merged answer:")
        out += [f"    line {c['line']} under {c['criterion']}: " + ("passed every check" if not c["problems"] else "SENT TO A PERSON: " + "; ".join(c["problems"]))
                for c in detail["verifier"]] or ["    no alert to check"]
        final = [m for m in review["medications"] if m["status"] != "ok"]
        out.append("  Final: " + ("; ".join(f"line {m['line']} {m['status']}" for m in final) or "every line ok"))
    return "\n".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", default="dev", choices=["dev", "test", "constructed", "reliability"])
    parser.add_argument("--data-dir", type=Path, default=None, help="default: data/<set>")
    parser.add_argument("--case", default=None, help="a case id (default: the first reviewed case with a prohibited medication)")
    parser.add_argument("--wrong", action="store_true", help="pick the first case the team decided wrongly")
    parser.add_argument("--model", default=None)
    args = parser.parse_args()
    data_dir = args.data_dir or ROOT / "data" / args.set
    cases = load_jsonl(data_dir / "cases.jsonl")
    rows = load_jsonl(data_dir / "reviews.jsonl")
    models = sorted({r.get("model", "") for r in rows if r.get("status") == "ok"})
    model = args.model or (models[0] if len(models) == 1 else None)
    if model is None:
        raise SystemExit("No reviews yet." if not models else f"Choose a model with --model: {', '.join(models)}")
    done = latest_ok(rows, model, cases, PROMPT_VERSION)
    by_case: dict[str, dict[str, dict[str, Any]]] = {}
    for (case_id, system), row in done.items():
        by_case.setdefault(case_id, {})[system] = row
    reviewed = [c for c in cases if c["case_id"] in by_case]
    if args.case:
        chosen = next((c for c in reviewed if c["case_id"] == args.case), None)
    elif args.wrong:
        chosen = next((c for c in reviewed if "team" in by_case[c["case_id"]] and by_case[c["case_id"]]["team"]["decision"] != c["decision"]), None)
    else:
        chosen = next((c for c in reviewed if c["kind"] == "prohibited" and len(by_case[c["case_id"]]) == len(SYSTEMS)), None) or (reviewed[0] if reviewed else None)
    if chosen is None:
        raise SystemExit("No such case has been reviewed with the current prompts" + (" (the team got none wrong)." if args.wrong else "."))
    print(f"Model: {model} | prompts: {PROMPT_VERSION}\n")
    print(describe(chosen, by_case[chosen["case_id"]]))


if __name__ == "__main__":
    main()
