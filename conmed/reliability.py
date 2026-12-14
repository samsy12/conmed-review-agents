"""Reliability without an answer key: does a system give the same list the same answer when it is written another way?

    python -m conmed.reliability build      # write data/reliability/cases.jsonl (made from test-set lists; no model call)
    python -m conmed.reliability review     # every system reviews every variant (only after the test run is complete)
    python -m conmed.reliability score      # compare each answer with the same system's answer to the original list
    python -m conmed.reliability dry --data-dir dryrun/reliability    # the whole path with the scripted stand-in model

Sixty lists of the test set are taken (a fixed draw), and each is written again in four ways:

  repeat     the same list, word for word (how much a system varies with nothing changed)
  order      the same lines in another order
  names      the same products under other names of the drug reference (a brand for a generic name, or the reverse)
  one_more   one more everyday medication added to the list

None of these changes what the right answer is for the lines that were already there, and that is all the scoring
uses: it compares a system's answer to the variant with the same system's answer to the original list (the review
stored by the test run). It never reads the answer key. tests/test_reliability.py replaces every right answer in the
case files with a wrong one and checks that no number in the tables moves.

What this measures is consistency, not correctness: a system that is wrong the same way every time scores perfectly
here. The "repeat" row is the floor for the other three: a system that changes its mind about an unchanged list
cannot be expected to do better on a reordered one.

The variants carry the answer key all the same, mapped to their new line numbers, because the scripted stand-in
model of the dry run makes its answers from it. The added medication of "one_more" is drawn from the everyday
products that the key's rules do not restrict for that trial; the tables say what each system called it and do not
grade that.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from . import agents, run
from .cases import _background, build_cases, fingerprint, group_of, make_med, write_line
from .knowledge import Catalog, catalog
from .rules import DECISIONS, apply_trial, decide, load_rules
from .stats import cluster_bootstrap_rate, md_table
from .utils import load_jsonl

ROOT = Path(__file__).parent.parent
FOLDER = ROOT / "data" / "reliability"
BASE = ROOT / "data" / "test"
SET = "reliability"
SEED = 5101
SAMPLE = 60
RELATIONS = {"repeat": "The same list again", "order": "Lines in another order",
             "names": "Other names for the same products", "one_more": "One more everyday medication"}
HEADER_LINES = 4   # participant, reference date, what "ongoing" means, the list's heading


def _rng(*parts: Any) -> random.Random:
    return random.Random(int(hashlib.sha256("|".join(map(str, (SEED, *parts))).encode()).hexdigest()[:12], 16))


# --- building the variants -------------------------------------------------------------------------------------------

def sample(cases: list[dict[str, Any]], size: int = SAMPLE) -> list[dict[str, Any]]:
    """`size` lists, a fixed draw. Every kind of list is in it in proportion to its share of the set, so that lists with
    a restricted medication and lists without one are both tested. (The kind is part of how the set was built. It is
    used here to choose lists and nowhere in the scoring.)"""
    kinds: dict[str, list[str]] = {}
    for case in cases:
        kinds.setdefault(case["kind"], []).append(case["case_id"])
    shares = {kind: size * len(ids) / len(cases) for kind, ids in kinds.items()}
    quota = {kind: int(share) for kind, share in shares.items()}
    for kind in sorted(shares, key=lambda k: (-(shares[k] - quota[k]), k))[:size - sum(quota.values())]:
        quota[kind] += 1
    chosen: set[str] = set()
    for kind in sorted(kinds):
        chosen |= set(_rng("sample", kind).sample(sorted(kinds[kind]), min(quota[kind], len(kinds[kind]))))
    return [case for case in cases if case["case_id"] in chosen]


def _entries(case: dict[str, Any]) -> tuple[list[str], list[dict[str, Any]]]:
    """(the lines above the list; the list's lines, each with its facts, its key entry and its text without a number)."""
    lines = case["text"].split("\n")
    header, listed = lines[:HEADER_LINES], lines[HEADER_LINES:]
    assert listed == [med["text"] for med in case["medications"]], case["case_id"]
    return header, [{"med": dict(med), "expected": dict(expected), "base": med["line"], "body": med["text"].split(". ", 1)[1]}
                    for med, expected in zip(case["medications"], case["expected"])]


def _variant(case: dict[str, Any], relation: str, header: list[str], entries: list[dict[str, Any]], **more: Any) -> dict[str, Any]:
    """The case written again from `entries`, renumbered. line_map says which line of the original each line is (0 for
    a line that was added). The key entries move with their lines; they are for the stand-in model of the dry run."""
    meds, expected, line_map = [], [], {}
    for number, entry in enumerate(entries, start=1):
        meds.append({**entry["med"], "line": number, "text": f"{number}. {entry['body']}"})
        expected.append({**entry["expected"], "line": number})
        line_map[str(number)] = entry["base"]
    where = {base: int(new) for new, base in line_map.items() if base}
    assert decide([e["status"] for e in expected]) == case["decision"], (case["case_id"], relation)
    return {**case, "case_id": f"{case['case_id']}~{relation}", "set": SET, "text": "\n".join(header + [m["text"] for m in meds]),
            "medications": meds, "expected": expected, "target_line": where.get(case["target_line"], 0),
            "decoy_line": where.get(case.get("decoy_line", 0), 0), "base_id": case["case_id"], "base_hash": fingerprint(case),
            "relation": relation, "line_map": line_map, **more}


def other_name(written: str, product: dict[str, Any], rng: random.Random) -> str | None:
    """Another name of the same product from the drug reference, or None to leave the line as it is. A brand becomes
    the generic name; a generic name, another spelling or a misspelling becomes a brand if there is one, else the
    reference's own name. A name that carries the strength ("hydrocortisone 1% cream") is left alone, because the
    line is written differently around such a name."""
    generic, brands = product["generic"], product["brands"]
    if written in brands or any(written == f"{brand} ({generic})" for brand in brands):
        target = generic
    elif brands:
        target = rng.choice(brands)
    else:
        target = generic
    doses = [sig["dose"].lower() for sig in product["sigs"]]
    if target == written or any(dose in written.lower() or dose in target.lower() for dose in doses):
        return None
    return target


def _renamed(entry: dict[str, Any], product: dict[str, Any], target: str) -> dict[str, Any]:
    written, body = entry["med"]["written"], entry["body"]
    assert body.startswith(written), body
    rest = body[len(written):]
    if product["kind"] == "vaccine":   # "FluMist (vaccine), given ..." and "flu shot, given ..." (see cases.write_line)
        tag = re.match(r" \((vaccine|immunization)\)", rest)
        rest = rest[tag.end():] if tag else rest
        plain = "vaccine" in target.lower() or "shot" in target.lower()
        target_text = target if plain else f"{target} ({tag.group(1) if tag else 'vaccine'})"
    else:
        target_text = target
    return {**entry, "med": {**entry["med"], "written": target}, "body": target_text + rest}


def variants(case: dict[str, Any], trial: dict[str, Any], cat: Catalog) -> list[dict[str, Any]]:
    """The four other writings of one list. One may be left out when it cannot be made (no line has another name)."""
    header, entries = _entries(case)
    out = [_variant(case, "repeat", header, entries)]

    rng = _rng("order", case["case_id"])
    shuffled = list(entries)
    while [e["base"] for e in shuffled] == [e["base"] for e in entries]:
        rng.shuffle(shuffled)
    out.append(_variant(case, "order", header, shuffled))

    rng = _rng("names", case["case_id"])
    renamed, changed = [], []
    for entry in entries:
        product = cat.by_key[entry["med"]["product"]]
        target = other_name(entry["med"]["written"], product, rng)
        renamed.append(_renamed(entry, product, target) if target else entry)
        changed += [entry["base"]] if target else []
    if changed:
        out.append(_variant(case, "names", header, renamed, renamed_lines=changed))

    rng = _rng("one more", case["case_id"])
    sex = re.search(r"-year-old (man|woman)", header[0]).group(1)
    on_list = {entry["med"]["product"] for entry in entries}
    groups = {group_of(cat.by_key[key]) for key in on_list}
    options = sorted(((product, sig) for product, sig in _background(trial, case["reference_date"], cat, None, sex)
                      if product["key"] not in on_list and group_of(product) not in groups), key=lambda item: item[0]["key"])
    if options:
        product, sig = rng.choice(options)
        med = make_med(product, sig, {"status": "ongoing", "started_days_ago": rng.randint(120, 1500)}, case["reference_date"])
        med.written, body = write_line(med, product, sig, case["reference_date"], rng)
        outcome = apply_trial(trial, med, case["reference_date"], cat)
        assert outcome.status == "ok", (case["case_id"], product["key"])
        added = {"med": med.to_dict(), "expected": {"line": 0, "status": "ok", "criterion": "", "why": "", "missing": ""},
                 "base": 0, "body": body}
        longer = list(entries)
        longer.insert(rng.randint(0, len(longer)), added)
        out.append(_variant(case, "one_more", header, longer))
    return out


def build(base_cases: list[dict[str, Any]] | None = None, rules: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every variant, the same on every run. The originals are the test set's lists."""
    rules = rules or load_rules()
    base_cases = base_cases if base_cases is not None else build_cases(rules, "test")
    cat = catalog()
    return [variant for case in sample(base_cases) for variant in variants(case, rules[case["nct_id"]], cat)]


def cases(folder: Path = FOLDER) -> list[dict[str, Any]]:
    """The variants on disk, written on first use. They are made by code, so a second build must give the same file."""
    built = build()
    path = folder / "cases.jsonl"
    if path.exists():
        if load_jsonl(path) != built:
            raise SystemExit(f"{path} differs from what the code builds now: the test set's lists, the drug reference or this "
                             "module changed after the file was written. Reviews already made belong to the old file. Move "
                             "the folder aside to start again.")
        return built
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(case) + "\n" for case in built), encoding="utf-8")
    counts = {relation: sum(case["relation"] == relation for case in built) for relation in RELATIONS}
    manifest = {"set": SET, "cases": len(built), "originals": len({case["base_id"] for case in built}), "by_relation": counts,
                "made_by": "conmed/reliability.py from the lists of data/test/cases.jsonl and conmed/knowledge/catalog.json; no model call",
                "written_utc": run.now()}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {len(built)} variants of {manifest['originals']} test-set lists: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
    return built


