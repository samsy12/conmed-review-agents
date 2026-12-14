"""Reliability without an answer key: the variants change one thing each, and the scoring never reads the key."""

import json

import pandas as pd
import pytest

from conmed import agents, reliability, run
from conmed.agents import SYSTEMS, make_reviewer
from conmed.cases import fingerprint, shown
from conmed.fakes import ScriptedConmedLLM
from conmed.utils import load_jsonl

MODEL = "model-under-test"


@pytest.fixture(scope="module")
def variants():
    return reliability.build()


@pytest.fixture(scope="module")
def originals(test_cases, variants):
    wanted = {v["base_id"] for v in variants}
    return {c["case_id"]: c for c in test_cases if c["case_id"] in wanted}


def body(med):
    return med["text"].split(". ", 1)[1]


def stored(case, review, system):
    return {"case_id": case["case_id"], "case_hash": fingerprint(case), "nct_id": case["nct_id"], "system": system, "model": MODEL,
            "status": "ok", "prompt_version": agents.PROMPT_VERSION, "decision": review.decision, "medications": review.medications}


def reviews_by(model, cases, inputs):
    return [stored(case, make_reviewer(system, model)(*inputs[case["nct_id"]], shown(case)), system) for case in cases for system in SYSTEMS]


@pytest.fixture(scope="module")
def faulty_reviews(variants, originals, rules, inputs):
    """The stand-in with its planted mistakes reviews the originals and the variants. Its mistakes depend on the case
    id, so it disagrees with itself often: something for the tables to count."""
    everything = list(originals.values()) + variants
    model = ScriptedConmedLLM(everything, rules)
    return reviews_by(model, list(originals.values()), inputs), reviews_by(model, variants, inputs)


# --- the variants --------------------------------------------------------------------------------------------------------

def test_the_variants_are_the_same_on_every_build(variants, originals):
    assert load_jsonl(reliability.FOLDER / "cases.jsonl") == variants, "run: python -m conmed.reliability build"
    assert len(originals) == reliability.SAMPLE == 60 and len(variants) == 240
    assert {r: sum(v["relation"] == r for v in variants) for r in reliability.RELATIONS} == {"repeat": 60, "order": 60, "names": 60, "one_more": 60}
    assert len({v["case_id"] for v in variants}) == 240 and {v["set"] for v in variants} == {reliability.SET}
    assert len({c["nct_id"] for c in originals.values()}) == 20       # every test trial has a list among them


def test_the_lists_are_a_fixed_draw_with_every_kind_in_proportion(test_cases, originals):
    kinds = {kind: sum(c["kind"] == kind for c in originals.values()) for kind in ("prohibited", "near_miss", "missing", "clean", "discretion")}
    assert kinds == {"prohibited": 22, "near_miss": 21, "missing": 9, "clean": 7, "discretion": 1}   # 124, 120, 49, 40 and 3 of 336
    assert [c["case_id"] for c in reliability.sample(test_cases)] == [c["case_id"] for c in reliability.sample(list(reversed(test_cases)))][::-1]


def test_each_variant_changes_one_thing(variants, originals, cat):
    for variant in variants:
        base = originals[variant["base_id"]]
        head = base["text"].split("\n")[:reliability.HEADER_LINES]
        assert variant["text"].split("\n")[:reliability.HEADER_LINES] == head          # the participant and the dates are untouched
        assert variant["reference_date"] == base["reference_date"] and variant["nct_id"] == base["nct_id"]
        kept = {int(new): old for new, old in variant["line_map"].items() if old}
        assert sorted(kept.values()) == [m["line"] for m in base["medications"]]         # every original line is there once
        old_body = {m["line"]: body(m) for m in base["medications"]}
        new_body = {m["line"]: body(m) for m in variant["medications"]}
        assert [m["line"] for m in variant["medications"]] == list(range(1, len(variant["medications"]) + 1))
        relation = variant["relation"]
        if relation == "repeat":
            assert variant["text"] == base["text"]
        if relation == "order":
            assert list(kept.values()) != sorted(kept.values()) and all(new_body[new] == old_body[old] for new, old in kept.items())
        if relation == "one_more":
            added = [int(new) for new, old in variant["line_map"].items() if not old]
            assert len(added) == 1 and len(variant["medications"]) == len(base["medications"]) + 1
            assert all(new_body[new] == old_body[old] for new, old in kept.items())
            assert [old for _, old in sorted(kept.items())] == sorted(kept.values())     # the others keep their order
            product = cat.by_key[variant["medications"][added[0] - 1]["product"]]
            assert product["background"] and product["key"] not in {m["product"] for m in base["medications"]}
        if relation == "names":
            assert list(kept) == list(kept.values()) and variant["renamed_lines"]
            for new, old in kept.items():
                before, after = base["medications"][old - 1], variant["medications"][new - 1]
                assert after["product"] == before["product"]
                if old in variant["renamed_lines"]:
                    assert after["written"] != before["written"] and new_body[new] != old_body[old]
                    assert after["written"] in cat.names_of(cat.by_key[after["product"]])
                    assert cat.by_key[after["product"]] in cat.find(new_body[new])        # the lookup tool finds the same product
                    rest = old_body[old][len(before["written"]):]
                    assert new_body[new].endswith(rest.split(", given")[-1] if after["status"] == "single" else rest)
                else:
                    assert new_body[new] == old_body[old]


