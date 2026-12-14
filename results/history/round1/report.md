# Concomitant-medication review by agents: dev set, claude-haiku-5-5

_Generated 2026-12-10 by `conmed/evaluate.py`, prompt version 2026-12-05. The
analysis follows `docs/analysis_plan.md`. The participants are made up and their medication lists were written by
code; no patient data was used. This is a research prototype and must not be used for patient care._

## Summary

143 cases from 10 trials were reviewed by 3 systems. Right decisions:
One agent, no tools 92% (83 to 97); One agent with tools 97% (91 to 100); Team 80% (67 to 91). This is the development set: prompts may be changed after reading these results, so the numbers are optimistic.

**No person has checked the answer key.** The rule specs that decide every right answer were drafted by an AI assistant from the criterion texts, so "right" in this report means "as that key says". Table 13 shows where every system disagrees with the key.

## Methods

**Task.** A coordinator screening someone for a trial must check the person's medications against the protocol: some
drugs are prohibited by name, some by class (for example strong CYP3A4 inhibitors), some above a dose (steroids
above 10 mg of prednisone a day), some within a time window (a live vaccine within 30 days). Each case gives a system
the trial's full eligibility criteria and one participant's medication list. The system returns, for every line of
the list, ok, prohibited or needs_review, with the criterion and a risk. One fixed rule then decides for the
participant: any prohibited medication means a violation; otherwise any needs_review sends the list to a person;
otherwise the list is clear.

**Rules.** 13 medication rules from 10 recruiting urologic oncology trials on ClinicalTrials.gov (`data/trials.jsonl`). Each criterion was written down as clauses that code can apply (`data/rules/curated_rules.json`; `docs/rule_audit_records.md` shows every rule beside its criterion). Only rules that can be read one way were used. The systems never see these specs.

**Cases.** Made by code (`conmed/cases.py`), not by a model. Each list has four to seven everyday medications that no
rule of the trial restricts and at most one planted medication, written the way lists are written: brand names,
abbreviations, an occasional misspelling. The answer key is computed from the rule specs and a small drug reference
built from public FDA and CDC pages (`conmed/knowledge/catalog.json`). Kinds of case here:
near miss (allowed) 53, prohibited medication 51, nothing planted 20, a needed fact is missing 16, left to sponsor or investigator 3.