# --- reviewing -------------------------------------------------------------------------------------------------------

def closed(model: str, base_dir: Path) -> str | None:
    """Why a real model may not review the variants now, or None when it may. The variants are test-set lists written
    another way, so they open only when the test run is complete, with the prompts and code it was frozen for."""
    held = run.test_set_closed()
    if held:
        return f"the test set is closed: {held}"
    originals = build_cases(load_rules(), "test")
    done = run.latest_ok(load_jsonl(base_dir / "reviews.jsonl"), model, originals, agents.PROMPT_VERSION)
    left = sum(1 for case in originals for system in agents.SYSTEMS if (case["case_id"], system) not in done)
    return f"the test run is not complete ({left} of {len(originals) * len(agents.SYSTEMS)} reviews are still to do)" if left else None


# --- scoring: a system's answer to a variant against its own answer to the original ------------------------------------

_RANK = {decision: rank for rank, decision in enumerate(DECISIONS)}   # clear < needs_review < violation


def pairs(variant_cases: list[dict[str, Any]], variant_reviews: list[dict[str, Any]], base_reviews: list[dict[str, Any]],
          model: str, prompt_version: str) -> pd.DataFrame:
    """One row per variant and system, for variants whose original was reviewed by the same system. Reads the reviews
    and the line map only: no field of the answer key. A review of the original counts only if it was made on the
    very list the variant was written from (base_hash), by the same model with the same prompts."""
    answered = run.latest_ok(variant_reviews, model, variant_cases, prompt_version)
    made_from = {case["base_id"]: case["base_hash"] for case in variant_cases}
    original = {}
    for row in base_reviews:   # the test run's reviews: the last ok row of each list and system
        if (row.get("status") == "ok" and row.get("model") == model and row.get("prompt_version") == prompt_version
                and row.get("case_hash") == made_from.get(row.get("case_id"))):
            original[(row["case_id"], row["system"])] = row
    rows = []
    for case in variant_cases:
        for system in agents.SYSTEMS:
            now, before = answered.get((case["case_id"], system)), original.get((case["base_id"], system))
            if now is None or before is None:
                continue
            was = {m["line"]: m["status"] for m in before["medications"]}
            is_now = {m["line"]: m["status"] for m in now["medications"]}
            kept = {int(new): base for new, base in case["line_map"].items() if base}
            same = sum(is_now.get(new, "ok") == was.get(base, "ok") for new, base in kept.items())
            added = [int(new) for new, base in case["line_map"].items() if not base]
            rows.append({"case_id": case["case_id"], "base_id": case["base_id"], "nct_id": case["nct_id"], "relation": case["relation"],
                         "system": system, "decision_original": before["decision"], "decision_variant": now["decision"],
                         "same_decision": before["decision"] == now["decision"],
                         "direction": (_RANK[now["decision"]] > _RANK[before["decision"]]) - (_RANK[now["decision"]] < _RANK[before["decision"]]),
                         "lines": len(kept), "lines_same": same, "every_line_same": same == len(kept),
                         "added_status": is_now.get(added[0], "ok") if added else ""})
    return pd.DataFrame(rows)