def test_another_name_is_a_name_of_the_same_product(cat):
    import random

    rng = random.Random(1)
    prednisone, cream, fish_oil = cat.by_key["prednisone (oral)"], cat.by_key["hydrocortisone (topical)"], cat.by_key["omega-3 fatty acids (oral)"]
    assert reliability.other_name("Deltasone", prednisone, rng) == "prednisone"
    assert reliability.other_name("Deltasone (prednisone)", prednisone, rng) == "prednisone"
    assert reliability.other_name("prednisone", prednisone, rng) == "Deltasone"
    assert reliability.other_name("prednison", prednisone, rng) == "Deltasone"          # a misspelling
    assert reliability.other_name("hydrocortisone 1% cream", cream, rng) is None         # the name carries the strength
    assert reliability.other_name(fish_oil["generic"], fish_oil, rng) is None            # no other name to give


def test_the_key_moves_with_the_lines(variants, originals):
    """Only the stand-in model of the dry run reads these fields, but they must be right for it."""
    for variant in variants:
        base = originals[variant["base_id"]]
        for new, old in variant["line_map"].items():
            entry = variant["expected"][int(new) - 1]
            assert entry["line"] == int(new)
            assert entry["status"] == (base["expected"][old - 1]["status"] if old else "ok")
        assert variant["decision"] == base["decision"]
        target = {int(new) for new, old in variant["line_map"].items() if old and old == base["target_line"]}
        assert variant["target_line"] == (target.pop() if target else 0)


# --- the scoring ------------------------------------------------------------------------------------------------------------

def test_a_model_that_makes_no_mistakes_agrees_with_itself_on_every_variant(variants, originals, rules, inputs):
    flawless = ScriptedConmedLLM(list(originals.values()) + variants, rules, faults=False)
    table = reliability.pairs(variants, reviews_by(flawless, variants, inputs), reviews_by(flawless, list(originals.values()), inputs),
                              MODEL, agents.PROMPT_VERSION)
    assert len(table) == 240 * 3 and table["same_decision"].all() and table["every_line_same"].all() and (table["direction"] == 0).all()
    assert set(table[table["relation"] == "one_more"]["added_status"]) == {"ok"}
    assert int(table["lines"].sum()) == 3 * 4 * sum(len(c["medications"]) for c in originals.values())


def test_the_scoring_never_reads_the_answer_key(variants, faulty_reviews):
    """Every right answer in the case files is replaced by a wrong one, and no number moves."""
    base_reviews, variant_reviews = faulty_reviews
    honest = reliability.pairs(variants, variant_reviews, base_reviews, MODEL, agents.PROMPT_VERSION)
    wrong = {"ok": "prohibited", "prohibited": "ok", "needs_review": "ok"}
    scrambled = [{**v, "expected": [{**e, "status": wrong[e["status"]], "criterion": "E99", "why": "", "missing": ""} for e in v["expected"]],
                  "decision": "clear" if v["decision"] != "clear" else "violation", "kind": "clean", "sub_kind": "", "rule_id": "",
                  "criterion": "", "target_line": 0, "decoy_line": 0,
                  "medications": [{**m, "classes": [], "ingredients": [], "indication": ""} for m in v["medications"]]} for v in variants]
    blind = reliability.pairs(scrambled, variant_reviews, base_reviews, MODEL, agents.PROMPT_VERSION)
    pd.testing.assert_frame_equal(honest, blind)
    assert not honest["same_decision"].all()                       # the stand-in does disagree with itself, so there is something to move
    one, two = reliability.tables(honest, list(SYSTEMS)), reliability.tables(blind, list(SYSTEMS))
    for name in one:
        pd.testing.assert_frame_equal(one[name], two[name])


