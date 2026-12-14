"""The drug reference: names resolve to the right product, and the facts the answer key rests on are in it."""

import pytest

from conmed.knowledge import catalog


def one(cat, text):
    found = cat.find(text)
    assert len(found) == 1, f"{text!r} -> {[p['key'] for p in found]}"
    return found[0]


def test_brands_generics_and_misspellings_find_the_product(cat):
    assert one(cat, "Coumadin 5 mg daily")["ingredients"] == ["warfarin"]
    assert one(cat, "warfarin 5 mg")["key"] == one(cat, "Coumadin")["key"]
    product = next(p for p in cat.products if p["typos"])
    assert one(cat, product["typos"][0])["key"] == product["key"]
    assert cat.find("zzz-not-a-drug 5 mg") == []


def test_words_about_the_form_pick_the_right_product_of_one_ingredient(cat):
    assert one(cat, "hydrocortisone 20 mg by mouth every morning")["route"] == "oral"
    assert one(cat, "hydrocortisone 1% cream to the rash")["route"] == "topical"
    assert one(cat, "Flonase nasal spray, 1 spray each nostril")["route"] == "intranasal"
    assert not cat.is_systemic("intranasal") and not cat.is_systemic("topical") and not cat.is_systemic("intra-articular")
    assert cat.is_systemic("oral") and cat.is_systemic("subcutaneous")


def test_a_name_whose_words_come_in_another_order_is_found(cat):
    """Round 1: the medication agent asked for "flu vaccine nasal spray" and the reference, which knew
    "nasal spray flu vaccine", found nothing."""
    assert one(cat, "flu vaccine nasal spray")["key"] == one(cat, "nasal spray flu vaccine")["key"] == one(cat, "FluMist")["key"]
    assert cat.find("flu vaccine") == []          # not enough to tell the nasal spray from the shot: nothing is guessed
    assert cat.find("spray nasal") == []
    assert one(cat, "Coumadin tablets 5 mg")["ingredients"] == ["warfarin"]   # a name found as written still wins


def test_ingredient_names_are_compared_as_the_reference_writes_them(cat):
    assert cat.canonical(["metoprolol succinate"]) == cat.canonical(["Toprol XL"]) == ["metoprolol"]
    assert cat.canonical(["mycophenolate mofetil"]) == ["mycophenolate"] and cat.canonical(["triamcinolone acetonide"]) == ["triamcinolone"]
    assert cat.canonical(["Paxlovid"]) == cat.canonical(["ritonavir", "nirmatrelvir", "Ritonavir "])[::-1] == ["nirmatrelvir", "ritonavir"]
    assert cat.canonical(["Zorblax", "", "warfarin"]) == ["zorblax", "warfarin"]     # unknown names are kept as written
    assert all(cat.canonical(p["ingredients"]) == p["ingredients"] for p in cat.products)


def test_prednisone_equivalents_follow_the_published_table(cat):
    # 5 mg prednisone = 4 mg methylprednisolone = 0.75 mg dexamethasone = 20 mg hydrocortisone
    assert cat.prednisone_equivalent("prednisone", 10) == 10
    assert cat.prednisone_equivalent("methylprednisolone", 8) == 10
    assert cat.prednisone_equivalent("dexamethasone", 0.75) == 5
    assert cat.prednisone_equivalent("hydrocortisone", 20) == 5
    assert cat.prednisone_equivalent("warfarin", 5) is None


def test_fda_rows_carry_system_role_and_strength(cat):
    assert {"system": "CYP3A", "role": "inhibitor", "strength": "strong"} in cat.fda_rows("itraconazole")
    assert {"system": "CYP3A", "role": "inducer", "strength": "strong"} in cat.fda_rows("rifampin")
    assert any(r["system"] == "CYP3A" and r["strength"] == "moderate" for r in cat.fda_rows("diltiazem"))
    assert cat.fda_rows("atorvastatin") == [] and cat.fda_checked("atorvastatin")   # looked up; FDA lists no row
    assert all(r["role"] in ("inhibitor", "inducer") and r["strength"] in ("strong", "moderate", "weak", "")
               for entry in cat.ingredients.values() for r in entry["fda_table"])


def test_every_product_is_complete_and_every_ingredient_belongs_to_one(cat):
    keys = [p["key"] for p in cat.products]
    assert len(keys) == len(set(keys))
    for product in cat.products:
        assert product["ingredients"] and product["route"] and product["classes"] and product["kind"] in ("drug", "supplement", "vaccine")
        assert product["sigs"], product["key"]
        assert all(name in cat.ingredients for name in product["ingredients"])
    used = {name for p in cat.products for name in p["ingredients"]}
    assert set(cat.ingredients) == used
    assert cat.data["sources"], "the reference must say where its facts come from"


def test_no_name_points_at_two_different_ingredients(cat):
    """A brand or a misspelling that matched two unrelated products would make the answer key ambiguous."""
    seen = {}
    for product in cat.products:
        for name in set(n.lower() for n in cat.names_of(product)) - set(product["ingredients"]):
            other = seen.setdefault(name, product)
            assert other["ingredients"] == product["ingredients"], f"{name!r}: {other['key']} and {product['key']}"


def test_catalog_is_cached():
    assert catalog() is catalog()


@pytest.mark.parametrize("vaccine,live", [("M-M-R II", True), ("Varivax", True), ("FluMist", True), ("Shingrix", False),
                                          ("Fluzone High-Dose", False), ("Comirnaty", False)])
def test_live_and_non_live_vaccines_are_told_apart(cat, vaccine, live):
    product = one(cat, vaccine)
    assert ("live_vaccine" in product["classes"]) is live
    assert ("non_live_vaccine" in product["classes"]) is not live