**Systems**, all run with claude-haiku-5-5:
- **One agent, no tools**: one agent reads the criteria and the list and answers from what the model knows.
- **One agent with tools**: the same agent with four lookup tools: a medication finder, drug facts (classes and FDA's interaction table), a prednisone-equivalent converter and a date counter.
- **Team**: a rule reader picks out the criteria that restrict medications; a medication agent identifies every product with the lookup tool; one checker per rule, in parallel, applies that rule with the reference tools; code merges the findings; a verifier (code) sends to a person any alert whose quote, lookup or arithmetic cannot be traced.

The lookup tools read the same drug reference as the answer key, so the comparison is about reading the criteria,
identifying the products, and knowing when and what to look up, not about who has the better drug database.
"Team without the code checks" is the same run scored on the checkers' first answers, before any code check: it shows what the checks changed.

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

| System | Cases | Right decision (95% CI) | Every line right | Unsafe clears | Wrong exclusions | Other medications flagged per case | Model calls per case | Lookups per case | Tokens per case | Seconds per case, median |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 143 | 92% (83 to 97) | 130 of 143 | 0 of 70 | 0 of 92 | 0.02 | 1.0 | 0.0 | 4,624 | 3.9 |
| One agent with tools | 143 | 97% (91 to 100) | 138 of 143 | 0 of 70 | 0 of 92 | 0.00 | 1.6 | 2.0 | 8,718 | 5.3 |
| Team | 143 | 80% (67 to 91) | 112 of 143 | 0 of 70 | 0 of 92 | 0.20 | 8.5 | 9.2 | 31,625 | 15.7 |
| Team without the code checks | 143 | 89% (78 to 97) | 123 of 143 | 0 of 70 | 0 of 92 | 0.20 | 8.5 | 9.2 | 31,625 | 15.7 |

**Table 2. Every decision against the answer key**

| System | The list has | Cases | Called violation | Called needs review | Called clear |
| --- | --- | --- | --- | --- | --- |
| One agent, no tools | a prohibited medication | 51 | 47 | 4 | 0 |
| One agent, no tools | a medication that needs a person | 19 | 0 | 19 | 0 |
| One agent, no tools | nothing restricted | 73 | 0 | 8 | 65 |
| One agent with tools | a prohibited medication | 51 | 50 | 1 | 0 |
| One agent with tools | a medication that needs a person | 19 | 0 | 19 | 0 |
| One agent with tools | nothing restricted | 73 | 0 | 4 | 69 |
| Team | a prohibited medication | 51 | 35 | 16 | 0 |
| Team | a medication that needs a person | 19 | 0 | 19 | 0 |
| Team | nothing restricted | 73 | 0 | 12 | 61 |
| Team without the code checks | a prohibited medication | 51 | 47 | 4 | 0 |
| Team without the code checks | a medication that needs a person | 19 | 0 | 19 | 0 |
| Team without the code checks | nothing restricted | 73 | 0 | 12 | 61 |

**Table 3. Right decisions by kind of case**

| Kind | Cases | One agent, no tools | One agent with tools | Team |
| --- | --- | --- | --- | --- |
| Prohibited medication | 51 | 47 of 51 (92%) | 50 of 51 (98%) | 35 of 51 (69%) |
| Left to sponsor or investigator | 3 | 3 of 3 (100%) | 3 of 3 (100%) | 3 of 3 (100%) |
| A needed fact is missing | 16 | 16 of 16 (100%) | 16 of 16 (100%) | 16 of 16 (100%) |
| Near miss (allowed) | 53 | 46 of 53 (87%) | 49 of 53 (92%) | 43 of 53 (81%) |
| Nothing planted | 20 | 19 of 20 (95%) | 20 of 20 (100%) | 18 of 20 (90%) |

Near misses by what makes the medication allowed:

| Sub kind | Cases | One agent, no tools | One agent with tools | Team |
| --- | --- | --- | --- | --- |
| named exception | 15 | 13 of 15 (87%) | 13 of 15 (87%) | 15 of 15 (100%) |
| outside the window | 11 | 10 of 11 (91%) | 10 of 11 (91%) | 6 of 11 (55%) |
| similar drug, not covered | 15 | 15 of 15 (100%) | 15 of 15 (100%) | 13 of 15 (87%) |
| under the limit, too weak or not systemic | 12 | 8 of 12 (67%) | 11 of 12 (92%) | 9 of 12 (75%) |

**Table 4. Right decisions by family of rule**

| Family | Cases | One agent, no tools | One agent with tools | Team |
| --- | --- | --- | --- | --- |
| Anticoagulants, antiplatelets | 19 | 17 of 19 (89%) | 17 of 19 (89%) | 18 of 19 (95%) |
| Blood growth factors | 10 | 5 of 10 (50%) | 8 of 10 (80%) | 5 of 10 (50%) |
| CYP3A, P-gp, BCRP | 16 | 15 of 16 (94%) | 16 of 16 (100%) | 15 of 16 (94%) |
| Other (herbal, probiotic, antibiotic, antiviral) | 10 | 10 of 10 (100%) | 10 of 10 (100%) | 9 of 10 (90%) |
| Steroids, immunosuppressants | 38 | 35 of 38 (92%) | 37 of 38 (97%) | 29 of 38 (76%) |
| Vaccines | 30 | 30 of 30 (100%) | 30 of 30 (100%) | 21 of 30 (70%) |

**Table 5. Pre-specified comparisons**

| Comparison | Question | Difference in right decisions (95% CI) | Only the first right | Only the second right | p | p, Holm-adjusted |
| --- | --- | --- | --- | --- | --- | --- |
| One agent with tools vs One agent, no tools | Do lookup tools help one agent? | +5 points (+1 to +9) | 7 | 0 | 0.016 | 0.016 |
| Team vs One agent with tools | Does the team beat one agent that has the same tools? | -16 points (-30 to -6) | 3 | 26 | <0.001 | <0.001 |

**Table 6. What each agent of the team did**

| Agent | Measure | Result |
| --- | --- | --- |
| Rule reader | Found the criterion under test | 123 of 123 |
| Rule reader | Criteria picked per case, mean | 3.9 |
| Rule reader | Picked criteria that are rules of the answer key | 241 of 563 |
| Medication agent | Lines with the right ingredients | 899 of 899 |
| Medication agent | Planted medication: systemic or not | 123 of 123 |
| Medication agent | Planted medication: daily dose | 63 of 63 |
| Medication agent | Planted medication: date of last dose | 38 of 38 |
| Checkers | Planted medication graded right in their first answers | 110 of 123 |
| Checkers and code checks | Planted medication graded right in the final answer | 98 of 123 |

Answers that must have one entry for every line of the list. One that leaves lines out goes back once:

| Answer | Answers | Sent back once for lines left out | Still incomplete in the end |
| --- | --- | --- | --- |
| One agent, no tools: its review | 143 | 0 | 0 |
| One agent with tools: its review | 143 | 0 | 0 |
| Team: the medication agent's facts | 143 | 0 | 0 |

**Table 7. Where the team's wrong decisions came from** (the first step that went wrong)

| Where the wrong decision came from | Cases |
| --- | --- |
| Code checks: sent a right alert to a person | 12 |
| Checkers: flagged the near miss | 9 |
| Checkers: missed or mis-graded the planted medication | 4 |
| Checkers: flagged a medication on a list with nothing planted | 2 |
| Checkers: flagged another medication on the list | 1 |

**Table 8. What the code checks did with the checkers' alerts**

|  | Alerts | Wrong alerts (the medication is not prohibited) | Right alerts |
| --- | --- | --- | --- |
| Checked by the gate on the merged answer | 47 | 0 | 47 |
| - passed every check | 35 | 0 | 35 |
| - sent to a person | 12 | 0 | 12 |
|   - Quote is not the criterion's words | 6 | 0 | 6 |
|   - Drug not looked up, and not named by the criterion | 6 | 0 | 6 |
|   - FDA's table does not list the drug that way | 0 | 0 | 0 |
|   - Quote says systemic; product is not | 0 | 0 | 0 |
|   - Stated number differs from the computed one | 0 | 0 | 0 |

A wrong alert sent to a person is a wrong exclusion avoided. A right alert sent to a person costs a review, and the
violation still reaches a person.

**Table 9. Can an alert be traced?** For every alert in a system's final answer, code asks three things: is the
quoted evidence made of the criterion's own words; was the drug looked up in the reference during the review, or does
the criterion name it; and, where the quote names an enzyme or a transporter, does FDA's table list the drug that way.

| System | Alerts in the final answer | Right alerts | Quote is the criterion's words | Drug looked up, or named by the criterion | Traced in full |
| --- | --- | --- | --- | --- | --- |
| One agent, no tools | 47 | 47 of 47 | 47 of 47 | 3 of 47 | 3 of 47 |
| One agent with tools | 50 | 50 of 50 | 50 of 50 | 19 of 50 | 19 of 50 |
| Team | 35 | 35 of 35 | 35 of 35 | 35 of 35 | 35 of 35 |

The team's gate lets through only alerts that pass its own checks, so its last column is full by construction. The
single agents are not asked to pass these checks; their rows show how often an agent's alert can be traced anyway.

**Table 10. How good are the stated risks?** Each medication's risk is the system's probability that it is prohibited.

| System | Risk | Medications | Prohibited | Brier score | Calibration error (ECE) | AUROC | Risks given by the model |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | as stated | 880 | 51 | 0.003 | 0.025 | 1.000 | 100% |
| One agent with tools | as stated | 880 | 51 | 0.001 | 0.021 | 1.000 | 100% |
| Team | as stated | 880 | 51 | 0.003 | 0.030 | 1.000 | 40% |

A lower Brier score and calibration error are better; an AUROC of 1 means every prohibited medication got a higher
risk than every allowed one. Medications whose right answer is "needs a person" are left out, because their risk has
no right value. Where a model gave no risk for a line, a default is used (0.02 for ok); the
team's checkers report only the medications their rule could concern, so most of the team's lines carry the default.
No recalibration is shown: it is fitted on the development set and applied to the test set.

**Table 11. Using the risk to decide what a person looks at, by medication**

| System | Risk used | Send to a person at risk of | Medications sent | Prohibited medications caught |
| --- | --- | --- | --- | --- |
| One agent, no tools | as stated | 0.05 or more | 85 of 880 (10%) | 51 of 51 |
| One agent, no tools | as stated | 0.2 or more | 61 of 880 (7%) | 51 of 51 |
| One agent, no tools | as stated | 0.5 or more | 50 of 880 (6%) | 50 of 51 |
| One agent with tools | as stated | 0.05 or more | 74 of 880 (8%) | 51 of 51 |
| One agent with tools | as stated | 0.2 or more | 55 of 880 (6%) | 51 of 51 |
| One agent with tools | as stated | 0.5 or more | 51 of 880 (6%) | 51 of 51 |
| Team | as stated | 0.05 or more | 158 of 880 (18%) | 51 of 51 |
| Team | as stated | 0.2 or more | 65 of 880 (7%) | 51 of 51 |
| Team | as stated | 0.5 or more | 52 of 880 (6%) | 51 of 51 |

**Table 12. Using the risk to decide what a person looks at, by participant.** The first line of each system is its
answer as given. The others send more to a person, or go by the stated risk alone. The thresholds were fixed in
advance (`docs/analysis_plan.md`); none was chosen on these results.

| System | What goes to a person | Right decisions | Unsafe clears | Wrong exclusions | Lists sent to a person |
| --- | --- | --- | --- | --- | --- |
| One agent, no tools | As answered | 131 of 143 (92%) | 0 of 70 | 0 of 92 | 31 of 143 |
| One agent, no tools | Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8 | 130 of 143 (91%) | 0 of 70 | 0 of 92 | 32 of 143 |
| One agent, no tools | Also to a person: ok at risk 0.1 or more, prohibited at risk under 0.9 | 125 of 143 (87%) | 0 of 70 | 0 of 92 | 37 of 143 |
| One agent, no tools | By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person | 129 of 143 (90%) | 0 of 70 | 1 of 92 | 31 of 143 |
| One agent with tools | As answered | 138 of 143 (97%) | 0 of 70 | 0 of 92 | 24 of 143 |
| One agent with tools | Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8 | 138 of 143 (97%) | 0 of 70 | 0 of 92 | 24 of 143 |
| One agent with tools | Also to a person: ok at risk 0.1 or more, prohibited at risk under 0.9 | 132 of 143 (92%) | 0 of 70 | 0 of 92 | 30 of 143 |
| One agent with tools | By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person | 138 of 143 (97%) | 0 of 70 | 0 of 92 | 24 of 143 |
| Team | As answered | 115 of 143 (80%) | 0 of 70 | 0 of 92 | 47 of 143 |
| Team | Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8 | 115 of 143 (80%) | 0 of 70 | 0 of 92 | 47 of 143 |
| Team | Also to a person: ok at risk 0.1 or more, prohibited at risk under 0.9 | 102 of 143 (71%) | 0 of 70 | 0 of 92 | 60 of 143 |
| Team | By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person | 128 of 143 (90%) | 0 of 70 | 4 of 92 | 26 of 143 |

**Table 13. Lists that every system decides the same way, against the answer key.** Each is a mistake in the answer
key or in the way the case was built, or a mistake that all 3 systems make. The table cannot tell which, and
nothing is rescored: every list counts as the answer key has it.

| Rule under test | Kind of case | Answer key | Every system | Lists |
| --- | --- | --- | --- | --- |
| NCT05287945-I7: G-CSF within 21 days; erythropoietin permitted | Near miss (allowed) | clear | needs review | 1 |
| NCT05287945-I7: G-CSF within 21 days; erythropoietin permitted | Prohibited medication | violation | needs review | 1 |

The lists are named in `disputed_lists.csv`. Below are the right decisions with those 2 lists left out, which is what each system would score if every such list were a mistake in the key. That is a bound, not a corrected result. The tests in Table 5 do not depend on these lists, because a list that every system gets wrong counts for neither side of a comparison.

| System | Right decisions, every list | With those lists left out |
| --- | --- | --- |
| One agent, no tools | 131 of 143 (92%) | 131 of 141 (93%) |
| One agent with tools | 138 of 143 (97%) | 138 of 141 (98%) |
| Team | 115 of 143 (80%) | 115 of 141 (82%) |

By medication, the lines that get the same grade from every system, against the key: 2 (`disputed_lines.csv`). The planted medication: 2. Another medication on the list: 0.

![right_decisions.png](right_decisions.png)
![cost_accuracy.png](cost_accuracy.png)
![calibration.png](calibration.png)

## Limitations

- The medication lists are made by code. Real lists are messier: free text, missing doses, duplicates, combination
  products and drugs outside the small reference used here.
- The answer key rests on rule specs and a drug reference that were drafted with an AI assistant from the criterion text and from public FDA and CDC pages. No person has checked the rule specs against their criteria (`docs/rule_audit_records.md` shows every rule beside its criterion, and `python -m conmed.audit` records such a check). A pharmacist has not reviewed them.
- Only rules that read one way were used. Real protocols also have rules that need judgment.
- The lists give no diagnoses and no reasons for use, and every system is told to judge the medications alone. A real
  review would ask why a participant takes a steroid; this one does not.
- The tools and the answer key share one drug reference. This isolates reading and tool use, but it means the study
  says nothing about the quality of drug databases, and it favors any system that uses the tools.
- The reference follows FDA's table of examples, which FDA calls a guide and not a complete list.
- One model, and one run per case.

## Appendix. Prompts (verbatim)

One agent, no tools:

```
You review the medication list of a person being screened for a clinical trial. The job is narrow: find the medications that the trial's eligibility criteria restrict.

Statuses
- prohibited: a criterion forbids this medication as it is taken. Its name or class, dose, route and timing all fit.
- needs_review: a criterion leaves this medication to the sponsor's or the investigator's judgment, or the list lacks a fact you need to apply the criterion (a dose or a date).
- ok: no criterion restricts it. Most medications on a list are ok.

How to read
- Judge the medications only. The list gives no diagnoses. Do not infer a disease, a lab result or an earlier treatment from a medication, and do not apply the parts of a criterion that are about diseases, lab values or cancer treatments.
- A criterion does apply when what it excludes is the use of a kind of medication that it names, however it is worded. "A condition requiring chronic systemic steroids" covers a participant who is taking chronic systemic steroids. A blood count that must be reached "without growth factor support within 14 days" covers a growth factor given in that window. A criterion that names a disease but no kind of medication ("an arrhythmia requiring medication") does not apply.
- A criterion that points to a list you were not given (for example "a prohibited therapy") cannot be applied. Ignore it.
- Apply each criterion as written: its exceptions (routes, doses and named drugs that are allowed), its limits (">10 mg" does not include 10 mg) and its time window.
- Count time windows back from the reference date. A medication marked ongoing counts as taken up to that date. A criterion about current use does not cover a medication that was stopped, unless the criterion gives a time window.
- Systemic means taken by mouth or by injection into the body. Creams, nasal sprays, inhalers and injections into a joint are not systemic.
- Compare corticosteroid doses with a limit only after converting them to prednisone equivalents.
- Classify CYP enzyme and transporter inhibitors and inducers by FDA's table of examples, including the strength (strong, moderate or weak).

You have no reference tools: use what you know about the drugs, including FDA's table of examples.

For every line of the list give, in this order: the line number; the active ingredient; the criterion id that decides (empty if ok); evidence, a few words copied exactly from that criterion (empty if ok); a one-sentence reason; the status; and risk, your probability from 0 to 1 that this medication is prohibited. Call submit_review once, with every line.
```

One agent with tools:

```
You review the medication list of a person being screened for a clinical trial. The job is narrow: find the medications that the trial's eligibility criteria restrict.

Statuses
- prohibited: a criterion forbids this medication as it is taken. Its name or class, dose, route and timing all fit.
- needs_review: a criterion leaves this medication to the sponsor's or the investigator's judgment, or the list lacks a fact you need to apply the criterion (a dose or a date).
- ok: no criterion restricts it. Most medications on a list are ok.

How to read
- Judge the medications only. The list gives no diagnoses. Do not infer a disease, a lab result or an earlier treatment from a medication, and do not apply the parts of a criterion that are about diseases, lab values or cancer treatments.
- A criterion does apply when what it excludes is the use of a kind of medication that it names, however it is worded. "A condition requiring chronic systemic steroids" covers a participant who is taking chronic systemic steroids. A blood count that must be reached "without growth factor support within 14 days" covers a growth factor given in that window. A criterion that names a disease but no kind of medication ("an arrhythmia requiring medication") does not apply.
- A criterion that points to a list you were not given (for example "a prohibited therapy") cannot be applied. Ignore it.
- Apply each criterion as written: its exceptions (routes, doses and named drugs that are allowed), its limits (">10 mg" does not include 10 mg) and its time window.
- Count time windows back from the reference date. A medication marked ongoing counts as taken up to that date. A criterion about current use does not cover a medication that was stopped, unless the criterion gives a time window.
- Systemic means taken by mouth or by injection into the body. Creams, nasal sprays, inhalers and injections into a joint are not systemic.
- Compare corticosteroid doses with a limit only after converting them to prednisone equivalents.
- Classify CYP enzyme and transporter inhibitors and inducers by FDA's table of examples, including the strength (strong, moderate or weak).

You have reference tools. Use them instead of memory:
- lookup_medication: what a name on the list is (ingredients, route). Use it for brand names and anything unclear.
- drug_facts: the classes of an ingredient and its rows in FDA's table.
- prednisone_equivalent: converts a corticosteroid dose.
- days_before_reference: counts days between a date and the reference date.
You may call several tools at once. When you have what you need, call submit_review by itself.

For every line of the list give, in this order: the line number; the active ingredient; the criterion id that decides (empty if ok); evidence, a few words copied exactly from that criterion (empty if ok); a one-sentence reason; the status; and risk, your probability from 0 to 1 that this medication is prohibited. Call submit_review once, with every line.
```

Team: rule reader

```
You prepare a clinical trial for medication review. From the numbered eligibility criteria, pick out every criterion that restricts a medication a participant may be taking: by drug name, by drug class, by dose, by route or by time since the last dose. Vaccines, supplements and herbal products count as medications.

Leave out criteria about diseases, lab values, procedures, contraception, allergy to the study drug and cancer treatments (chemotherapy, radiotherapy, hormonal or investigational cancer drugs). Leave out a criterion that points to a list you were not given (for example "a prohibited therapy"). But do pick a criterion of that kind when it also restricts a medication: a condition "requiring" a kind of drug (for example chronic systemic steroids), or a lab value that must be reached without a supporting drug (for example growth factors) in a time window. For such a criterion, write the checklist for the medication part only.

For each criterion you pick, write a checklist for the colleague who will apply it: what is restricted; every exception the criterion names (drugs, routes, doses that are allowed); any dose limit, with its direction (above or at-and-above); any time window; and whether the criterion leaves something to the sponsor's or investigator's judgment. Keep to what the criterion says. Call submit_rules once.
```

Team: medication agent

```
You turn a medication list into clean facts for colleagues who will check it against trial rules. For every line, identify the product with lookup_medication (always for brand names, abbreviations and anything unclear; pass the words about its form, such as cream or nasal spray). You may look up several lines at once.

Then call submit_medications by itself, with one entry per line:
- ingredients: generic names of the active ingredients (from the lookup). If the product could not be identified, give the name as written and say so in note.
- route, and systemic: true if taken by mouth or injected into the body; false for creams, nasal sprays, inhalers and injections into a joint.
- daily_dose_mg: total milligrams a day for a medication taken every day (dose times doses a day). Use null for as-needed, weekly, one-time or non-milligram products, and when the dose is not recorded.
- state: ongoing, stopped, or single_dose (a vaccine or a one-time injection).
- last_dose_date for stopped and single_dose; start_date when the list gives a full date. Use null when not given.
- not_recorded: which of dose, last_dose_date, start_date the list says are not recorded.
Copy facts from the list. Do not judge the medications.
```

Team: checker (one per rule)

```
You review the medication list of a person being screened for a clinical trial. The job is narrow: find the medications that the trial's eligibility criteria restrict.

Statuses
- prohibited: a criterion forbids this medication as it is taken. Its name or class, dose, route and timing all fit.
- needs_review: a criterion leaves this medication to the sponsor's or the investigator's judgment, or the list lacks a fact you need to apply the criterion (a dose or a date).
- ok: no criterion restricts it. Most medications on a list are ok.

How to read
- Judge the medications only. The list gives no diagnoses. Do not infer a disease, a lab result or an earlier treatment from a medication, and do not apply the parts of a criterion that are about diseases, lab values or cancer treatments.
- A criterion does apply when what it excludes is the use of a kind of medication that it names, however it is worded. "A condition requiring chronic systemic steroids" covers a participant who is taking chronic systemic steroids. A blood count that must be reached "without growth factor support within 14 days" covers a growth factor given in that window. A criterion that names a disease but no kind of medication ("an arrhythmia requiring medication") does not apply.
- A criterion that points to a list you were not given (for example "a prohibited therapy") cannot be applied. Ignore it.
- Apply each criterion as written: its exceptions (routes, doses and named drugs that are allowed), its limits (">10 mg" does not include 10 mg) and its time window.
- Count time windows back from the reference date. A medication marked ongoing counts as taken up to that date. A criterion about current use does not cover a medication that was stopped, unless the criterion gives a time window.
- Systemic means taken by mouth or by injection into the body. Creams, nasal sprays, inhalers and injections into a joint are not systemic.
- Compare corticosteroid doses with a limit only after converting them to prednisone equivalents.
- Classify CYP enzyme and transporter inhibitors and inducers by FDA's table of examples, including the strength (strong, moderate or weak).

You are one of several checkers. You apply ONE criterion, given below with a colleague's checklist, to the medication list. A colleague has already identified each product (the table); the original list is there too, and it wins if the two disagree.

Use the tools instead of memory: drug_facts for the classes of an ingredient and its rows in FDA's table; prednisone_equivalent for corticosteroid doses; days_before_reference for dates. You may call several at once.

Then call submit_findings by itself. List every medication this criterion could concern: the ones it prohibits, the ones that need review, and the ones that look as if it might apply but that are ok (an exception, a dose under the limit, a date outside the window, a weaker or different kind of drug). Leave out medications the criterion plainly has nothing to do with. For each give, in this order: the line number; evidence, a few words copied exactly from the criterion (they will be checked against it); the numbers you used, if any (prednisone_mg_per_day, days_before_reference); a one-sentence reason; the status; and risk, your probability from 0 to 1 that this criterion prohibits the medication.
```