def _share(values: pd.Series, clusters: pd.Series) -> str:
    rate, low, high = cluster_bootstrap_rate([float(v) for v in values], list(clusters))
    return f"{int(values.sum())} of {len(values)}: {100 * rate:.0f}% ({100 * low:.0f} to {100 * high:.0f})"


def tables(table: pd.DataFrame, systems: list[str]) -> dict[str, pd.DataFrame]:
    summary, changes, more = [], [], []
    for system in systems:
        for relation, name in RELATIONS.items():
            part = table[(table["system"] == system) & (table["relation"] == relation)]
            if part.empty:
                continue
            summary.append({"System": evaluate_label(system), "Variant": name, "Lists": len(part),
                            "Same decision (95% CI)": _share(part["same_decision"], part["nct_id"]),
                            "Every line the same": f"{int(part['every_line_same'].sum())} of {len(part)}",
                            "Lines the same": f"{int(part['lines_same'].sum())} of {int(part['lines'].sum())}",
                            "Variant stricter": int((part["direction"] > 0).sum()), "Variant less strict": int((part["direction"] < 0).sum())})
        moved = table[(table["system"] == system) & ~table["same_decision"]]
        for before in DECISIONS:   # one row for each change of decision, with a count for each kind of variant
            for after in DECISIONS:
                group = moved[(moved["decision_original"] == before) & (moved["decision_variant"] == after)]
                if len(group):
                    changes.append({"System": evaluate_label(system), "Decision for the original": before.replace("_", " "),
                                    "Decision for the variant": after.replace("_", " "),
                                    **{name: int((group["relation"] == relation).sum()) for relation, name in RELATIONS.items()}})
        extra = table[(table["system"] == system) & (table["relation"] == "one_more")]
        if len(extra):
            called = extra["added_status"].value_counts()
            more.append({"System": evaluate_label(system), "Lists": len(extra),
                         "Decision less strict than for the original": int((extra["direction"] < 0).sum()),
                         "Added medication called ok": int(called.get("ok", 0)), "called needs review": int(called.get("needs_review", 0)),
                         "called prohibited": int(called.get("prohibited", 0))})
    return {"summary": pd.DataFrame(summary), "changes": pd.DataFrame(changes), "one_more": pd.DataFrame(more)}


