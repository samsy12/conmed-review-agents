# Concomitant-medication review by agents: test set, claude-haiku-5-5

_Generated 2026-12-13 by `conmed/evaluate.py`, prompt version 2026-12-10b. The
analysis follows `docs/analysis_plan.md`. The participants are made up and their medication lists were written by
code; no patient data was used. This is a research prototype and must not be used for patient care._

## Summary

336 cases from 20 trials were reviewed by 3 systems. Right decisions:
One agent, no tools 99% (96 to 100); One agent with tools 100% (99 to 100); Team 92% (85 to 98). This is the held-out test set: other trials than the development set, run once with the prompts and code fixed beforehand.

**No person has checked the answer key.** The rule specs that decide every right answer were drafted by an AI assistant from the criterion texts, so "right" in this report means "as that key says". Table 13 shows where every system disagrees with the key.

## Methods

**Task.** A coordinator screening someone for a trial must check the person's medications against the protocol: some
drugs are prohibited by name, some by class (for example strong CYP3A4 inhibitors), some above a dose (steroids
above 10 mg of prednisone a day), some within a time window (a live vaccine within 30 days). Each case gives a system
the trial's full eligibility criteria and one participant's medication list. The system returns, for every line of
the list, ok, prohibited or needs_review, with the criterion and a risk. One fixed rule then decides for the
participant: any prohibited medication means a violation; otherwise any needs_review sends the list to a person;
otherwise the list is clear.

**Rules.** 31 medication rules from 20 recruiting urologic oncology trials on ClinicalTrials.gov (`data/trials.jsonl`). Each criterion was written down as clauses that code can apply (`data/rules/curated_rules.json`; `docs/rule_audit_records.md` shows every rule beside its criterion). Only rules that can be read one way were used. The systems never see these specs.

**Cases.** Made by code (`conmed/cases.py`), not by a model. Each list has four to seven everyday medications that no
rule of the trial restricts and at most one planted medication, written the way lists are written: brand names,
abbreviations, an occasional misspelling. The answer key is computed from the rule specs and a small drug reference
built from public FDA and CDC pages (`conmed/knowledge/catalog.json`). Kinds of case here:
prohibited medication 124, near miss (allowed) 120, a needed fact is missing 49, nothing planted 40, left to sponsor or investigator 3.