def review_row(case, system, statuses, decision):
    meds = [{"line": m["line"], "status": statuses.get(m["line"], "ok")} for m in case["medications"]]
    return {"case_id": case["case_id"], "case_hash": fingerprint(case), "nct_id": case["nct_id"], "system": system, "model": MODEL,
            "status": "ok", "prompt_version": agents.PROMPT_VERSION, "decision": decision, "medications": meds}


def test_counts_can_be_checked_by_hand(variants, originals):
    """One list, one system. Original: line 2 prohibited (violation). Reordered: the same line, where it now stands
    (same). One more: nothing flagged (clear, so less strict: an inconsistency). Other names: line 2 sent to a person and
    another line flagged prohibited (violation again: same decision, two lines not the same)."""
    base = next(c for c in originals.values() if len(c["medications"]) >= 5)
    mine = {v["relation"]: v for v in variants if v["base_id"] == base["case_id"]}
    moved = next(int(new) for new, old in mine["order"]["line_map"].items() if old == 2)
    base_reviews = [review_row(base, "team", {2: "prohibited"}, "violation")]
    variant_reviews = [review_row(mine["repeat"], "team", {2: "prohibited"}, "violation"),
                       review_row(mine["order"], "team", {moved: "prohibited"}, "violation"),
                       review_row(mine["one_more"], "team", {}, "clear"),
                       review_row(mine["names"], "team", {2: "needs_review", 4: "prohibited"}, "violation")]
    table = reliability.pairs(list(mine.values()), variant_reviews, base_reviews, MODEL, agents.PROMPT_VERSION).set_index("relation")
    n = len(base["medications"])
    assert list(table["lines"]) == [n, n, n, n]
    assert (table.loc["repeat", "same_decision"], table.loc["repeat", "lines_same"], table.loc["repeat", "direction"]) == (True, n, 0)
    assert (table.loc["order", "same_decision"], table.loc["order", "lines_same"]) == (True, n)
    assert (table.loc["one_more", "same_decision"], table.loc["one_more", "direction"], table.loc["one_more", "lines_same"],
            table.loc["one_more", "added_status"]) == (False, -1, n - 1, "ok")
    assert (table.loc["names", "same_decision"], table.loc["names", "lines_same"], table.loc["names", "every_line_same"]) == (True, n - 2, False)
    result = reliability.tables(table.reset_index(), ["team"])
    summary = result["summary"].set_index("Variant")
    assert summary.loc["One more everyday medication", "Variant less strict"] == 1 and summary.loc["The same list again", "Lists"] == 1
    assert summary.loc["Other names for the same products", "Lines the same"] == f"{n - 2} of {n}"
    assert result["one_more"].iloc[0]["Decision less strict than for the original"] == 1
    change = result["changes"].iloc[0]
    assert (change["Decision for the original"], change["Decision for the variant"], change["One more everyday medication"],
            change["The same list again"]) == ("violation", "clear", 1, 0)


def test_only_reviews_with_the_same_prompts_and_model_are_compared(variants, originals):
    base = next(iter(originals.values()))
    repeat = next(v for v in variants if v["base_id"] == base["case_id"] and v["relation"] == "repeat")
    now = review_row(repeat, "team", {}, "clear")
    for stale in ({"prompt_version": "2020-01-01"}, {"model": "another-model"}, {"status": "error"}):
        table = reliability.pairs([repeat], [now], [{**review_row(base, "team", {}, "clear"), **stale}], MODEL, agents.PROMPT_VERSION)
        assert table.empty
    assert len(reliability.pairs([repeat], [now], [review_row(base, "team", {}, "clear")], MODEL, agents.PROMPT_VERSION)) == 1
    changed_list = {**now, "case_hash": "made-on-another-list"}
    assert reliability.pairs([repeat], [changed_list], [review_row(base, "team", {}, "clear")], MODEL, agents.PROMPT_VERSION).empty
    # the original's review must have been made on the list the variant was written from
    assert repeat["base_hash"] == fingerprint(base) == fingerprint(repeat)
    earlier_list = {**review_row(base, "team", {}, "clear"), "case_hash": "an-earlier-version-of-the-list"}
    assert reliability.pairs([repeat], [now], [earlier_list], MODEL, agents.PROMPT_VERSION).empty