def evaluate_label(system: str) -> str:
    from .evaluate import LABELS

    return LABELS[system]


def score(data_dir: Path = FOLDER, base_dir: Path = BASE, outdir: Path | None = None, model: str | None = None,
          prompt_version: str | None = None) -> dict[str, Any]:
    from .evaluate import slug

    variant_cases, variant_reviews = load_jsonl(data_dir / "cases.jsonl"), load_jsonl(data_dir / "reviews.jsonl")
    models = sorted({r.get("model", "") for r in variant_reviews if r.get("status") == "ok"})
    if model is None:
        if len(models) > 1:
            raise SystemExit("Reviews from more than one model: " + ", ".join(models) + ". Choose one with --model.")
        model = models[0] if models else ""
    if not model:
        raise SystemExit(f"No reviews in {data_dir}. Run: python -m conmed.reliability review")
    prompt_version = prompt_version or agents.PROMPT_VERSION
    table = pairs(variant_cases, variant_reviews, load_jsonl(base_dir / "reviews.jsonl"), model, prompt_version)
    if table.empty:
        raise SystemExit(f"No variant has a review and a review of its original by {model} with prompts {prompt_version}. The "
                         f"originals' reviews are read from {base_dir}.")
    systems = [s for s in agents.SYSTEMS if (table["system"] == s).any()]
    outdir = outdir or ROOT / "results" / SET / slug(model) / f"prompts-{prompt_version}"
    outdir.mkdir(parents=True, exist_ok=True)
    info = {"set": SET, "model": model, "prompt_version": prompt_version}
    for key, folder in (("data", data_dir), ("base", base_dir)):
        if folder.resolve().is_relative_to(ROOT.resolve()):
            info[key] = folder.resolve().relative_to(ROOT.resolve()).as_posix()
    (outdir / "run.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
    result = tables(table, systems)
    table.to_csv(outdir / "pairs.csv", index=False)
    for name, frame in result.items():
        if len(frame):
            frame.to_csv(outdir / f"{name}.csv", index=False)
        elif (outdir / f"{name}.csv").exists():
            (outdir / f"{name}.csv").unlink()
    wanted = len(variant_cases) * len(systems)
    complete = "Complete." if len(table) == wanted else f"INCOMPLETE: {wanted - len(table)} of {wanted} comparisons are missing a review."
    report = write_report(outdir, model, prompt_version, table, result, systems, len(variant_cases), complete)
    return {"table": table, "tables": result, "systems": systems, "report": report, "model": model,
            "completeness": f"Variants: {len(variant_cases)} of {table['base_id'].nunique()} lists, {len(table)} comparisons. {complete}"}


def write_report(outdir: Path, model: str, prompt_version: str, table: pd.DataFrame, result: dict[str, pd.DataFrame],
                 systems: list[str], n_variants: int, complete: str) -> Path:
    dry = "scripted" in model
    banner = ("\n> **Dry run.** A scripted stand-in model made these answers. The numbers below are not study results.\n" if dry else "")
    floor = result["summary"][result["summary"]["Variant"] == RELATIONS["repeat"]]
    floor_text = "; ".join(f"{row['System']} {row['Same decision (95% CI)']}" for _, row in floor.iterrows())
    changes = md_table(result["changes"]) if len(result["changes"]) else "No decision changed."
    text = f"""# Reliability without an answer key: {model}
{banner}
_Generated by `conmed/reliability.py`, prompt version {prompt_version}. The analysis was fixed in `docs/analysis_plan.md`
before any of these reviews was made. The participants are made up; no patient data was used. This is a research
prototype and must not be used for patient care._

## Summary

{table['base_id'].nunique()} lists of the test set were written again in up to {len(RELATIONS)} ways ({n_variants} variants), and each
system reviewed every variant. Each answer is compared with the same system's answer to the original list. {complete}

Same decision for the same list, reviewed a second time with nothing changed: {floor_text}.

**No answer key is used here.** The tables say how often a system agrees with itself, not how often it is right. A
system that is wrong the same way every time scores perfectly.

## Method

**Variants.** `repeat`: the list again, word for word. `order`: the same lines in another order. `names`: the same
products under other names of the drug reference (a brand for a generic name, or the reverse; lines whose name
carries a strength are left as they are). `one_more`: one more everyday medication, placed anywhere on the list. None
changes the right answer for the lines that were already there, whatever that answer is.

**Lists.** {table['base_id'].nunique()} lists drawn once from the test set, with every kind of list in proportion (`conmed/reliability.py`:
`sample`). The original answers are the test run's reviews; they were not made again.

**Comparison.** A decision is the same when the participant-level decision (violation, needs review, clear) is the
same. A line is the same when the medication has the same status in both answers. "Stricter" and "less strict" order
the decisions as clear, needs review, violation. Intervals resample whole trials (2,000 draws).

**How to read it.** The first variant is the floor: it shows how much a system varies when nothing changes, because
the model's answers are not deterministic. A difference between another variant and that floor is the effect of the
change. One review of each variant was made, so small differences between rows mean little.

## Results

**Table 1. The same list, written another way: does the answer stay the same?**

{md_table(result['summary'])}

**Table 2. The decisions that changed**, counted for each kind of variant

{changes}

**Table 3. One more medication.** Adding a medication can add a restriction but cannot remove one, so a decision
that is less strict than for the original list is an inconsistency. The added medication is an everyday one; the
table says what each system called it and does not grade that.

{md_table(result['one_more'])}

## Limitations

- Consistency is not correctness. This report cannot say whether any answer is right.
- One review of each variant. The run-to-run variation of a single list is seen once, not measured as a distribution.
- The lists are made by code, and the changes are simple ones. Real lists differ in more ways than these.
- Other names come from the same small drug reference that the lookup tools read, so a renamed product is always one
  the tools can find.
- One model.
"""
    path = outdir / "report.md"
    path.write_text(text, encoding="utf-8")
    return path


def dry_run(folder: Path, engine: str = "auto", workers: int = 4) -> dict[str, Any]:
    """The whole path with the scripted stand-in model, in a folder of its own: it reviews the sixty original lists and
    their variants, and the scoring compares the two. Its numbers mean nothing; it shows that every step runs."""
    variant_cases = cases(folder / "variants")
    wanted = {case["base_id"] for case in variant_cases}
    originals = [case for case in build_cases(load_rules(), "test") if case["case_id"] in wanted]
    (folder / "originals").mkdir(parents=True, exist_ok=True)
    (folder / "originals" / "cases.jsonl").write_text("".join(json.dumps(case) + "\n" for case in originals), encoding="utf-8")
    for name, chosen, set_name in (("originals", originals, "test"), ("variants", variant_cases, SET)):
        args = argparse.Namespace(data_dir=folder / name, set=set_name, limit=None, workers=workers, systems=None, engine=engine, scripted=True)
        run.step_review(args, run.SCRIPTED, chosen)
    return score(folder / "variants", folder / "originals", folder / "results", run.SCRIPTED)


# --- command line ------------------------------------------------------------------------------------------------------

def main() -> None:
    from .utils import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["build", "review", "status", "score", "dry"])
    parser.add_argument("--data-dir", type=Path, default=FOLDER, help="where the variants and their reviews are (default: data/reliability)")
    parser.add_argument("--base-dir", type=Path, default=BASE, help="where the reviews of the original lists are (default: data/test)")
    parser.add_argument("--outdir", type=Path, default=None, help="default: results/reliability/<model>/prompts-<version>")
    parser.add_argument("--model", default=None)
    parser.add_argument("--limit", type=int, default=None, help="only N variants, spread over the set (for a quick test)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--systems", default=None)
    parser.add_argument("--engine", default="auto", choices=["auto", "langgraph", "plain"])
    parser.add_argument("--scripted", action="store_true", help="dry run with the scripted stand-in model")
    args = parser.parse_args()
    args.set = SET
    if args.step == "dry":
        if args.data_dir.resolve() == FOLDER.resolve():
            raise SystemExit("Give the dry run a folder of its own: --data-dir dryrun/reliability")
        result = dry_run(args.data_dir, args.engine, args.workers)
        print(f"{result['model']}. {result['completeness']}\nReport: {result['report']}")
        return
    variant_cases = cases(args.data_dir)
    if args.step == "build":
        print(f"{len(variant_cases)} variants in {args.data_dir / 'cases.jsonl'}")
        return
    if args.step == "score":
        result = score(args.data_dir, args.base_dir, args.outdir, args.model)
        print(f"{result['model']}. {result['completeness']}\n")
        print(result["tables"]["summary"].to_string(index=False))
        print(f"\nReport: {result['report']}")
        return
    model = run.model_name(args.scripted)
    if args.step == "review":
        if not args.scripted and args.data_dir.resolve() == FOLDER.resolve():
            held = closed(model, args.base_dir)
            if held:
                raise run.Halt(f"\nSTOPPED: the reliability lists are test-set lists written another way, and {held}.", run.EXIT_STOPPED)
        try:
            run.step_review(args, model, variant_cases)
        except SystemExit:
            run.step_status(args, model, variant_cases)
            raise
    left = run.step_status(args, model, variant_cases)
    if left and args.step != "status":
        raise run.Halt(f"\nNOT FINISHED: {left} reviews still to do, because some calls failed. Run this step again: it "
                       "redoes only what is missing.", run.EXIT_UNFINISHED)


def cli() -> None:
    try:
        main()
    except run.Halt as halt:
        sys.stdout.flush()
        print(halt.code, file=sys.stderr, flush=True)
        raise SystemExit(halt.exit_code) from None


if __name__ == "__main__":
    cli()