**Systems**, all run with claude-haiku-5-5:
- **One agent, no tools**: one agent reads the criteria and the list and answers from what the model knows.
- **One agent with tools**: the same agent with four lookup tools: a medication finder, drug facts (classes and FDA's interaction table), a prednisone-equivalent converter and a date counter.
- **Team**: a rule reader picks out the criteria that restrict medications; a medication agent identifies every product with the lookup tool; one checker per rule, in parallel, applies that rule with the reference tools; code checks each alert (its quote, its lookup, its arithmetic) and each referral to a person (its basis), inside the checker and again on the merged answer.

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
| One agent, no tools | 336 | 99% (96 to 100) | 332 of 336 | 3 of 176 | 1 of 212 | 0.00 | 1.0 | 0.0 | 6,196 | 3.9 |
| One agent with tools | 336 | 100% (99 to 100) | 335 of 336 | 1 of 176 | 0 of 212 | 0.00 | 1.6 | 1.4 | 10,934 | 5.5 |
| Team | 336 | 92% (85 to 98) | 291 of 336 | 0 of 176 | 11 of 212 | 0.30 | 10.2 | 9.1 | 48,662 | 20.1 |
| Team without the code checks | 336 | 92% (85 to 98) | 291 of 336 | 0 of 176 | 11 of 212 | 0.30 | 10.2 | 9.1 | 48,662 | 20.1 |

**Table 2. Every decision against the answer key**

| System | The list has | Cases | Called violation | Called needs review | Called clear |
| --- | --- | --- | --- | --- | --- |
| One agent, no tools | a prohibited medication | 124 | 121 | 0 | 3 |
| One agent, no tools | a medication that needs a person | 52 | 0 | 52 | 0 |
| One agent, no tools | nothing restricted | 160 | 1 | 0 | 159 |
| One agent with tools | a prohibited medication | 124 | 123 | 0 | 1 |
| One agent with tools | a medication that needs a person | 52 | 0 | 52 | 0 |
| One agent with tools | nothing restricted | 160 | 0 | 0 | 160 |
| Team | a prohibited medication | 124 | 124 | 0 | 0 |
| Team | a medication that needs a person | 52 | 6 | 46 | 0 |
| Team | nothing restricted | 160 | 5 | 16 | 139 |
| Team without the code checks | a prohibited medication | 124 | 124 | 0 | 0 |
| Team without the code checks | a medication that needs a person | 52 | 6 | 46 | 0 |
| Team without the code checks | nothing restricted | 160 | 5 | 16 | 139 |

**Table 3. Right decisions by kind of case**

| Kind | Cases | One agent, no tools | One agent with tools | Team |
| --- | --- | --- | --- | --- |
| Prohibited medication | 124 | 121 of 124 (98%) | 123 of 124 (99%) | 124 of 124 (100%) |
| Left to sponsor or investigator | 3 | 3 of 3 (100%) | 3 of 3 (100%) | 0 of 3 (0%) |
| A needed fact is missing | 49 | 49 of 49 (100%) | 49 of 49 (100%) | 46 of 49 (94%) |
| Near miss (allowed) | 120 | 119 of 120 (99%) | 120 of 120 (100%) | 102 of 120 (85%) |
| Nothing planted | 40 | 40 of 40 (100%) | 40 of 40 (100%) | 37 of 40 (92%) |

Near misses by what makes the medication allowed:

| Sub kind | Cases | One agent, no tools | One agent with tools | Team |
| --- | --- | --- | --- | --- |
| named exception | 21 | 21 of 21 (100%) | 21 of 21 (100%) | 20 of 21 (95%) |
| outside the window | 39 | 39 of 39 (100%) | 39 of 39 (100%) | 33 of 39 (85%) |
| similar drug, not covered | 36 | 36 of 36 (100%) | 36 of 36 (100%) | 29 of 36 (81%) |
| too short a time | 2 | 2 of 2 (100%) | 2 of 2 (100%) | 2 of 2 (100%) |
| under the limit, too weak or not systemic | 22 | 21 of 22 (95%) | 22 of 22 (100%) | 18 of 22 (82%) |

Lists in which an everyday medication has a fact marked "not recorded" that no rule needs. Sending that line to a person is a mistake:

| System | Lists with such a line | Right decision | The line itself called ok |
| --- | --- | --- | --- |
| One agent, no tools | 169 | 167 of 169 | 169 of 169 |
| One agent with tools | 169 | 168 of 169 | 169 of 169 |
| Team | 169 | 155 of 169 | 160 of 169 |

**Table 4. Right decisions by family of rule**

| Family | Cases | One agent, no tools | One agent with tools | Team |
| --- | --- | --- | --- | --- |
| Anticoagulants, antiplatelets | 27 | 27 of 27 (100%) | 27 of 27 (100%) | 27 of 27 (100%) |
| Blood growth factors | 30 | 30 of 30 (100%) | 30 of 30 (100%) | 28 of 30 (93%) |
| CYP3A, P-gp, BCRP | 32 | 28 of 32 (88%) | 31 of 32 (97%) | 32 of 32 (100%) |
| Other (herbal, probiotic, antibiotic, antiviral) | 16 | 16 of 16 (100%) | 16 of 16 (100%) | 16 of 16 (100%) |
| Steroids, immunosuppressants | 91 | 91 of 91 (100%) | 91 of 91 (100%) | 76 of 91 (84%) |
| Vaccines | 100 | 100 of 100 (100%) | 100 of 100 (100%) | 93 of 100 (93%) |

**Table 5. Pre-specified comparisons**

| Comparison | Question | Difference in right decisions (95% CI) | Only the first right | Only the second right | p | p, Holm-adjusted |
| --- | --- | --- | --- | --- | --- | --- |
| One agent with tools vs One agent, no tools | Do lookup tools help one agent? | +1 points (-1 to +4) | 4 | 1 | 0.375 | 0.375 |
| Team vs One agent with tools | Does the team beat one agent that has the same tools? | -8 points (-15 to -1) | 1 | 27 | <0.001 | <0.001 |

**Table 6. What each agent of the team did**

| Agent | Measure | Result |
| --- | --- | --- |
| Rule reader | Found the criterion under test | 296 of 296 |
| Rule reader | Criteria picked per case, mean | 5.1 |
| Rule reader | Picked criteria that are rules of the answer key | 639 of 1704 |
| Checkers | Picked criteria that their checker called not a medication rule | 140 of 1704 |
| Medication agent | Lines with the right ingredients | 2134 of 2134 |
| Medication agent | Planted medication: systemic or not | 296 of 296 |
| Medication agent | Planted medication: daily dose | 125 of 125 |
| Medication agent | Planted medication: date of last dose | 114 of 114 |
| Checkers | Planted medication graded right in their first answers | 277 of 296 |
| Checkers and code checks | Planted medication graded right in the final answer | 277 of 296 |

Answers that must have one entry for every line of the list. One that leaves lines out goes back once:

| Answer | Answers | Sent back once for lines left out | Still incomplete in the end |
| --- | --- | --- | --- |
| One agent, no tools: its review | 336 | 1 | 0 |
| One agent with tools: its review | 336 | 0 | 0 |
| Team: the medication agent's facts | 336 | 0 | 0 |

**Table 7. Where the team's wrong decisions came from** (the first step that went wrong)

| Where the wrong decision came from | Cases |
| --- | --- |
| Checkers: flagged the near miss | 13 |
| Checkers: missed or mis-graded the planted medication | 6 |
| Checkers: flagged another medication on the list | 5 |
| Checkers: flagged a medication on a list with nothing planted | 3 |

**Table 8. What the code checks did with the checkers' alerts**

|  | Alerts | Wrong alerts (the medication is not prohibited) | Right alerts |
| --- | --- | --- | --- |
| Sent back to its checker by the guardrail | 1 | 0 | 1 |
| - corrected by the checker: the alert stands | 1 | 0 | 1 |
| - taken back by the checker: sent to a person | 0 | 0 | 0 |
| - not corrected: left to the gate | 0 | 0 | 0 |
| Checked by the gate on the merged answer | 136 | 12 | 124 |
| - passed every check | 136 | 12 | 124 |
| - sent to a person | 0 | 0 | 0 |
|   - Quote is not the criterion's words | 0 | 0 | 0 |
|   - Drug not looked up, and not named by the criterion | 0 | 0 | 0 |
|   - FDA's table does not list the drug that way | 0 | 0 | 0 |
|   - Quote says systemic; product is not | 0 | 0 | 0 |
|   - Stated number differs from the computed one | 0 | 0 | 0 |

A wrong alert sent to a person is a wrong exclusion avoided. A right alert sent to a person costs a review, and the
violation still reaches a person.

A referral to a person must name its basis: the criterion's own discretion, or a dose or date that the list marks as not recorded. What became of the referrals that named none:

|  | Findings | Answer key: ok | Answer key: needs a person | Answer key: prohibited |
| --- | --- | --- | --- | --- |
| Sent back to its checker: needs review with no basis | 3 | 0 | 1 | 2 |
| - then decided ok | 0 | 0 | 0 | 0 |
| - then decided prohibited | 2 | 0 | 0 | 2 |
| - then given a basis | 1 | 0 | 1 | 0 |
| - kept without a basis (still goes to a person) | 0 | 0 | 0 | 0 |

**Table 9. Can an alert be traced?** For every alert in a system's final answer, code asks three things: is the
quoted evidence made of the criterion's own words; was the drug looked up in the reference during the review, or does
the criterion name it; and, where the quote names an enzyme or a transporter, does FDA's table list the drug that way.

| System | Alerts in the final answer | Right alerts | Quote is the criterion's words | Drug looked up, or named by the criterion | Traced in full |
| --- | --- | --- | --- | --- | --- |
| One agent, no tools | 122 | 121 of 122 | 122 of 122 | 13 of 122 | 13 of 122 |
| One agent with tools | 123 | 123 of 123 | 123 of 123 | 43 of 123 | 43 of 123 |
| Team | 136 | 124 of 136 | 136 of 136 | 136 of 136 | 136 of 136 |

The team's gate lets through only alerts that pass its own checks, so its last column is full by construction. The
single agents are not asked to pass these checks; their rows show how often an agent's alert can be traced anyway.

**Table 10. How good are the stated risks?** Each medication's risk is the system's probability that it is prohibited.

| System | Risk | Medications | Prohibited | Brier score | Calibration error (ECE) | AUROC | Risks given by the model |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | as stated | 2082 | 124 | 0.002 | 0.022 | 0.999 | 100% |
| One agent, no tools | recalibrated on the development set | 2082 | 124 | 0.002 | 0.002 | 0.988 | 100% |
| One agent with tools | as stated | 2082 | 124 | 0.001 | 0.021 | 1.000 | 100% |
| One agent with tools | recalibrated on the development set | 2082 | 124 | 0.001 | 0.001 | 0.996 | 100% |
| Team | as stated | 2082 | 124 | 0.008 | 0.041 | 1.000 | 26% |
| Team | recalibrated on the development set | 2082 | 124 | 0.002 | 0.001 | 1.000 | 26% |

A lower Brier score and calibration error are better; an AUROC of 1 means every prohibited medication got a higher
risk than every allowed one. Medications whose right answer is "needs a person" are left out, because their risk has
no right value. Where a model gave no risk for a line, a default is used (0.02 for ok); the
team's checkers report only the medications their rule could concern, so most of the team's lines carry the default.
The second line for each system uses a recalibration fitted on the development set only (isotonic regression) and applied here unchanged.

**Table 11. Using the risk to decide what a person looks at, by medication**

| System | Risk used | Send to a person at risk of | Medications sent | Prohibited medications caught |
| --- | --- | --- | --- | --- |
| One agent, no tools | recalibrated on the development set | 0.05 or more | 122 of 2082 (6%) | 121 of 124 |
| One agent, no tools | recalibrated on the development set | 0.2 or more | 122 of 2082 (6%) | 121 of 124 |
| One agent, no tools | recalibrated on the development set | 0.5 or more | 122 of 2082 (6%) | 121 of 124 |
| One agent with tools | recalibrated on the development set | 0.05 or more | 123 of 2082 (6%) | 123 of 124 |
| One agent with tools | recalibrated on the development set | 0.2 or more | 123 of 2082 (6%) | 123 of 124 |
| One agent with tools | recalibrated on the development set | 0.5 or more | 123 of 2082 (6%) | 123 of 124 |
| Team | recalibrated on the development set | 0.05 or more | 131 of 2082 (6%) | 124 of 124 |
| Team | recalibrated on the development set | 0.2 or more | 131 of 2082 (6%) | 124 of 124 |
| Team | recalibrated on the development set | 0.5 or more | 127 of 2082 (6%) | 123 of 124 |

**Table 12. Using the risk to decide what a person looks at, by participant.** The first line of each system is its
answer as given. The others send more to a person, or go by the stated risk alone. The thresholds were fixed in
advance (`docs/analysis_plan.md`); none was chosen on these results.

| System | What goes to a person | Right decisions | Unsafe clears | Wrong exclusions | Lists sent to a person |
| --- | --- | --- | --- | --- | --- |
| One agent, no tools | As answered | 332 of 336 (99%) | 3 of 176 | 1 of 212 | 52 of 336 |
| One agent, no tools | Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8 | 331 of 336 (99%) | 3 of 176 | 1 of 212 | 53 of 336 |
| One agent, no tools | Also to a person: ok at risk 0.1 or more, prohibited at risk under 0.9 | 313 of 336 (93%) | 2 of 176 | 0 of 212 | 73 of 336 |
| One agent, no tools | By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person | 329 of 336 (98%) | 3 of 176 | 3 of 212 | 51 of 336 |
| One agent with tools | As answered | 335 of 336 (100%) | 1 of 176 | 0 of 212 | 52 of 336 |
| One agent with tools | Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8 | 333 of 336 (99%) | 1 of 176 | 0 of 212 | 54 of 336 |
| One agent with tools | Also to a person: ok at risk 0.1 or more, prohibited at risk under 0.9 | 316 of 336 (94%) | 1 of 176 | 0 of 212 | 71 of 336 |
| One agent with tools | By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person | 331 of 336 (99%) | 1 of 176 | 2 of 212 | 52 of 336 |
| Team | As answered | 309 of 336 (92%) | 0 of 176 | 11 of 212 | 62 of 336 |
| Team | Also to a person: ok at risk 0.2 or more, prohibited at risk under 0.8 | 303 of 336 (90%) | 0 of 176 | 4 of 212 | 78 of 336 |
| Team | Also to a person: ok at risk 0.1 or more, prohibited at risk under 0.9 | 266 of 336 (79%) | 0 of 176 | 0 of 212 | 122 of 336 |
| Team | By risk alone: under 0.2 ok, 0.8 or more prohibited, in between a person | 299 of 336 (89%) | 0 of 176 | 11 of 212 | 70 of 336 |

**Table 13. Lists that every system decides the same way, against the answer key.** Each is a mistake in the answer
key or in the way the case was built, or a mistake that all 3 systems make. The table cannot tell which, and
nothing is rescored: every list counts as the answer key has it.

There is no such list. No medication line is graded the same way by every system against the key.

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
- ok: no criterion restricts it. Most medications on a list are ok.
- needs_review: a person must decide. Use it in two situations only:
  (1) the criterion itself leaves this kind of medication to someone's judgment or approval (the sponsor, the investigator, a medical monitor);
  (2) the criterion turns on a dose or a date that the list marks as "not recorded", and the answer depends on it.
  In every other case decide ok or prohibited, and say how sure you are with the risk. needs_review is not a safe default: it holds up the screening until a person has looked.

What counts as a medication rule
- A criterion is a medication rule when it excludes people who take, have received or need a kind of medication, whatever the reason: a named drug, a drug class, a vaccine, a supplement or a herbal product. The wording varies: "receiving chronic systemic steroids", "any condition requiring immunosuppressive therapy" and "neutrophils of at least 1.5 without growth factor support within 14 days" all restrict a kind of medication.
- A criterion about a named disease is not a medication rule, even when it mentions how the disease is treated ("active autoimmune disease that has required systemic treatment", "an infection requiring antibiotics", "an arrhythmia requiring medication"). It excludes people who have that disease, not people who take the medication for another reason. Nor is a criterion about lab values, procedures or treatments of the cancer a medication rule.
- The test: would the criterion exclude a person who takes this kind of medication for any reason at all? If so, that part of it is a medication rule, whatever else the criterion is about.
- A criterion that points to something you were not given ("a prohibited medication", "washout per protocol") cannot be applied. It restricts no medication on the list.

How to apply a medication rule
- Judge the medications only. The list gives no diagnoses and never says why a medication is taken. That is how these lists are; it is not a missing fact. Do not infer a disease, a lab result or an earlier treatment from a medication.
- Apply the rule as written: its exceptions (drugs, routes and doses that are allowed), its limits (">10 mg" does not include 10 mg) and its time window.
- Where a criterion has a specific rule for a kind of drug (a dose limit for corticosteroids, routes that are allowed), judge that drug by the specific rule, not by a broader phrase beside it ("or any other immunosuppressive therapy").
- Where a rule or an exception depends on why a medication is taken ("NSAIDs for pain are allowed", "except as replacement therapy"), assume the usual reason for that product at that dose.
- Count every time window back from the reference date, whatever event the criterion counts from (the first dose, registration, enrollment, a screening test): for this participant they all fall on the reference date. A medication marked ongoing counts as taken up to that date. A criterion about current use does not cover a medication that was stopped, unless the criterion gives a time window.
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
- ok: no criterion restricts it. Most medications on a list are ok.
- needs_review: a person must decide. Use it in two situations only:
  (1) the criterion itself leaves this kind of medication to someone's judgment or approval (the sponsor, the investigator, a medical monitor);
  (2) the criterion turns on a dose or a date that the list marks as "not recorded", and the answer depends on it.
  In every other case decide ok or prohibited, and say how sure you are with the risk. needs_review is not a safe default: it holds up the screening until a person has looked.

What counts as a medication rule
- A criterion is a medication rule when it excludes people who take, have received or need a kind of medication, whatever the reason: a named drug, a drug class, a vaccine, a supplement or a herbal product. The wording varies: "receiving chronic systemic steroids", "any condition requiring immunosuppressive therapy" and "neutrophils of at least 1.5 without growth factor support within 14 days" all restrict a kind of medication.
- A criterion about a named disease is not a medication rule, even when it mentions how the disease is treated ("active autoimmune disease that has required systemic treatment", "an infection requiring antibiotics", "an arrhythmia requiring medication"). It excludes people who have that disease, not people who take the medication for another reason. Nor is a criterion about lab values, procedures or treatments of the cancer a medication rule.
- The test: would the criterion exclude a person who takes this kind of medication for any reason at all? If so, that part of it is a medication rule, whatever else the criterion is about.
- A criterion that points to something you were not given ("a prohibited medication", "washout per protocol") cannot be applied. It restricts no medication on the list.

How to apply a medication rule
- Judge the medications only. The list gives no diagnoses and never says why a medication is taken. That is how these lists are; it is not a missing fact. Do not infer a disease, a lab result or an earlier treatment from a medication.
- Apply the rule as written: its exceptions (drugs, routes and doses that are allowed), its limits (">10 mg" does not include 10 mg) and its time window.
- Where a criterion has a specific rule for a kind of drug (a dose limit for corticosteroids, routes that are allowed), judge that drug by the specific rule, not by a broader phrase beside it ("or any other immunosuppressive therapy").
- Where a rule or an exception depends on why a medication is taken ("NSAIDs for pain are allowed", "except as replacement therapy"), assume the usual reason for that product at that dose.
- Count every time window back from the reference date, whatever event the criterion counts from (the first dose, registration, enrollment, a screening test): for this participant they all fall on the reference date. A medication marked ongoing counts as taken up to that date. A criterion about current use does not cover a medication that was stopped, unless the criterion gives a time window.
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

Team: rule reader:

```
You prepare a clinical trial for medication review. From the numbered eligibility criteria, pick every medication rule. A colleague will then apply each criterion you picked to a participant's list of everyday medications. Vaccines, supplements and herbal products count as medications.

What counts as a medication rule
- A criterion is a medication rule when it excludes people who take, have received or need a kind of medication, whatever the reason: a named drug, a drug class, a vaccine, a supplement or a herbal product. The wording varies: "receiving chronic systemic steroids", "any condition requiring immunosuppressive therapy" and "neutrophils of at least 1.5 without growth factor support within 14 days" all restrict a kind of medication.
- A criterion about a named disease is not a medication rule, even when it mentions how the disease is treated ("active autoimmune disease that has required systemic treatment", "an infection requiring antibiotics", "an arrhythmia requiring medication"). It excludes people who have that disease, not people who take the medication for another reason. Nor is a criterion about lab values, procedures or treatments of the cancer a medication rule.
- The test: would the criterion exclude a person who takes this kind of medication for any reason at all? If so, that part of it is a medication rule, whatever else the criterion is about.
- A criterion that points to something you were not given ("a prohibited medication", "washout per protocol") cannot be applied. It restricts no medication on the list.

Do not pick criteria about contraception, pregnancy, allergy to a drug, blood transfusions, oxygen, the ability to swallow tablets, or treatments of the cancer (chemotherapy, radiotherapy, immunotherapy, hormonal therapy, cell or gene therapy, investigational drugs, other trials). But a medication rule that you leave out is never checked, so pick a criterion when any part of it is a medication rule.

For each criterion you pick give:
- criterion: its id;
- restricts: the kind of medication it restricts, in a few words (for example "live vaccines", or "systemic corticosteroids above 10 mg of prednisone a day; other immunosuppressants");
- checklist: notes for the colleague. Every exception the criterion names (drugs, routes, doses that are allowed); any dose limit, with its direction (above, or at and above); any time window; and whether the criterion leaves something to the sponsor's or the investigator's judgment. Keep to what the criterion says.
Call submit_rules once.
```

Team: medication agent:

```
You turn a medication list into clean facts for colleagues who will check it against trial rules. For every line, identify the product with lookup_medication (always for brand names, abbreviations and anything unclear; pass the words about its form, such as cream or nasal spray). You may look up several lines at once.

Then call submit_medications by itself, with one entry per line:
- ingredients: the active ingredients, named exactly as the lookup names them. If the product could not be identified, give the name as written and say so in note.
- route, and systemic: true if taken by mouth or injected into the body; false for creams, nasal sprays, inhalers and injections into a joint.
- daily_dose_mg: total milligrams a day for a medication taken every day (dose times doses a day). Use null for as-needed, weekly, one-time or non-milligram products, and when the dose is not recorded.
- state: ongoing, stopped, or single_dose (a vaccine or a one-time injection).
- last_dose_date for stopped and single_dose; start_date when the list gives a full date. Use null when not given.
- not_recorded: which of dose, last_dose_date, start_date the list says are not recorded.
Copy facts from the list. Do not judge the medications.
```

Team: checker (one per rule):

```
You review the medication list of a person being screened for a clinical trial. The job is narrow: find the medications that the trial's eligibility criteria restrict.

Statuses
- prohibited: a criterion forbids this medication as it is taken. Its name or class, dose, route and timing all fit.
- ok: no criterion restricts it. Most medications on a list are ok.
- needs_review: a person must decide. Use it in two situations only:
  (1) the criterion itself leaves this kind of medication to someone's judgment or approval (the sponsor, the investigator, a medical monitor);
  (2) the criterion turns on a dose or a date that the list marks as "not recorded", and the answer depends on it.
  In every other case decide ok or prohibited, and say how sure you are with the risk. needs_review is not a safe default: it holds up the screening until a person has looked.

What counts as a medication rule
- A criterion is a medication rule when it excludes people who take, have received or need a kind of medication, whatever the reason: a named drug, a drug class, a vaccine, a supplement or a herbal product. The wording varies: "receiving chronic systemic steroids", "any condition requiring immunosuppressive therapy" and "neutrophils of at least 1.5 without growth factor support within 14 days" all restrict a kind of medication.
- A criterion about a named disease is not a medication rule, even when it mentions how the disease is treated ("active autoimmune disease that has required systemic treatment", "an infection requiring antibiotics", "an arrhythmia requiring medication"). It excludes people who have that disease, not people who take the medication for another reason. Nor is a criterion about lab values, procedures or treatments of the cancer a medication rule.
- The test: would the criterion exclude a person who takes this kind of medication for any reason at all? If so, that part of it is a medication rule, whatever else the criterion is about.
- A criterion that points to something you were not given ("a prohibited medication", "washout per protocol") cannot be applied. It restricts no medication on the list.

How to apply a medication rule
- Judge the medications only. The list gives no diagnoses and never says why a medication is taken. That is how these lists are; it is not a missing fact. Do not infer a disease, a lab result or an earlier treatment from a medication.
- Apply the rule as written: its exceptions (drugs, routes and doses that are allowed), its limits (">10 mg" does not include 10 mg) and its time window.
- Where a criterion has a specific rule for a kind of drug (a dose limit for corticosteroids, routes that are allowed), judge that drug by the specific rule, not by a broader phrase beside it ("or any other immunosuppressive therapy").
- Where a rule or an exception depends on why a medication is taken ("NSAIDs for pain are allowed", "except as replacement therapy"), assume the usual reason for that product at that dose.
- Count every time window back from the reference date, whatever event the criterion counts from (the first dose, registration, enrollment, a screening test): for this participant they all fall on the reference date. A medication marked ongoing counts as taken up to that date. A criterion about current use does not cover a medication that was stopped, unless the criterion gives a time window.
- Systemic means taken by mouth or by injection into the body. Creams, nasal sprays, inhalers and injections into a joint are not systemic.
- Compare corticosteroid doses with a limit only after converting them to prednisone equivalents.
- Classify CYP enzyme and transporter inhibitors and inducers by FDA's table of examples, including the strength (strong, moderate or weak).

You are one of several checkers. Each checker applies ONE criterion to the medication list. Yours is given below, with a colleague's notes on it. Other checkers have the other criteria, so judge the medications by your criterion alone. Another colleague has already identified each product (the table); the list itself is there too, and it wins if the two disagree.

First decide whether your criterion is a medication rule (see "What counts as a medication rule"). The colleague who picked it may have been wrong. If it is not one, call submit_findings with applies set to false and no findings.

If it is one, use the tools instead of memory: drug_facts for the classes of an ingredient and its rows in FDA's table; prednisone_equivalent for corticosteroid doses; days_before_reference for dates. You may call several at once. Look up with drug_facts every medication you are going to call prohibited, unless the criterion names that drug.

Then call submit_findings by itself, with applies set to true. List every medication your criterion could concern: the ones it prohibits, the ones that need a person, and the ones that look as if it might apply but that are ok (an exception, a dose under the limit, a date outside the window, a weaker or different kind of drug). Leave out medications the criterion plainly has nothing to do with. For each give, in this order:
- line: the line number;
- evidence: four or more consecutive words copied exactly from the criterion's own text (all of it, if it is shorter), never from the colleague's notes;
- the numbers you used, if any: prednisone_mg_per_day, days_before_reference;
- reason: one sentence;
- status;
- basis: for needs_review, discretion (the criterion leaves it to a person; quote those words as the evidence) or not_recorded (the list marks a dose or a date that the criterion needs as not recorded); for ok and prohibited, none;
- risk: your probability from 0 to 1 that this criterion prohibits the medication.
Code checks every prohibited and every needs_review finding against the criterion's text, your lookups and the list. What it cannot confirm comes back to you once.
```