def test_committed_reliability_results_can_be_rescored(tmp_path, variants, originals, faulty_reviews):
    """`python -m conmed.evaluate --rescore` rebuilds every result folder, and hands a reliability folder to this module."""
    from conmed import evaluate

    base_reviews, variant_reviews = faulty_reviews
    data = tmp_path / "data"
    for name, cases, reviews in (("reliability", variants, variant_reviews), ("test", list(originals.values()), base_reviews)):
        (data / name).mkdir(parents=True)
        (data / name / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cases))
        (data / name / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in reviews))
    out = tmp_path / "results" / "reliability" / "m" / "prompts-x"
    first = reliability.score(data / "reliability", data / "test", out)["tables"]["summary"]
    assert json.loads((out / "run.json").read_text()) == {"set": "reliability", "model": MODEL, "prompt_version": agents.PROMPT_VERSION}
    kept = (out / "summary.csv").read_text()
    (out / "summary.csv").write_text("gone")
    assert evaluate.rescore(tmp_path / "results", data) == [out]
    assert (out / "summary.csv").read_text() == kept and len(first) == 12


def test_the_variants_wait_for_a_complete_test_run(tmp_path, test_cases, monkeypatch):
    """They are test-set lists written another way, so a real model sees them only after the test run."""
    from conmed import audit

    monkeypatch.setattr(run, "FREEZE", tmp_path / "data" / "test" / "freeze.json")
    monkeypatch.setattr(audit, "RESULT", tmp_path / "rule_audit.json")
    monkeypatch.setattr(run, "dev_gate", lambda data_dir=None: None)
    base_dir = tmp_path / "data" / "test"
    assert "the test set is closed: the prompts and the code have not been frozen" in reliability.closed(MODEL, base_dir)
    run.step_freeze()
    assert reliability.closed(MODEL, base_dir) == "the test run is not complete (1008 of 1008 reviews are still to do)"
    rows = [{"case_id": c["case_id"], "case_hash": fingerprint(c), "system": s, "model": MODEL, "status": "ok",
             "prompt_version": agents.PROMPT_VERSION} for c in test_cases for s in SYSTEMS]
    (base_dir / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows[:-5]))
    assert reliability.closed(MODEL, base_dir) == "the test run is not complete (5 of 1008 reviews are still to do)"
    (base_dir / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert reliability.closed(MODEL, base_dir) is None
    assert "the test run is not complete" in reliability.closed("another-model", base_dir)


def test_dry_run_end_to_end(tmp_path, variants, originals, faulty_reviews, monkeypatch):
    base_reviews, variant_reviews = faulty_reviews
    data, base = tmp_path / "reliability", tmp_path / "test"
    for folder, cases, reviews in ((data, variants, variant_reviews), (base, list(originals.values()), base_reviews)):
        folder.mkdir()
        (folder / "cases.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cases))
        (folder / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in reviews))
    result = reliability.score(data, base, tmp_path / "out")
    assert result["completeness"] == "Variants: 240 of 60 lists, 720 comparisons. Complete."
    report = result["report"].read_text()
    for part in ("**No answer key is used here.**", "Table 1. The same list, written another way", "Table 2. The decisions that changed",
                 "Table 3. One more medication.", "Consistency is not correctness", "must not be used for patient care"):
        assert part in report, part
    summary = result["tables"]["summary"]
    assert len(summary) == 12 and set(summary["Lists"]) == {60} and list(summary["Variant"][:4]) == list(reliability.RELATIONS.values())
    for name in ("summary", "changes", "one_more", "pairs"):
        assert (tmp_path / "out" / f"{name}.csv").stat().st_size > 0
    again = reliability.score(data, base, tmp_path / "out")          # scoring twice gives the same tables
    pd.testing.assert_frame_equal(result["tables"]["summary"], again["tables"]["summary"])
    (data / "reviews.jsonl").write_text("".join(json.dumps(r) + "\n" for r in variant_reviews[:-3]))
    assert "INCOMPLETE: 3 of 720 comparisons are missing a review." in reliability.score(data, base, tmp_path / "out2")["completeness"]
