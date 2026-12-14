"""Builds data/rules/curated_rules.json: the medication rules of real trials, written out so that code can apply them.

    python scripts/build_rules.py

Each rule comes from one eligibility criterion of a trial in data/trials.jsonl. The criterion was read and written
down as an ordered list of clauses; the first clause that fits a medication decides. The verbatim criterion is stored
beside the clauses so that anyone can check the reading. These specs are the study's answer key. The agents never see
them: they get the criterion text and must work the rule out for themselves.

The readings were drafted with an AI coding assistant. `python -m conmed.audit sheet` writes every rule beside its
criterion (docs/rule_audit_records.md) and a sheet on which a person can confirm or reject each reading; the reports
say whether a person has done so.

A clause has:
  match      which medications it is about: classes_any, ingredients_any, fda (rows of FDA's interaction table),
             systemic (true: oral or injected; false: skin, nose, lung or joint)
  when       conditions: pred_eq_gt / pred_eq_lte (prednisone-equivalent mg a day), daily_dose_gt / daily_dose_lte
             (mg a day), within_days (still taken, or last taken this many days or fewer before the reference
             date), duration_gt_days (taken for longer than this)
  outcome    prohibited, allowed, or review (the criterion leaves it to the sponsor or investigator)
Clauses without within_days apply to medications the participant is still taking.

Only rules that can be read one way are included, and each trial lists what its cases must avoid: kinds of
medication that some other criterion of that trial treats in a way that cannot be settled from a medication list.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from conmed.criteria import eligibility_text, parse_criteria  # noqa: E402
from conmed.trial_facts import extract_facts  # noqa: E402
from conmed.utils import load_jsonl  # noqa: E402

OUT = ROOT / "data" / "rules" / "curated_rules.json"
ABOUT = ("Medication rules of real trials, written out so that code can apply them. Each rule is an ordered list of clauses "
         "read from one eligibility criterion (kept verbatim in criterion_text); the first clause that fits a medication "
         "decides. Built by scripts/build_rules.py, where the format is explained. This file is the study's answer key and "
         "is never shown to the agents.")

GLUCO = {"classes_any": ["glucocorticoid"]}
LOCAL_STEROID = {"match": {**GLUCO, "systemic": False}, "outcome": "allowed", "why": "a steroid that is not taken systemically"}
IMMUNO = {"match": {"classes_any": ["immunosuppressant"]}, "outcome": "prohibited", "why": "an immunosuppressive medication"}


def steroid_over(limit: float, why: str = "") -> dict:
    return {"match": {**GLUCO, "systemic": True}, "when": {"pred_eq_gt": limit}, "outcome": "prohibited",
            "why": why or f"a systemic corticosteroid above {limit:g} mg of prednisone a day or its equivalent"}


def live_vaccine(days: int) -> dict:
    return {"match": {"classes_any": ["live_vaccine"]}, "when": {"within_days": days}, "outcome": "prohibited",
            "why": f"a live vaccine within {days} days"}


def cyp3a(role: str, strengths: list[str]) -> dict:
    return {"match": {"fda": [{"system": "CYP3A", "role": role, "strengths": strengths}]}, "outcome": "prohibited",
            "why": f"a {' or '.join(strengths)} CYP3A {role} in FDA's table"}


TRIALS: list[dict] = []
# The development set, chosen before any model saw a case so that every family of rules (anticoagulants,
# steroids, vaccines, CYP3A, growth factors) appears in both sets. Every other trial is in the test set.
DEV = {"NCT04606446", "NCT05521698", "NCT06866964", "NCT06172478", "NCT02830724", "NCT04977453", "NCT06239194",
       "NCT07297667", "NCT05665361", "NCT05287945"}


def trial(nct: str, rules: list[dict], avoid_classes: list[str] = (), avoid_ingredients: list[str] = (),
          include_ingredients: list[str] = (), note: str = "") -> None:
    """avoid_classes and avoid_ingredients keep kinds of medication out of this trial's cases (see the module text).
    "glucocorticoid:local" means steroids for skin, nose, lung or joint; "aspirin:325" means that dose only.
    include_ingredients lets a named ingredient back in. Medicines for infections never appear as an allowed
    medication unless they are included here, because most trials also have a criterion about active infection."""
    TRIALS.append({"nct": nct, "set": "dev" if nct in DEV else "test", "avoid_classes": list(avoid_classes),
                   "avoid_ingredients": list(avoid_ingredients), "include_ingredients": list(include_ingredients),
                   "note": note, "rules": rules})


def rule(criterion: str, must_contain: str, label: str, clauses: list[dict], look_alikes: list[str] = ()) -> dict:
    """look_alikes: products (catalog keys) that resemble what the rule forbids but that it does not cover."""
    return {"criterion": criterion, "must_contain": must_contain, "label": label, "clauses": clauses,
            "look_alikes": list(look_alikes)}


STEROIDS_ELSEWHERE = "another criterion ties steroids or immunosuppressants to a disease or a discretion clause"
LOW_WARFARIN = "low-dose warfarin (1 mg a day) is left out: whether it counts as therapeutic anticoagulation can be argued"
TYPHOID = "typhoid vaccine, live oral"
LIVE_VIRUS = "the criterion says live virus vaccine, and the oral typhoid vaccine is a live bacterial one, so it is left out"

# ---------------------------------------------------------------------------------------------------- anticoagulants
trial("NCT04104607", [
    rule("E10", "Therapeutic anticoagulation", "therapeutic anticoagulation", [
        {"match": {"classes_any": ["anticoagulant"]}, "outcome": "prohibited", "why": "therapeutic anticoagulation"}],
         look_alikes=["aspirin (oral)", "clopidogrel (oral)"]),
], avoid_ingredients=["warfarin:1"], note=LOW_WARFARIN)
trial("NCT04606446", [
    rule("E6", "low molecular weight heparin is allowed", "therapeutic anticoagulation with exceptions", [
        {"match": {"classes_any": ["low_molecular_weight_heparin"]}, "outcome": "allowed", "why": "low molecular weight heparin is allowed"},
        {"match": {"classes_any": ["vitamin_k_antagonist", "factor_xa_inhibitor"]}, "outcome": "review",
         "why": "may be allowed following discussion with the Sponsor"},
        {"match": {"classes_any": ["anticoagulant"]}, "outcome": "prohibited", "why": "therapeutic anticoagulation"}],
         look_alikes=["aspirin (oral)"]),
], avoid_ingredients=["warfarin:1"], note=LOW_WARFARIN)
trial("NCT05521698", [
    rule("E2", "Coumarin derivative", "coumarin anticoagulants only", [
        {"match": {"classes_any": ["vitamin_k_antagonist"]}, "outcome": "prohibited", "why": "a coumarin derivative anticoagulant"}]),
], avoid_ingredients=["finasteride"], note="E1 excludes 5-alpha reductase inhibitors taken within 6 months, so finasteride is left out")
trial("NCT06866964", [
    rule("E3", "anticoagulation or antiplatelet", "anticoagulant or antiplatelet therapy", [
        {"match": {"classes_any": ["nsaid"]}, "outcome": "allowed", "why": "NSAID use for pain is allowed"},
        {"match": {"classes_any": ["anticoagulant", "antiplatelet"]}, "outcome": "prohibited",
         "why": "anticoagulant or antiplatelet therapy"}]),
], avoid_ingredients=["warfarin:1", "aspirin"],
   note=LOW_WARFARIN.replace("therapeutic anticoagulation", "anticoagulation therapy")
        + "; aspirin is left out because it is both an antiplatelet drug and an NSAID, and E3 treats the two differently")
trial("NCT05519241", [
    rule("E7", "medications that affect coagulation", "medications that affect coagulation", [
        {"match": {"ingredients_any": ["aspirin"]}, "when": {"daily_dose_lte": 81}, "outcome": "allowed", "why": "aspirin 81 mg once daily is allowed"},
        {"match": {"ingredients_any": ["aspirin"]}, "outcome": "prohibited", "why": "aspirin above 81 mg a day"},
        {"match": {"classes_any": ["anticoagulant"]}, "outcome": "prohibited", "why": "an anticoagulant named in the criterion"}]),
], avoid_classes=["nsaid", "p2y12_inhibitor", "antibiotic"], avoid_ingredients=["omega-3 fatty acids"],
   note="NSAIDs are allowed only if stopped the day before therapy; other antiplatelets are not named; E9 concerns antibiotics for an infection; "
        "fish oil is left out because E7's class is open (\"medications that affect coagulation, such as\") and fish oil can be counted in it")

# --------------------------------------------------------------------------- warfarin and CYP3A4 (cabozantinib trial)
trial("NCT03866382", [
    rule("I30", "No concomitant treatment with warfarin", "warfarin", [
        {"match": {"ingredients_any": ["warfarin"]}, "when": {"daily_dose_lte": 1}, "outcome": "allowed", "why": "low-dose warfarin (1 mg a day or less) is permitted"},
        {"match": {"ingredients_any": ["warfarin"]}, "outcome": "prohibited", "why": "warfarin above 1 mg a day"},
        {"match": {"classes_any": ["factor_xa_inhibitor", "direct_thrombin_inhibitor", "low_molecular_weight_heparin"]},
         "outcome": "allowed", "why": "thrombin and factor Xa inhibitors and low molecular weight heparin are permitted"}],
         look_alikes=["aspirin (oral)"]),
    rule("I31", "strong CYP3A4 inducers", "strong CYP3A4 inducers and inhibitors", [
        {"match": {"ingredients_any": ["dexamethasone", "phenytoin", "carbamazepine", "rifampin", "phenobarbital", "st. john's wort"]},
         "outcome": "prohibited", "why": "named in the criterion as a strong CYP3A4 inducer"},
        cyp3a("inducer", ["strong"]), cyp3a("inhibitor", ["strong"])]),
], avoid_classes=["glucocorticoid", "immunosuppressant", "antibiotic", "antiviral"], avoid_ingredients=["primidone", "finasteride"],
   include_ingredients=["dexamethasone", "clarithromycin", "azithromycin", "rifampin", "fluconazole"],
   note=STEROIDS_ELSEWHERE + "; antibiotic courses raise the infection criterion; primidone turns into phenobarbital, which I31 names; "
        "finasteride is left out because I26 restricts hormonal therapy without saying which")

# ------------------------------------------------------------------------- corticosteroids and immunosuppressants
trial("NCT05361798", [
    rule("E4", "Live vaccine therapies", "live vaccine within 30 days", [live_vaccine(30)]),
    rule("E9", "systemic corticosteroids (>10 mg daily prednisone equivalent)", "systemic steroids above 10 mg or immunosuppressants", [
        LOCAL_STEROID, steroid_over(10), IMMUNO]),
], avoid_classes=["anticoagulant", "growth_factor"], avoid_ingredients=["finasteride"],
   note="I10 sets clotting-test limits, I6 forbids growth-factor support, E2 leaves finasteride to the investigator")
trial("NCT06172478", [
    rule("E6", "chronic systemic corticosteroids dosed at >10 mg prednisone", "systemic steroids above 10 mg or immunosuppressants", [
        LOCAL_STEROID, steroid_over(10), IMMUNO]),
])
trial("NCT06764095", [
    rule("E20", "live virus vaccine within 30 days", "live vaccine within 30 days", [live_vaccine(30)]),
    rule("E26", "immunosuppressive medications including but not limited to", "systemic steroids above 10 mg or immunosuppressants", [
        LOCAL_STEROID, steroid_over(10), IMMUNO]),
], avoid_ingredients=[TYPHOID], note=LIVE_VIRUS)
trial("NCT05665361", [
    rule("E8", "systemic corticosteroids at doses equivalent > 10 mg", "systemic steroids above 10 mg or named immunosuppressants", [
        LOCAL_STEROID, steroid_over(10),
        {"match": {"ingredients_any": ["azathioprine", "methotrexate", "mycophenolate", "sirolimus"]}, "outcome": "prohibited", "why": "named in the criterion"},
        {"match": {"classes_any": ["anti_tnf"]}, "outcome": "prohibited", "why": "an anti-TNF agent"}]),
    rule("E12", "strong inhibitors or inducers of CYP3A", "strong CYP3A inhibitors and inducers", [
        cyp3a("inhibitor", ["strong"]), cyp3a("inducer", ["strong"])]),
    rule("E13", "herbal supplements within 14 days", "herbal supplements within 14 days", [
        {"match": {"classes_any": ["herbal_supplement"]}, "when": {"within_days": 14}, "outcome": "prohibited", "why": "a herbal supplement within 14 days"}],
         look_alikes=["omega-3 fatty acids (oral)", "melatonin (oral)", "cholecalciferol (oral)"]),
], avoid_classes=["calcineurin_inhibitor", "antibiotic", "antiviral"], avoid_ingredients=["phenobarbital", "primidone"],
   include_ingredients=["clarithromycin", "azithromycin", "rifampin", "fluconazole"],
   note="E8 names its immunosuppressants, so the ones it does not name are left out; stopped CYP3A drugs are left out because E12 "
        "counts half-lives; phenobarbital is a moderate inducer in FDA's table but a strong one in older references")
trial("NCT07383441", [
    rule("I5", "probiotic supplements", "over-the-counter probiotics", [
        {"match": {"classes_any": ["vitamin_or_mineral"]}, "outcome": "allowed", "why": "vitamin and mineral supplements are permitted"},
        {"match": {"classes_any": ["probiotic"]}, "outcome": "prohibited", "why": "an over-the-counter probiotic supplement"}]),
    rule("I8", "systemic corticosteroids > 10 mg/day", "systemic steroids above 10 mg", [LOCAL_STEROID, steroid_over(10)]),
    rule("I9", "systemic antibiotics within 7 days", "systemic antibiotics within 7 days", [
        {"match": {"classes_any": ["antibiotic"], "systemic": True}, "when": {"within_days": 7}, "outcome": "prohibited",
         "why": "a systemic antibiotic within 7 days"}], look_alikes=["valacyclovir (oral)"]),
], avoid_ingredients=["hydrocortisone"],
   include_ingredients=["amoxicillin", "cephalexin", "nitrofurantoin", "ciprofloxacin", "levofloxacin", "mupirocin", "valacyclovir"],
   note="I7 and I8 treat adrenal replacement doses separately")
trial("NCT07469683", [
    rule("I7", "granulocyte colony-stimulating factor (G-CSF) within 2 weeks", "G-CSF within 14 days", [
        {"match": {"classes_any": ["g_csf"]}, "when": {"within_days": 14}, "outcome": "prohibited", "why": "G-CSF within 2 weeks"}]),
    rule("E3", "chronic systemic corticosteroids or other immunosuppressive therapy within 7 days", "systemic steroids or immunosuppressants within 7 days", [
        LOCAL_STEROID,
        {"match": {"classes_any": ["mineralocorticoid"]}, "outcome": "allowed", "why": "mineralocorticoids are allowed"},
        {"match": {**GLUCO, "systemic": True}, "when": {"within_days": 7, "pred_eq_lte": 10}, "outcome": "review",
         "why": "10 mg of prednisone a day or less may be allowed after approval by the lead institution"},
        {"match": {**GLUCO, "systemic": True}, "when": {"within_days": 7}, "outcome": "prohibited", "why": "a systemic corticosteroid within 7 days"},
        {"match": {"classes_any": ["immunosuppressant"]}, "when": {"within_days": 7}, "outcome": "prohibited", "why": "an immunosuppressant within 7 days"}]),
    rule("E13", "Live vaccine administration within 4 weeks", "live vaccine within 28 days", [live_vaccine(28)]),
    rule("E20", "antiplatelet agents (e.g., clopidogrel)", "therapeutic anticoagulants and antiplatelet agents", [
        {"match": {"ingredients_any": ["aspirin"]}, "when": {"daily_dose_lte": 100}, "outcome": "allowed", "why": "low-dose aspirin (100 mg a day or less) is acceptable"},
        {"match": {"classes_any": ["factor_xa_inhibitor", "direct_thrombin_inhibitor"]}, "outcome": "prohibited", "why": "a thrombin or factor Xa inhibitor at a therapeutic dose"},
        {"match": {"classes_any": ["p2y12_inhibitor"]}, "outcome": "prohibited", "why": "an antiplatelet agent"}]),
], avoid_classes=["low_molecular_weight_heparin", "vitamin_k_antagonist", "non_live_vaccine", "erythropoiesis_stimulating_agent"],
   avoid_ingredients=["aspirin:325", "clarithromycin", "itraconazole", "ketoconazole", "voriconazole", "carbamazepine", "phenytoin", "rifampin",
                      "st. john's wort", "ritonavir", "phenobarbital", "primidone"],
   include_ingredients=["fludrocortisone"],
   note="E17 and E18 exclude potent CYP3A4 drugs only if they cannot be stopped; E20 sets conditions for heparins; E13 restricts COVID vaccines")
trial("NCT02830724", [
    rule("E2", "Concurrent systemic steroid therapy", "any systemic steroid", [
        LOCAL_STEROID,
        {"match": {**GLUCO, "systemic": True}, "outcome": "prohibited", "why": "concurrent systemic steroid therapy"}]),
], avoid_classes=["immunosuppressant"], avoid_ingredients=["hydrocortisone"],
   note="E5 ties immunosuppressants to autoimmune disease; replacement hydrocortisone is left out because most protocols except it")
trial("NCT07106827", [
    rule("E5", "chronic systemic steroid or immunosuppressive therapy", "chronic systemic steroids or immunosuppressants", [
        LOCAL_STEROID,
        {"match": {**GLUCO, "systemic": True}, "outcome": "prohibited", "why": "chronic systemic steroid therapy"}, IMMUNO]),
], avoid_ingredients=["hydrocortisone"], note="replacement hydrocortisone is left out because most protocols except it")
trial("NCT07737925", [
    rule("E2", "chronic systemic corticosteroid therapy (prednisone dose >10 mg per day", "systemic steroids above 10 mg or immunosuppressants", [
        LOCAL_STEROID, steroid_over(10), IMMUNO]),
], avoid_classes=["antibiotic"], note="E7 concerns antibiotics for an infection; stopped steroids are left out because the tapering clause can be read two ways")
trial("NCT04977453", [
    rule("E9", "chronic systemic steroid therapy or any other form of immunosuppressive medications within 2 weeks", "systemic steroids or immunosuppressants within 14 days", [
        LOCAL_STEROID,
        {"match": {**GLUCO, "systemic": True}, "when": {"within_days": 14}, "outcome": "prohibited", "why": "systemic steroid therapy within 2 weeks"},
        {"match": {"classes_any": ["immunosuppressant"]}, "when": {"within_days": 14}, "outcome": "prohibited", "why": "an immunosuppressant within 2 weeks"}]),
    rule("E12", "live, attenuated vaccine within 4 weeks", "live vaccine within 28 days", [live_vaccine(28)]),
], avoid_ingredients=["hydrocortisone"], note="replacement hydrocortisone is left out because most protocols except it")
trial("NCT07218913", [
    rule("E3", "greater than prednisone 5 mg daily for longer than 21 days", "chronic steroids above 5 mg for more than 21 days", [
        {"match": {**GLUCO, "systemic": True}, "when": {"pred_eq_gt": 5, "duration_gt_days": 21}, "outcome": "prohibited",
         "why": "more than 5 mg of prednisone a day for longer than 21 days"}]),
], avoid_classes=["glucocorticoid:local", "nsaid", "macrolide", "salicylate"], note="E4 excludes other ototoxic drugs without listing them; E3 does not say how to count local steroids")
trial("NCT06770582", [
    rule("I21", "No live vaccine administered within 30 days", "live vaccine within 30 days", [live_vaccine(30)]),
    rule("I33", "No glucocorticoids except physiologic doses", "glucocorticoids above 10 mg", [steroid_over(10, "a glucocorticoid above a physiologic dose (10 mg of prednisone or equivalent)")]),
], avoid_classes=["glucocorticoid:local", "immunosuppressant", "antibiotic"], note="I33 does not mention local steroids; I25 ties immunosuppressants to autoimmune disease; I24 concerns antibiotics")
trial("NCT06673329", [
    rule("E21", "immunosuppressive agents other than steroids", "immunosuppressants other than steroids within 28 days", [
        {"match": {"classes_any": ["immunosuppressant"]}, "when": {"within_days": 28}, "outcome": "prohibited",
         "why": "an immunosuppressive agent other than steroids within 28 days"}], look_alikes=["prednisone (oral)"]),
    rule("E22", "live-virus vaccines within 4 weeks", "live vaccine within 28 days", [live_vaccine(28)]),
], avoid_ingredients=[TYPHOID], note=LIVE_VIRUS)

# ------------------------------------------------------------------------------------------------------ vaccines
trial("NCT06041503", [
    rule("E9", "live vaccine within 30 days", "live vaccine within 30 days", [live_vaccine(30)]),
], avoid_classes=["glucocorticoid", "immunosuppressant"], note="E6 sets steroid and immunosuppressant rules that depend on how long the course was")
trial("NCT06971614", [
    rule("E12", "anti-herpes virus drugs", "oral or intravenous anti-herpes drugs", [
        {"match": {"ingredients_any": ["valacyclovir"], "systemic": True}, "outcome": "prohibited", "why": "an oral anti-herpes virus drug"}]),
    rule("E16", "live attenuated vaccine within 4 weeks", "live vaccine within 28 days", [live_vaccine(28)]),
], avoid_classes=["glucocorticoid", "immunosuppressant"], note=STEROIDS_ELSEWHERE)
trial("NCT05770037", [rule("E13", "live, attenuated vaccine within 28 days", "live vaccine within 28 days", [live_vaccine(28)])],
      avoid_classes=["glucocorticoid"], note="E4 mentions steroids for pneumonitis")
trial("NCT06239194", [rule("E6", "live-virus vaccination within 28 days", "live vaccine within 28 days", [live_vaccine(28)])],
      avoid_ingredients=[TYPHOID], note=LIVE_VIRUS)
trial("NCT07297667", [rule("E4", "Live attenuated vaccination administered within 30 days", "live vaccine within 30 days", [live_vaccine(30)])],
      avoid_classes=["glucocorticoid", "immunosuppressant"], note=STEROIDS_ELSEWHERE)
trial("NCT06814496", [rule("E16", "Live and live-attenuated vaccines are prohibited within 28 days", "live vaccine within 28 days", [live_vaccine(28)])],
      avoid_classes=["glucocorticoid", "immunosuppressant", "anticoagulant", "antibiotic"],
      note="E15 and I14 disagree on low-dose steroids; I17 leaves anticoagulants to the medical monitor; E7 concerns antibiotics")
trial("NCT07725796", [
    rule("E7", "vaccine or anti-viral agent within 2 weeks", "any vaccine or antiviral within 14 days", [
        {"match": {"classes_any": ["vaccine"]}, "when": {"within_days": 14}, "outcome": "prohibited", "why": "a vaccine within 2 weeks"},
        {"match": {"classes_any": ["antiviral"]}, "when": {"within_days": 14}, "outcome": "prohibited", "why": "an antiviral agent within 2 weeks"}]),
], avoid_classes=["glucocorticoid", "immunosuppressant"], note="E9 sets steroid rules that depend on the reason for the course")

# ---------------------------------------------------------------------------------------- CYP3A4, P-gp and BCRP
trial("NCT06995677", [
    rule("E23", "moderate and strong inhibitors and/or inducers of CYP3A4", "CYP3A4 inhibitors and inducers; P-gp and BCRP inhibitors", [
        cyp3a("inhibitor", ["moderate", "strong"]), cyp3a("inducer", ["moderate", "strong"]),
        {"match": {"fda": [{"system": "P-gp", "role": "inhibitor"}]}, "outcome": "prohibited", "why": "a P-gp inhibitor in FDA's table"},
        {"match": {"fda": [{"system": "BCRP", "role": "inhibitor"}]}, "outcome": "prohibited", "why": "a BCRP inhibitor in FDA's table"}]),
], avoid_classes=["antiviral"], include_ingredients=["ritonavir", "levofloxacin", "azithromycin"],
   note="I16 to I18 concern antiviral therapy for HIV and hepatitis")

# ------------------------------------------------------------------------------------------------ growth factors
trial("NCT07197580", [
    rule("E4", "G-CSF or erythropoietin within 4 weeks", "G-CSF or erythropoietin within 28 days", [
        {"match": {"classes_any": ["g_csf", "erythropoiesis_stimulating_agent"]}, "when": {"within_days": 28}, "outcome": "prohibited",
         "why": "G-CSF or erythropoietin within 4 weeks"}]),
], avoid_classes=["glucocorticoid"], note="E5 mentions steroids after radiotherapy")
trial("NCT05287945", [
    rule("I7", "without growth factor stimulation within 3 weeks", "G-CSF within 21 days; erythropoietin permitted", [
        {"match": {"classes_any": ["erythropoiesis_stimulating_agent"]}, "outcome": "allowed", "why": "erythropoietin is permitted"},
        {"match": {"classes_any": ["g_csf"]}, "when": {"within_days": 21}, "outcome": "prohibited", "why": "growth factor stimulation within 3 weeks"}]),
])
trial("NCT06970119", [
    rule("I8", "granulocyte colony-stimulating factor (G-CSF), should have been administered within 14 days", "G-CSF within 14 days", [
        {"match": {"classes_any": ["g_csf"]}, "when": {"within_days": 14}, "outcome": "prohibited", "why": "G-CSF within 14 days"}]),
], avoid_classes=["glucocorticoid", "anticonvulsant", "erythropoiesis_stimulating_agent"], note="E7 mentions steroids and anticonvulsants for brain metastases; I8 does not name erythropoietin")


def main() -> None:
    records = {extract_facts(r["study"]).nct_id: r for r in load_jsonl(ROOT / "data" / "trials.jsonl")}
    out, problems = [], []
    for spec in TRIALS:
        record = records[spec["nct"]]
        facts = extract_facts(record["study"])
        criteria = parse_criteria(eligibility_text(record["study"])).by_id()
        for r in spec["rules"]:
            criterion = criteria.get(r["criterion"])
            if criterion is None or r["must_contain"].lower() not in criterion.text.lower():
                problems.append(f"{spec['nct']} {r['criterion']}: expected text {r['must_contain']!r} not found")
                continue
            r["rule_id"] = f"{spec['nct']}-{r['criterion']}"
            r["criterion_text"] = criterion.text
            del r["must_contain"]
        out.append({**spec, "title": facts.title, "n_criteria": len(criteria), "sex": facts.sex or "ALL"})
    if problems:
        raise SystemExit("\n".join(problems))
    missing = DEV - {t["nct"] for t in out}
    assert not missing, missing
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"about": ABOUT, "trials": out}, indent=1) + "\n", encoding="utf-8")
    print(f"{len(out)} trials, {sum(len(t['rules']) for t in out)} rules -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
