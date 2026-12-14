"""The case generator: the same cases on every build, and an answer key that code can recompute from the rules."""

import json
import re
from collections import Counter

from conmed.cases import CLEAN_PER_TRIAL, KINDS, RIGHT_DECISION, build_cases
from conmed.rules import Med, apply_trial, decide


def test_generation_is_the_same_on_every_build(rules, dev_cases, test_cases):
    assert json.dumps(build_cases(rules, "dev")) == json.dumps(dev_cases)
    assert json.dumps(build_cases(rules, "test")) == json.dumps(test_cases)


def test_set_sizes_are_pinned(dev_cases, test_cases):
    """A change to the rules, the reference or the generator that moves these numbers must be made on purpose."""
    assert Counter(c["kind"] for c in dev_cases) == {"prohibited": 51, "near_miss": 53, "clean": 20, "missing": 16, "discretion": 3}
    assert Counter(c["kind"] for c in test_cases) == {"prohibited": 124, "near_miss": 120, "clean": 40, "missing": 49, "discretion": 3}
    assert (len({c["nct_id"] for c in dev_cases}), len({c["nct_id"] for c in test_cases})) == (10, 20)


def test_no_trial_is_in_both_sets(dev_cases, test_cases):
    assert not {c["nct_id"] for c in dev_cases} & {c["nct_id"] for c in test_cases}
    ids = [c["case_id"] for c in dev_cases + test_cases]
    assert len(ids) == len(set(ids))


def test_answer_key_is_what_the_rules_give_for_every_line(rules, cat, dev_cases, test_cases):
    """Recompute every expected status from the rule specs, independently of the generator's own bookkeeping."""
    for case in dev_cases + test_cases:
        trial = rules[case["nct_id"]]
        statuses = []
        for med, expected in zip(case["medications"], case["expected"], strict=True):
            outcome = apply_trial(trial, Med(**med), case["reference_date"], cat)
            assert (outcome.status, outcome.criterion) == (expected["status"], expected["criterion"]), (case["case_id"], med["line"])
            statuses.append(outcome.status)
        assert decide(statuses) == case["decision"] == RIGHT_DECISION[case["kind"]], case["case_id"]


def test_at_most_one_medication_is_planted_and_the_rest_are_unrestricted(dev_cases, test_cases):
    for case in dev_cases + test_cases:
        flagged = [e["line"] for e in case["expected"] if e["status"] != "ok"]
        assert case["kind"] in KINDS
        if case["kind"] in ("prohibited", "discretion", "missing"):
            assert flagged == [case["target_line"]], case["case_id"]
            assert case["expected"][case["target_line"] - 1]["criterion"] == case["criterion"]
        else:
            assert flagged == [], case["case_id"]
        assert bool(case["target_line"]) == bool(case["sub_kind"]) == bool(case["rule_id"]) == (case["kind"] != "clean")


def test_every_rule_is_exercised_and_every_trial_has_clean_lists(rules, dev_cases, test_cases):
    cases = dev_cases + test_cases
    tested = {c["rule_id"] for c in cases if c["rule_id"]}
    assert tested == {r["rule_id"] for t in rules.values() for r in t["rules"]}
    for rule_id in tested:
        kinds = {c["kind"] for c in cases if c["rule_id"] == rule_id}
        assert "prohibited" in kinds or "discretion" in kinds, f"{rule_id} has no case that should be flagged"
    clean = Counter(c["nct_id"] for c in cases if c["kind"] == "clean")
    assert set(clean.values()) == {CLEAN_PER_TRIAL} and set(clean) == set(rules)


def test_the_text_is_the_list_and_gives_nothing_away(cat, dev_cases, test_cases):
    for case in dev_cases + test_cases:
        lines = re.findall(r"^(\d+)\. (.+)$", case["text"], re.M)
        assert [int(n) for n, _ in lines] == [m["line"] for m in case["medications"]] == list(range(1, len(lines) + 1))
        assert 4 <= len(lines) <= 8, case["case_id"]
        assert f"Reference date: {case['reference_date']}. The screening tests, registration or enrollment and the first dose" in case["text"]
        for med, (_, written) in zip(case["medications"], lines):
            assert med["text"] == f"{med['line']}. {written}"
            if cat.by_key[med["product"]]["kind"] != "vaccine":   # a diagnosis on the line would invite disease criteria
                assert med["indication"].lower() not in written.lower(), (case["case_id"], written)
        for word in ("prohibited", "needs_review", "near miss", case["kind"].replace("_", " ") if case["kind"] != "clean" else "planted"):
            assert word not in case["text"].lower(), (case["case_id"], word)


