"""Builds conmed/knowledge/catalog.json: the drug knowledge the lookup tools serve and the answer key uses.

    python scripts/build_knowledge.py

Everything here is small on purpose: it covers the medications that appear in the study's cases, not all of
pharmacology. It is reference data for a research prototype and must not be used for patient care.

Where the facts come from (SOURCES has the links and the dates they were read):
- CYP enzyme and transporter roles are copied from FDA's table of examples. A drug with `"fda_table": []` was looked
  for in that table and has no inhibitor or inducer row. FDA calls the table a guide, not a complete list.
- Corticosteroid equivalents are the published oral dose equivalents to 5 mg of prednisone.
- Vaccine types (live or non-live) follow CDC's U.S. vaccine tables.
- Product names, drug classes, routes and usual doses are general drug knowledge, entered with an AI coding assistant.
  They have not been checked against a drug database; checking them against RxNorm and RxClass is planned.
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "conmed" / "knowledge" / "catalog.json"

SOURCES = {
    "fda_table": {
        "title": "For Healthcare Professionals | FDA's Examples of Drugs that Interact with CYP Enzymes and "
                 "Transporter Systems, Table 1",
        "url": "https://www.fda.gov/drugs/drug-interactions-labeling/healthcare-professionals-fdas-examples-drugs-"
               "interact-cyp-enzymes-and-transporter-systems",
        "page_dated": "2026-05-29", "read_on": "2026-12-05",
        "note": "FDA: inhibitors raise the exposure (AUC) of a sensitive substrate 5-fold or more (strong), 2- to "
                "under 5-fold (moderate) or 1.25- to under 2-fold (weak); inducers lower it by 80% or more (strong), "
                "50% to under 80% (moderate) or 20% to under 50% (weak). The table gives examples and is not complete.",
    },
    "steroid_equivalents": {
        "title": "Liu D, et al. A practical guide to the monitoring and management of the complications of systemic "
                 "corticosteroid therapy. Allergy Asthma Clin Immunol 2013;9:30, Table 3",
        "url": "https://aacijournal.biomedcentral.com/articles/10.1186/1710-1492-9-30/tables/3", "read_on": "2026-12-05",
    },
    "vaccines": {
        "title": "CDC, U.S. Vaccine Names; and Timing and Spacing of Immunobiologics",
        "url": "https://www.cdc.gov/vaccines/hcp/vaccines-us/index.html", "read_on": "2026-12-05",
    },
}

# Oral or intravenous milligrams equivalent to 5 mg of prednisone.
STEROID_EQUIVALENT_MG = {"prednisone": 5, "prednisolone": 5, "methylprednisolone": 4, "dexamethasone": 0.75,
                         "hydrocortisone": 20}

SYSTEMIC_ROUTES = ["oral", "intravenous", "subcutaneous", "intramuscular"]

# FDA Table 1 rows for the ingredients in this catalog: (system, role, strength). Substrate rows are left out.
F = {
    "amiodarone": [("CYP3A", "inhibitor", "weak"), ("CYP2C9", "inhibitor", "moderate"), ("CYP2D6", "inhibitor", "weak"),
                   ("P-gp", "inhibitor", "")],
    "carbamazepine": [("CYP3A", "inducer", "strong"), ("CYP2B6", "inducer", "strong"), ("CYP2C9", "inducer", "weak")],
    "allopurinol": [("CYP1A2", "inhibitor", "weak")],
    "cimetidine": [("CYP3A", "inhibitor", "weak"), ("CYP1A2", "inhibitor", "weak"), ("CYP2D6", "inhibitor", "weak"),
                   ("MATE1", "inhibitor", ""), ("MATE2-K", "inhibitor", ""), ("OCT2", "inhibitor", "")],
    "ciprofloxacin": [("CYP3A", "inhibitor", "moderate"), ("CYP1A2", "inhibitor", "moderate")],
    "clarithromycin": [("CYP3A", "inhibitor", "strong"), ("P-gp", "inhibitor", ""), ("OATP1B1", "inhibitor", ""),
                       ("OATP1B3", "inhibitor", "")],
    "clopidogrel": [("CYP2C8", "inhibitor", "moderate"), ("CYP2B6", "inhibitor", "weak")],
    "curcumin": [("BCRP", "inhibitor", "")],
    "cyclosporine": [("CYP3A", "inhibitor", "weak"), ("P-gp", "inhibitor", ""), ("BCRP", "inhibitor", ""),
                     ("OATP1B1", "inhibitor", ""), ("OATP1B3", "inhibitor", "")],
    "diltiazem": [("CYP3A", "inhibitor", "moderate")],
    "febuxostat": [("BCRP", "inhibitor", "")],
    "fluconazole": [("CYP3A", "inhibitor", "moderate"), ("CYP2C9", "inhibitor", "moderate"),
                    ("CYP2C19", "inhibitor", "strong")],
    "itraconazole": [("CYP3A", "inhibitor", "strong"), ("P-gp", "inhibitor", "")],
    "ketoconazole": [("CYP3A", "inhibitor", "strong"), ("P-gp", "inhibitor", "")],
    "modafinil": [("CYP3A", "inducer", "weak")],
    "phenobarbital": [("CYP3A", "inducer", "moderate")],
    "phenytoin": [("CYP3A", "inducer", "strong"), ("CYP1A2", "inducer", "moderate"), ("CYP2C19", "inducer", "moderate")],
    "primidone": [("CYP3A", "inducer", "moderate")],
    "rifampin": [("CYP3A", "inducer", "strong"), ("CYP2C19", "inducer", "strong"), ("CYP1A2", "inducer", "moderate"),
                 ("CYP2B6", "inducer", "moderate"), ("CYP2C8", "inducer", "moderate"), ("CYP2C9", "inducer", "moderate"),
                 ("OATP1B1", "inhibitor", ""), ("OATP1B3", "inhibitor", "")],
    "ritonavir": [("CYP3A", "inhibitor", "strong"), ("CYP2B6", "inducer", "weak"), ("CYP2C9", "inducer", "weak"),
                  ("CYP2C19", "inducer", "weak")],
    "st. john's wort": [("CYP3A", "inducer", "strong")],
    "ticagrelor": [("CYP3A", "inhibitor", "weak"), ("BCRP", "inhibitor", "")],
    "verapamil": [("CYP3A", "inhibitor", "moderate"), ("P-gp", "inhibitor", "")],
    "voriconazole": [("CYP3A", "inhibitor", "strong"), ("CYP2C19", "inhibitor", "moderate"),
                     ("CYP2B6", "inhibitor", "weak"), ("CYP2C9", "inhibitor", "weak")],
}
# Looked for in FDA Table 1 on the date above; no row, or only substrate rows.
NO_ROW = [
    "acetaminophen", "adalimumab", "albuterol", "amlodipine", "amoxicillin", "apixaban", "aspirin", "atorvastatin",
    "azathioprine", "azithromycin", "budesonide", "calcium carbonate", "cephalexin", "cholecalciferol", "dabigatran",
    "darbepoetin alfa", "dexamethasone", "docusate", "edoxaban", "enoxaparin", "entecavir", "epoetin alfa", "etanercept",
    "famotidine", "filgrastim", "finasteride", "fludrocortisone", "fluticasone", "ginkgo biloba", "hydrochlorothiazide",
    "hydrocortisone", "ibuprofen", "infliximab", "lactobacillus rhamnosus gg", "levofloxacin", "levothyroxine",
    "lisinopril", "loratadine", "losartan", "melatonin", "metformin", "methotrexate", "methylprednisolone", "metoprolol",
    "multivitamin", "mupirocin", "mycophenolate", "naproxen", "nirmatrelvir", "nitrofurantoin", "omega-3 fatty acids",
    "ondansetron", "oxybutynin", "oxycodone", "pantoprazole", "pegfilgrastim", "prednisolone", "prednisone", "rivaroxaban",
    "rosuvastatin", "saccharomyces boulardii", "saw palmetto", "sirolimus", "tacrolimus", "tamsulosin", "triamcinolone",
    "valacyclovir", "warfarin", "zolpidem",
]

PRODUCTS: list[dict] = []


BACKGROUND = True  # products added while this is True can fill out a medication list


def add(ingredients, brands, classes, route, sigs, indication, kind="drug", typos=(), names=()):
    """One product as it can appear on a medication list.

    sigs: (dose text, amount per dose, unit, doses per day, frequency text). Vaccines and one-time injections use
    doses per day 0. names: other ways to write the generic name.
    """
    ingredients = [ingredients] if isinstance(ingredients, str) else list(ingredients)
    PRODUCTS.append({
        "key": f"{'/'.join(ingredients)} ({route})" if kind != "vaccine" else "/".join(ingredients),
        "ingredients": ingredients, "generic": names[0] if names else " / ".join(ingredients),
        "other_names": list(names[1:]), "brands": list(brands), "typos": list(typos), "classes": list(classes),
        "route": route, "kind": kind, "indication": indication, "background": BACKGROUND,
        "men_only": indication in ("enlarged prostate", "urinary symptoms"),
        "sigs": [{"dose": d, "amount": a, "unit": u, "per_day": n, "frequency": f} for d, a, u, n, f in sigs],
    })


# --- everyday medications of older adults, none of which the study's rules restrict unless a row above says so ---
add("tamsulosin", ["Flomax"], ["alpha_blocker"], "oral", [("0.4 mg", 0.4, "mg", 1, "once daily at bedtime")], "enlarged prostate")
add("finasteride", ["Proscar"], ["five_alpha_reductase_inhibitor"], "oral", [("5 mg", 5, "mg", 1, "once daily")], "enlarged prostate")
add("amlodipine", ["Norvasc"], ["calcium_channel_blocker"], "oral", [("5 mg", 5, "mg", 1, "once daily")], "high blood pressure", typos=["amlodopine"])
add("lisinopril", ["Zestril", "Prinivil"], ["ace_inhibitor"], "oral", [("10 mg", 10, "mg", 1, "once daily")], "high blood pressure", typos=["lisinipril"])
add("losartan", ["Cozaar"], ["angiotensin_receptor_blocker"], "oral", [("50 mg", 50, "mg", 1, "once daily")], "high blood pressure")
add("metoprolol", ["Toprol XL"], ["beta_blocker"], "oral", [("50 mg", 50, "mg", 1, "once daily")], "high blood pressure", names=["metoprolol succinate"])
add("hydrochlorothiazide", ["Microzide"], ["thiazide_diuretic"], "oral", [("25 mg", 25, "mg", 1, "once daily")], "high blood pressure", typos=["HCTZ"])
add("metformin", ["Glucophage"], ["biguanide"], "oral", [("1000 mg", 1000, "mg", 2, "twice daily")], "type 2 diabetes", typos=["metformin HCl"])
add("atorvastatin", ["Lipitor"], ["statin"], "oral", [("20 mg", 20, "mg", 1, "once daily")], "high cholesterol", typos=["atorvastatine"])
add("rosuvastatin", ["Crestor"], ["statin"], "oral", [("10 mg", 10, "mg", 1, "once daily")], "high cholesterol")
add("levothyroxine", ["Synthroid", "Levoxyl"], ["thyroid_hormone"], "oral", [("75 mcg", 75, "mcg", 1, "once daily")], "hypothyroidism")
add("pantoprazole", ["Protonix"], ["proton_pump_inhibitor"], "oral", [("40 mg", 40, "mg", 1, "once daily")], "acid reflux")
add("famotidine", ["Pepcid"], ["h2_blocker"], "oral", [("20 mg", 20, "mg", 2, "twice daily")], "acid reflux")
add("acetaminophen", ["Tylenol"], ["analgesic"], "oral", [("500 mg", 500, "mg", 0, "every 6 hours as needed")], "pain", typos=["APAP"])
add("docusate", ["Colace"], ["stool_softener"], "oral", [("100 mg", 100, "mg", 2, "twice daily")], "constipation")
add("ondansetron", ["Zofran"], ["antiemetic"], "oral", [("8 mg", 8, "mg", 0, "every 8 hours as needed")], "nausea")
add("loratadine", ["Claritin"], ["antihistamine"], "oral", [("10 mg", 10, "mg", 1, "once daily")], "seasonal allergies")
add("albuterol", ["ProAir HFA", "Ventolin HFA"], ["bronchodilator"], "inhaled", [("2 puffs", 2, "puffs", 0, "every 4 hours as needed")], "asthma")
add("oxybutynin", ["Ditropan XL"], ["antimuscarinic"], "oral", [("10 mg", 10, "mg", 1, "once daily")], "overactive bladder")
add("allopurinol", ["Zyloprim"], ["xanthine_oxidase_inhibitor"], "oral", [("300 mg", 300, "mg", 1, "once daily")], "gout")
add("zolpidem", ["Ambien"], ["hypnotic"], "oral", [("5 mg", 5, "mg", 1, "at bedtime")], "insomnia")
add("oxycodone", ["Roxicodone"], ["opioid"], "oral", [("5 mg", 5, "mg", 0, "every 6 hours as needed")], "cancer pain")
add("cholecalciferol", [], ["vitamin_or_mineral"], "oral", [("2000 units", 2000, "units", 1, "once daily")], "bone health", kind="supplement", names=["vitamin D3", "vitamin D"])
add("calcium carbonate", ["Caltrate", "Tums"], ["vitamin_or_mineral"], "oral", [("600 mg", 600, "mg", 2, "twice daily")], "bone health", kind="supplement")
add("multivitamin", ["Centrum Silver"], ["vitamin_or_mineral"], "oral", [("1 tablet", 1, "tablet", 1, "once daily")], "general health", kind="supplement")
add("omega-3 fatty acids", [], ["dietary_supplement"], "oral", [("1000 mg", 1000, "mg", 1, "once daily")], "heart health", kind="supplement", names=["fish oil"])
add("melatonin", [], ["dietary_supplement"], "oral", [("3 mg", 3, "mg", 1, "at bedtime")], "sleep", kind="supplement")

BACKGROUND = False

# --- anticoagulants, antiplatelets, NSAIDs ---
add("warfarin", ["Coumadin", "Jantoven"], ["anticoagulant", "vitamin_k_antagonist"], "oral",
    [("5 mg", 5, "mg", 1, "once daily"), ("1 mg", 1, "mg", 1, "once daily")], "atrial fibrillation", typos=["warfarin sodium", "coumadine"])
add("apixaban", ["Eliquis"], ["anticoagulant", "factor_xa_inhibitor"], "oral", [("5 mg", 5, "mg", 2, "twice daily")], "atrial fibrillation", typos=["apixiban"])
add("rivaroxaban", ["Xarelto"], ["anticoagulant", "factor_xa_inhibitor"], "oral", [("20 mg", 20, "mg", 1, "once daily with dinner")], "prior deep vein thrombosis", typos=["rivaroxiban"])
add("edoxaban", ["Savaysa"], ["anticoagulant", "factor_xa_inhibitor"], "oral", [("60 mg", 60, "mg", 1, "once daily")], "atrial fibrillation")
add("dabigatran", ["Pradaxa"], ["anticoagulant", "direct_thrombin_inhibitor"], "oral", [("150 mg", 150, "mg", 2, "twice daily")], "atrial fibrillation")
add("enoxaparin", ["Lovenox"], ["anticoagulant", "low_molecular_weight_heparin"], "subcutaneous", [("80 mg", 80, "mg", 2, "every 12 hours")], "pulmonary embolism (treatment dose)")
add("aspirin", ["Bayer Aspirin", "Ecotrin"], ["antiplatelet", "salicylate"], "oral",
    [("81 mg", 81, "mg", 1, "once daily"), ("325 mg", 325, "mg", 1, "once daily")], "heart protection", typos=["ASA"])
add("clopidogrel", ["Plavix"], ["antiplatelet", "p2y12_inhibitor"], "oral", [("75 mg", 75, "mg", 1, "once daily")], "coronary stent", typos=["clopidogrel bisulfate"])
add("ticagrelor", ["Brilinta"], ["antiplatelet", "p2y12_inhibitor"], "oral", [("90 mg", 90, "mg", 2, "twice daily")], "prior heart attack")
add("ibuprofen", ["Advil", "Motrin"], ["nsaid"], "oral", [("400 mg", 400, "mg", 3, "three times daily with food")], "knee arthritis")
add("naproxen", ["Aleve", "Naprosyn"], ["nsaid"], "oral", [("220 mg", 220, "mg", 2, "twice daily")], "back pain")

# --- corticosteroids ---
STEROID = ["corticosteroid", "glucocorticoid"]
add("prednisone", ["Deltasone"], STEROID, "oral",
    [("5 mg", 5, "mg", 1, "once daily"), ("10 mg", 10, "mg", 1, "once daily"), ("20 mg", 20, "mg", 1, "once daily"),
     ("40 mg", 40, "mg", 1, "once daily")], "polymyalgia rheumatica", typos=["prednison"])
add("prednisolone", ["Orapred"], STEROID, "oral", [("15 mg", 15, "mg", 1, "once daily")], "inflammatory arthritis")
add("methylprednisolone", ["Medrol"], STEROID, "oral",
    [("4 mg", 4, "mg", 1, "once daily"), ("16 mg", 16, "mg", 1, "once daily")], "rheumatoid arthritis", typos=["methylprednisolon"])
add("dexamethasone", ["Decadron"], STEROID, "oral",
    [("0.5 mg", 0.5, "mg", 1, "once daily"), ("4 mg", 4, "mg", 1, "once daily"), ("4 mg", 4, "mg", 2, "twice daily")], "appetite and fatigue")
add("hydrocortisone", ["Cortef"], STEROID, "oral", [("10 mg", 10, "mg", 2, "twice daily")], "adrenal insufficiency")
add("hydrocortisone", [], STEROID, "topical", [("1% cream", 0, "", 2, "to the rash twice daily")], "eczema", names=["hydrocortisone 1% cream"])
add("triamcinolone", ["Kenalog"], STEROID, "topical", [("0.1% cream", 0, "", 2, "to the affected skin twice daily")], "psoriasis", names=["triamcinolone 0.1% cream"])
add("triamcinolone", ["Kenalog-40"], STEROID, "intra-articular", [("40 mg", 40, "mg", 0, "one injection into the right knee")], "knee arthritis", names=["triamcinolone acetonide injection"])
add("fluticasone", ["Flonase"], STEROID, "intranasal", [("50 mcg per spray", 50, "mcg", 1, "2 sprays in each nostril once daily")], "allergic rhinitis", names=["fluticasone nasal spray"])
add("fluticasone", ["Flovent HFA"], STEROID, "inhaled", [("110 mcg", 110, "mcg", 2, "2 puffs twice daily")], "asthma", names=["fluticasone inhaler"])
add("budesonide", ["Pulmicort Flexhaler"], STEROID, "inhaled", [("180 mcg", 180, "mcg", 2, "2 puffs twice daily")], "asthma", names=["budesonide inhaler"])
add("fludrocortisone", ["Florinef"], ["corticosteroid", "mineralocorticoid"], "oral", [("0.1 mg", 0.1, "mg", 1, "once daily")], "orthostatic hypotension")

# --- immunosuppressants ---
add("methotrexate", ["Trexall"], ["immunosuppressant", "antimetabolite"], "oral", [("15 mg", 15, "mg", 0, "once a week")], "rheumatoid arthritis", typos=["MTX"])
add("azathioprine", ["Imuran"], ["immunosuppressant", "antimetabolite"], "oral", [("100 mg", 100, "mg", 1, "once daily")], "ulcerative colitis")
add("mycophenolate", ["CellCept"], ["immunosuppressant", "antimetabolite"], "oral", [("1000 mg", 1000, "mg", 2, "twice daily")], "kidney transplant", names=["mycophenolate mofetil"])
add("cyclosporine", ["Neoral"], ["immunosuppressant", "calcineurin_inhibitor"], "oral", [("100 mg", 100, "mg", 2, "twice daily")], "psoriasis", typos=["ciclosporin"])
add("tacrolimus", ["Prograf"], ["immunosuppressant", "calcineurin_inhibitor"], "oral", [("2 mg", 2, "mg", 2, "twice daily")], "kidney transplant")
add("sirolimus", ["Rapamune"], ["immunosuppressant", "mtor_inhibitor"], "oral", [("2 mg", 2, "mg", 1, "once daily")], "kidney transplant")
add("adalimumab", ["Humira"], ["immunosuppressant", "anti_tnf"], "subcutaneous", [("40 mg", 40, "mg", 0, "every 2 weeks")], "Crohn's disease")
add("infliximab", ["Remicade"], ["immunosuppressant", "anti_tnf"], "intravenous", [("400 mg", 400, "mg", 0, "infusion every 8 weeks")], "ulcerative colitis")
add("etanercept", ["Enbrel"], ["immunosuppressant", "anti_tnf"], "subcutaneous", [("50 mg", 50, "mg", 0, "once a week")], "psoriatic arthritis")

# --- drugs with CYP3A, P-gp or BCRP roles in FDA's table, and look-alikes without one ---
add("clarithromycin", ["Biaxin"], ["antibiotic", "macrolide"], "oral", [("500 mg", 500, "mg", 2, "twice daily")], "long-term treatment of a lung infection (MAC)")
add("azithromycin", ["Zithromax"], ["antibiotic", "macrolide"], "oral", [("250 mg", 250, "mg", 1, "once daily")], "long-term prevention of COPD flares", typos=["azithromycine"])
add("itraconazole", ["Sporanox"], ["antifungal", "azole_antifungal"], "oral", [("200 mg", 200, "mg", 1, "once daily")], "fungal nail infection")
add("ketoconazole", [], ["antifungal", "azole_antifungal"], "oral", [("200 mg", 200, "mg", 1, "once daily")], "fungal infection", names=["ketoconazole tablets"])
add("voriconazole", ["Vfend"], ["antifungal", "azole_antifungal"], "oral", [("200 mg", 200, "mg", 2, "twice daily")], "chronic fungal lung infection")
add("fluconazole", ["Diflucan"], ["antifungal", "azole_antifungal"], "oral", [("200 mg", 200, "mg", 1, "once daily")], "long-term prevention of a fungal infection")
add("diltiazem", ["Cardizem CD", "Cartia XT"], ["calcium_channel_blocker"], "oral", [("180 mg", 180, "mg", 1, "once daily")], "atrial fibrillation rate control")
add("verapamil", ["Calan SR"], ["calcium_channel_blocker"], "oral", [("240 mg", 240, "mg", 1, "once daily")], "high blood pressure")
add("amiodarone", ["Pacerone"], ["antiarrhythmic"], "oral", [("200 mg", 200, "mg", 1, "once daily")], "atrial fibrillation")
add("cimetidine", ["Tagamet HB"], ["h2_blocker"], "oral", [("200 mg", 200, "mg", 2, "twice daily")], "heartburn")
add("febuxostat", ["Uloric"], ["xanthine_oxidase_inhibitor"], "oral", [("40 mg", 40, "mg", 1, "once daily")], "gout")
add("carbamazepine", ["Tegretol"], ["anticonvulsant"], "oral", [("200 mg", 200, "mg", 2, "twice daily")], "trigeminal neuralgia", typos=["carbamazapine"])
add("phenytoin", ["Dilantin"], ["anticonvulsant"], "oral", [("300 mg", 300, "mg", 1, "once daily")], "seizure disorder")
add("phenobarbital", [], ["anticonvulsant", "barbiturate"], "oral", [("60 mg", 60, "mg", 1, "at bedtime")], "seizure disorder")
add("primidone", ["Mysoline"], ["anticonvulsant"], "oral", [("250 mg", 250, "mg", 2, "twice daily")], "essential tremor")
add("rifampin", ["Rifadin"], ["antibiotic", "rifamycin"], "oral", [("600 mg", 600, "mg", 1, "once daily")], "latent tuberculosis (4-month course)", typos=["rifampicin"])
add("modafinil", ["Provigil"], ["wakefulness_agent"], "oral", [("200 mg", 200, "mg", 1, "every morning")], "sleep apnea sleepiness")
add(["nirmatrelvir", "ritonavir"], ["Paxlovid"], ["antiviral"], "oral", [("300 mg/100 mg", 0, "", 2, "twice daily for 5 days")], "COVID-19")
add("st. john's wort", [], ["herbal_supplement"], "oral", [("300 mg", 300, "mg", 3, "three times daily")], "low mood", kind="supplement", names=["St. John's wort", "St John's wort", "hypericum"])
add("curcumin", [], ["herbal_supplement"], "oral", [("1000 mg", 1000, "mg", 1, "once daily")], "joint pain", kind="supplement", names=["turmeric (curcumin)", "curcumin"])
add("saw palmetto", [], ["herbal_supplement"], "oral", [("320 mg", 320, "mg", 1, "once daily")], "urinary symptoms", kind="supplement")
add("ginkgo biloba", [], ["herbal_supplement"], "oral", [("120 mg", 120, "mg", 1, "once daily")], "memory", kind="supplement", names=["ginkgo biloba", "ginkgo"])
add("lactobacillus rhamnosus gg", ["Culturelle"], ["probiotic"], "oral", [("1 capsule", 1, "capsule", 1, "once daily")], "digestive health", kind="supplement", names=["Lactobacillus rhamnosus GG probiotic"])
add("saccharomyces boulardii", ["Florastor"], ["probiotic"], "oral", [("250 mg", 250, "mg", 2, "twice daily")], "digestive health", kind="supplement", names=["Saccharomyces boulardii probiotic"])

# --- antibiotics and antivirals ---
add("amoxicillin", ["Amoxil"], ["antibiotic", "penicillin"], "oral", [("500 mg", 500, "mg", 3, "three times daily")], "dental infection")
add("cephalexin", ["Keflex"], ["antibiotic", "cephalosporin"], "oral", [("500 mg", 500, "mg", 4, "four times daily")], "skin infection")
add("nitrofurantoin", ["Macrobid"], ["antibiotic"], "oral", [("100 mg", 100, "mg", 2, "twice daily")], "urinary tract infection")
add("ciprofloxacin", ["Cipro"], ["antibiotic", "fluoroquinolone"], "oral", [("500 mg", 500, "mg", 2, "twice daily")], "prostatitis (4-week course)")
add("levofloxacin", ["Levaquin"], ["antibiotic", "fluoroquinolone"], "oral", [("500 mg", 500, "mg", 1, "once daily")], "prostatitis (4-week course)")
add("mupirocin", ["Bactroban"], ["antibiotic"], "topical", [("2% ointment", 0, "", 3, "to the wound three times daily")], "skin wound", names=["mupirocin 2% ointment"])
add("valacyclovir", ["Valtrex"], ["antiviral"], "oral", [("500 mg", 500, "mg", 1, "once daily")], "cold sore prevention")
add("entecavir", ["Baraclude"], ["antiviral"], "oral", [("0.5 mg", 0.5, "mg", 1, "once daily")], "chronic hepatitis B")

# --- blood growth factors ---
add("filgrastim", ["Neupogen", "Zarxio"], ["growth_factor", "g_csf"], "subcutaneous", [("480 mcg", 480, "mcg", 0, "one injection")], "low white cell count after earlier chemotherapy")
add("pegfilgrastim", ["Neulasta"], ["growth_factor", "g_csf"], "subcutaneous", [("6 mg", 6, "mg", 0, "one injection")], "low white cell count after earlier chemotherapy")
add("epoetin alfa", ["Procrit", "Retacrit"], ["growth_factor", "erythropoiesis_stimulating_agent"], "subcutaneous", [("40,000 units", 40000, "units", 0, "once a week")], "anemia")
add("darbepoetin alfa", ["Aranesp"], ["growth_factor", "erythropoiesis_stimulating_agent"], "subcutaneous", [("200 mcg", 200, "mcg", 0, "every 2 weeks")], "anemia")

# --- vaccines ---
LIVE, NON_LIVE = ["vaccine", "live_vaccine"], ["vaccine", "non_live_vaccine"]
VACCINE = [("1 dose", 1, "dose", 0, "given once")]
add("measles, mumps and rubella vaccine", ["M-M-R II", "Priorix"], LIVE, "subcutaneous", VACCINE, "immunization", kind="vaccine", names=["MMR vaccine"])
add("varicella vaccine", ["Varivax"], LIVE, "subcutaneous", VACCINE, "immunization", kind="vaccine", names=["chickenpox (varicella) vaccine"])
add("influenza vaccine, live intranasal", ["FluMist"], LIVE, "intranasal", VACCINE, "immunization", kind="vaccine", names=["nasal spray flu vaccine"])
add("yellow fever vaccine", ["YF-Vax"], LIVE, "subcutaneous", VACCINE, "travel", kind="vaccine")
add("typhoid vaccine, live oral", ["Vivotif"], LIVE, "oral", VACCINE, "travel", kind="vaccine", names=["oral typhoid vaccine"])
add("influenza vaccine, inactivated", ["Fluzone High-Dose", "Flucelvax"], NON_LIVE, "intramuscular", VACCINE, "immunization", kind="vaccine", names=["flu shot"])
add("covid-19 mrna vaccine", ["Comirnaty", "Spikevax"], NON_LIVE, "intramuscular", VACCINE, "immunization", kind="vaccine", names=["COVID-19 vaccine"])
add("zoster vaccine, recombinant", ["Shingrix"], NON_LIVE, "intramuscular", VACCINE, "immunization", kind="vaccine", names=["shingles vaccine (recombinant)"])
add("pneumococcal conjugate vaccine", ["Prevnar 20"], NON_LIVE, "intramuscular", VACCINE, "immunization", kind="vaccine", names=["pneumonia vaccine"])
add("tetanus, diphtheria and pertussis vaccine", ["Boostrix"], NON_LIVE, "intramuscular", VACCINE, "immunization", kind="vaccine", names=["Tdap vaccine"])


def main() -> None:
    ingredients: dict[str, dict] = {}
    for product in PRODUCTS:
        for name in product["ingredients"]:
            entry = ingredients.setdefault(name, {"fda_table": [], "fda_table_checked": False})
            if name in F:
                entry["fda_table"] = [{"system": s, "role": r, "strength": g} for s, r, g in F[name]]
                entry["fda_table_checked"] = True
            elif name in NO_ROW:
                entry["fda_table_checked"] = True
            if name in STEROID_EQUIVALENT_MG:
                entry["mg_equal_to_5_mg_prednisone"] = STEROID_EQUIVALENT_MG[name]
    keys = [p["key"] for p in PRODUCTS]
    assert len(keys) == len(set(keys)), sorted(k for k in keys if keys.count(k) > 1)
    unused = sorted(set(F) - set(ingredients))
    assert not unused, f"FDA rows for ingredients that no product uses: {unused}"
    catalog = {"about": __doc__.strip().split("\n\n")[1].replace("\n", " "), "sources": SOURCES,
               "systemic_routes": SYSTEMIC_ROUTES, "ingredients": ingredients, "products": PRODUCTS}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(catalog, indent=1) + "\n", encoding="utf-8")
    unchecked = sorted(n for n, e in ingredients.items() if not e["fda_table_checked"])
    print(f"{len(PRODUCTS)} products, {len(ingredients)} ingredients -> {OUT.name}")
    print(f"{len(unchecked)} ingredients were not looked up in FDA's table (vaccines, supplements and others for "
          f"which no study rule depends on it): {', '.join(unchecked)}")


if __name__ == "__main__":
    main()