def test_missing_facts_are_said_on_the_line_and_absent_from_the_facts(dev_cases, test_cases):
    for case in dev_cases + test_cases:
        for med in case["medications"]:
            if "dose" in med["missing"]:
                assert med["daily_dose"] is None and "not recorded" in med["text"]
            if "last_date" in med["missing"]:
                assert med["last"] is None and "not recorded" in med["text"]
        if case["kind"] == "missing":
            target = case["medications"][case["target_line"] - 1]
            assert target["missing"] and case["expected"][case["target_line"] - 1]["missing"] in target["missing"]


def test_lists_are_plausible(cat, dev_cases, test_cases):
    for case in dev_cases + test_cases:
        woman = "woman" in case["text"].splitlines()[0]
        products = [cat.by_key[m["product"]] for m in case["medications"]]
        assert len({p["key"] for p in products}) == len(products), case["case_id"]       # no product twice
        assert not (woman and any(p["men_only"] for p in products)), case["case_id"]
        for med in case["medications"]:
            if med["status"] != "ongoing":
                assert med["last"] is None or med["last"] <= case["reference_date"]
            if med["start"] and med["last"]:
                assert med["start"] <= med["last"]


def test_near_misses_cover_the_ways_a_rule_can_fail_to_apply(dev_cases, test_cases):
    kinds = Counter(c["sub_kind"] for c in dev_cases + test_cases if c["kind"] == "near_miss")
    assert set(kinds) == {"named exception", "outside the window", "too short a time",
                          "under the limit, too weak or not systemic", "similar drug, not covered"}
    assert min(kinds.values()) >= 2


# --- facts that are not recorded and do not matter ------------------------------------------------------------------------

def test_half_of_the_lists_have_a_fact_that_is_not_recorded_and_does_not_matter(rules, cat, dev_cases, test_cases):
    """Round 2 showed that "not recorded" stood only on planted medications whose answer was "needs a person", so that
    answer could be read off two words. Now the words also stand where they change nothing."""
    for cases in (dev_cases, test_cases):
        with_one = [c for c in cases if c["decoy_line"]]
        assert 0.4 < len(with_one) / len(cases) < 0.6
        assert {c["kind"] for c in with_one} == set(KINDS)                       # in every kind of case, clean lists too
        for case in with_one:
            decoy = case["medications"][case["decoy_line"] - 1]
            assert case["decoy_line"] != case["target_line"] and decoy["missing"] in (["dose"], ["start_date"])
            assert "not recorded" in decoy["text"] and decoy["status"] == "ongoing"
            assert case["expected"][case["decoy_line"] - 1]["status"] == "ok"
            trial = rules[case["nct_id"]]
            assert apply_trial(trial, Med(**decoy), case["reference_date"], cat).status == "ok"   # with the fact missing
            assert cat.by_key[decoy["product"]].get("background")                # an everyday medication, never a planted kind
        marked = Counter()
        for case in cases:
            for med in case["medications"]:
                if "not recorded" in med["text"]:
                    marked["matters" if med["line"] == case["target_line"] else "does not matter"] += 1
        assert marked["does not matter"] == len(with_one) and marked["matters"] == sum(c["kind"] == "missing" for c in cases)


def test_the_decoys_change_no_other_line_and_no_answer(rules, monkeypatch, dev_cases, test_cases):
    from conmed import cases as generator

    monkeypatch.setattr(generator, "DECOY_SHARE", 0.0)
    for which, cases in (("dev", dev_cases), ("test", test_cases)):
        plain = build_cases(rules, which)
        assert not any(c["decoy_line"] for c in plain) and len(plain) == len(cases)
        for before, after in zip(plain, cases):
            assert {k: v for k, v in before.items() if k not in ("text", "medications", "decoy_line")} == \
                   {k: v for k, v in after.items() if k not in ("text", "medications", "decoy_line")}
            changed = [n for n, (a, b) in enumerate(zip(before["text"].splitlines(), after["text"].splitlines())) if a != b]
            assert changed == ([after["decoy_line"] + 3] if after["decoy_line"] else [])    # four header lines, then the list
            assert [m for m in before["medications"] if m["line"] != after["decoy_line"]] == \
                   [m for m in after["medications"] if m["line"] != after["decoy_line"]]
