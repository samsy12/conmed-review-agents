# Analysis plan

Written on 5 December 2026, before any language model was run on any case of either set. Up to this point the
pipeline has only been run with the scripted stand-in model (`conmed/fakes.py`), whose answers are made from the
answer key with planted mistakes and say nothing about real models.

Changes made after this date are listed at the end, with the reason for each.

## 1. Questions

A coordinator screening a participant has to check the medication list against the protocol's rules on other
medications. The study asks, for an LLM doing that check:

1. **Do lookup tools help one agent?** One agent with a drug reference, a steroid dose converter and a date counter,
   against the same agent answering from what the model knows.
2. **Does a team do better than one agent that has the same tools?** A rule reader, a medication agent and one
   checker per rule, with a code verifier, against the single agent with tools.

Described but not tested (section 6): what the verifier stops, where the team's wrong decisions come from, what each
system costs, and whether the probabilities the systems state can be trusted.

Expectations, stated so they can be wrong: tools should help (question 1), most on rules that depend on a drug's
class or on FDA's interaction table. There is no firm expectation for question 2. A team gives each checker a short,
focused context, but it also passes facts between agents, and a mistake by the rule reader or the medication agent
reaches every checker. Which effect is larger is what the study measures.

## 2. Data

**Trials.** 100 recruiting interventional trials sampled from ClinicalTrials.gov on 2 December 2026 with a fixed seed,
25 each for prostate, bladder, kidney and testicular cancer (`data/trials.jsonl`, `data/trials_manifest.json`).

**Rules.** The eligibility criteria of those trials were searched for rules about other medications. 44 rules from 30
trials were written down as specs that code can apply (`data/rules/curated_rules.json`). The choice was by reading,
not at random: a rule was taken only if it can be read one way and can be settled from a medication list. Rules that
need a diagnosis, a lab value or clinical judgment were left out, and so were medications that another criterion of
the same trial treats in a way a list cannot settle (each trial's spec names what its lists must avoid). This makes
the task easier than a real protocol. The families: anticoagulants and antiplatelets; systemic steroids and
immunosuppressants; live vaccines; CYP3A, P-gp and BCRP inhibitors and inducers; blood growth factors; and single
rules on herbal products, probiotics, antibiotics and antivirals.

**Split.** By trial, fixed before any model run: 10 development trials (13 rules) and 20 test trials (31 rules). The
development trials were chosen so that every family of rules appears in both sets.

**Cases.** Made by code with fixed seeds (`conmed/cases.py`; development 3101, test 3102). No model writes or checks
a case. A case is one made-up participant for one trial: four to seven everyday medications that no rule of that
trial restricts, and at most one planted medication. For each rule the generator makes up to 4 lists with a
prohibited medication, 3 where the rule leaves the medication to the sponsor or investigator (only for rules that
say so), 2 where a fact the rule needs is not recorded (the dose or a date), and 4 near misses: a named exception, a
dose at or under the limit, a date outside the window, a route that is not systemic, or a similar drug the rule does
not cover. Rules that depend on FDA's table get twice as many prohibited and near-miss lists. Each trial also has 2
lists with nothing planted. Fewer are made when the drug reference has fewer fitting products.

| Set | Trials | Rules | Cases | Prohibited | Needs a person (discretion, missing fact) | Near miss | Nothing planted |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Development | 10 | 13 | 143 | 51 | 19 (3, 16) | 53 | 20 |
| Test | 20 | 31 | 336 | 124 | 52 (3, 49) | 120 | 40 |

**Answer key.** Computed by code from the rule specs and the drug reference (`conmed/knowledge/catalog.json`), per
medication: ok, prohibited or needs_review. The decision for the participant follows by a fixed rule: any prohibited
medication is a violation; otherwise any needs_review sends the list to a person; otherwise the list is clear.

The rule specs and the reference were drafted with an AI assistant, so the key needs a person's check before the
test run counts: `python -m conmed.audit sheet` writes every rule beside its criterion, and the result of the check
is recorded in `data/rules/rule_audit.json` and quoted in every report. A rule the check rejects is corrected, the
cases are rebuilt, and the correction is listed at the end of this plan.

**What has been looked at so far.** While the generator was being written, generated lists of both sets were read
to find faults in the generator (for example a list with two statins, or a stopped transplant drug). No model
output exists for any case of either set.

## 3. Systems

All use the same model, `claude-haiku-5-5`, at its default temperature (the model accepts no other), with up to
16,000 output tokens including thinking, and one run per case. All get the same input: the trial's title, all of its
eligibility criteria, and the medication list with the reference date. None gets the rule specs.

| System | What it is | Tools |
| --- | --- | --- |
| `single_no_tools` | One agent reviews the whole list. | None |
| `single_tools` | The same agent and instructions. | All four lookup tools |
| `team` | A rule reader picks the criteria that restrict medications. A medication agent identifies every product. One checker per picked criterion applies it. Code merges the findings, and a code verifier sends to a person any alert it cannot trace. | Medication agent: product lookup. Checkers: drug facts, steroid converter, date counter. Rule reader and verifier: none |

The tools read the same drug reference as the answer key. So the comparison is about reading criteria, identifying
products and using lookups, and not about whose drug knowledge is better. It also means that `single_tools` and
`team` can in principle reach every right answer, and `single_no_tools` cannot be helped by the reference at all.

The team's answer before the verifier is stored for every case, so the verifier's effect can be read from the same
run.

## 4. Outcomes

**Primary:** the decision for the participant is right (violation, needs_review or clear, as in the answer key).

**Secondary:**

- Unsafe clear: a list with a prohibited medication, or one that needs a person, is called clear.
- Wrong exclusion: a violation is called for a participant who has none.
- Other medications flagged per case (alerts on medications that were not planted).
- Model calls, lookups, tokens and seconds per case.

A medication whose status a model gives in a form that cannot be read counts as needs_review. A line a model leaves
out counts as ok. A case is scored only if all three systems reviewed it, so that every system is judged on the same
cases; the report says how many cases were left out and why.

## 5. Comparisons to be tested on the test set

1. `single_tools` minus `single_no_tools`, in right decisions.
2. `team` minus `single_tools`, in right decisions.

For each: the paired difference with a 95% interval from a cluster bootstrap that resamples trials (2,000 draws,
seed 2027), because cases of one trial share its criteria; and an exact McNemar test on the discordant pairs, with
Holm's adjustment over the two. Both are reported whatever their direction. No power calculation was made; the
intervals will show what 336 cases from 20 trials can and cannot tell.

## 6. Described, not tested

- **By kind of case, kind of near miss and family of rule:** right decisions for each system.
- **Each agent of the team:** whether the rule reader picked the criterion under test; whether the medication agent
  got the planted medication's ingredients, route, dose and date right; whether the checkers graded it right.
- **Where the team's wrong decisions came from:** for each one, the first step that went wrong.
- **The verifier:** how many alerts it checked, how many it sent to a person, and how many of those were wrong
  alerts (a wrong exclusion avoided) or right ones (a review that was not needed). The verifier can only turn an
  alert into a question for a person. So it cannot add right decisions by itself, and testing it on the primary
  outcome would only measure its cost. It is judged by what it stops.
- **Probabilities.** Every system states, for each medication, a risk: its probability that the medication is
  prohibited. Scored on medications whose answer is ok or prohibited (for a medication that needs a person the risk
  has no right value): Brier score, calibration error (10 equal-width bins) and AUROC. An isotonic regression from
  stated risk to observed frequency is fitted for each system on the development set and applied unchanged to the
  test set; both versions are reported. A table shows, for thresholds 0.05, 0.2 and 0.5, how many medications a
  person would have to look at and how many prohibited ones that catches.

## 7. Development and test

Prompts may be changed after reading development results. Every change gets a new `PROMPT_VERSION`; stored reviews
carry the version and a fingerprint of the list they were made on, and count only for that version and that list.
Results of earlier versions stay in `results/dev/<model>/prompts-<version>/`.

The test set is run once, after:

1. the rule audit is recorded, and any rejected rule is corrected;
2. the prompt version and the code version to be used are written at the end of this plan.

No test case is used to change a prompt, and no test result is looked at before that run is complete.

## 8. Known limits, before any result

- The lists are made by code. Real lists are messier, and a real participant can take two restricted medications.
- Only rules that read one way were taken, so nothing here shows how the systems handle rules that need judgment.
- The tools and the answer key share one small drug reference, built from FDA's table of examples (which FDA calls a
  guide, not a complete list), a published steroid equivalence table and CDC's vaccine tables.
- One model, one run per case. The model's run-to-run variation is not measured.
- The model is reached through its OpenAI-compatible endpoint, which does not return the model's thinking, so that
  thinking is not carried from one tool round to the next.

## Changes after 5 December 2026

### 10 December 2026, after the first development run and before any test-set run

The development set was run once with the plan above (prompt version `2026-12-05`). What it showed, case by case,
is in [development_log.md](development_log.md). No model has been run on any test case. The test trials' criterion
texts were read again, by the AI assistant that drafted the rule specs from them, to make sure that the reading
rules below say what the answer key already does; nothing about a test case was learned from a model. (This
sentence first said "by the person who wrote the rule specs". It was corrected on the same day: see the last
entry.)

**The cases (both sets).** One line of every case's header changed. It used to give the reference date as the
planned first dose. It now says that the screening tests, registration or enrollment and the first dose are all
planned for that date. Reason: six rules count their window from one of those other events (a blood test,
registration, enrollment, a screening examination), and a case that dates only the first dose cannot be decided
under them. The development run showed this on one rule. The medications, the answer key and everything else in
every case are unchanged, which a comparison of the old and new case files confirmed. Stored reviews of the old
lists no longer count for the current ones; they are kept in `data/history/round1/`.

**The task, as every system is told it (prompt version `2026-12-10`).** The answer key always read the criteria this
way; the first prompts did not say so clearly enough.

- needs_review is for two situations only: the criterion itself leaves the medication to a person, or the list
  marks a dose or a date that the criterion needs as not recorded. In every other case a system decides ok or
  prohibited and states its doubt as the risk.
- A criterion is a medication rule when it excludes people who take, have received or need a kind of medication,
  whatever the reason. A criterion about a named disease is not, even when it mentions how the disease is treated.
  A criterion that points to a list or a protocol that was not given cannot be applied.
- A specific rule in a criterion (a dose limit, routes that are allowed) decides for that kind of drug, not a
  broader phrase beside it.
- The lists give no reasons for use. Where a rule or an exception depends on the reason, the usual reason for that
  product at that dose is assumed.

**The team (section 3).** The code checks that the verifier ran at the end now also run inside each checker: an
answer with an alert that cannot be traced, or with a needs_review that names no basis, goes back to the checker
once with the reason. The gate on the merged answer stays as it was. Three rules keep the checks on the safe side:
an alert that a checker takes back after the check goes to a person and is never cleared; a needs_review that the
checker keeps stays a needs_review; and code still never raises an alert. A checker may also say that its criterion
is not a medication rule, which drops its findings except an alert. A use of the dose converter now counts as a
lookup of the drug, as `drug_facts` did. The rule reader states what each criterion restricts.

The variant "team before the verifier" (section 3, last paragraph) becomes "team without the code checks": the
checkers' first answers merged, before any check. For reviews made before this change the two are the same thing.

**Described, not tested (section 6), added:**

- What became of each alert and each needs_review that a checker's guardrail sent back: corrected, taken back,
  decided, or left as it was, each counted against the answer key.
- For every system, how many of its alerts code can trace: the quoted words are the criterion's, and the drug was
  looked up in the reference during the review or is named by the criterion. For the team this is true of every
  standing alert by construction, and the report says so.
- The participant-level result of using the stated risk to decide what a person looks at, for three rules fixed
  here: also send to a person an ok at risk 0.2 or more and a prohibited at risk under 0.8; the same at 0.1 and
  0.9; and decide by risk alone (under 0.2 ok, 0.8 or more prohibited, in between a person). No threshold will be
  chosen on test results.

**Corrections to the scoring.** The medication agent's ingredient names are compared with the answer key as the
reference writes them, so that a salt name ("metoprolol succinate") is not counted as a wrong ingredient. In the
first development run this had marked 31 of 899 lines wrong and had blamed the medication agent for two wrong
decisions of the checkers. No count of right or wrong decisions changed.

**The reference search.** A product name whose words are all present in another order is now found when nothing is
found as written ("flu vaccine nasal spray"). The reference's data is unchanged.

**Unchanged:** the two questions, the primary and secondary outcomes, the two comparisons and their statistics, the
split, the rule specs, the model and its settings, and the rule that the test set is run once.

**The lock on the test set (section 7).** The two conditions for the test run are now enforced by the code. A real
model cannot review the test set until `python -m conmed.run freeze` has recorded the prompt version and the code
version in `data/test/freeze.json`. The freeze is refused until the rule audit is recorded with every rule
confirmed for the specs as they are. A review with other prompts or other code is refused, and so is a new freeze
once the set has been reviewed.

**Still to do before the test run (section 7):** a second development run with these changes; the rule audit; and
the prompt and code versions for the test run, to be written here.

### 10 December 2026, after the second development run and before any test-set run

The second development run is read in [development_log.md](development_log.md). All three systems decided all 143
cases right, so the development set no longer separates them. No model has been run on any test case.

**The cases (both sets).** In half of the lists, one everyday medication now has its dose or its start date marked
"not recorded". Reason: in the lists as first built, those words stood only on a planted medication whose right
answer is "needs a person" (16 of 16 development lists, 49 of 49 test lists), so that answer could be given from
the words alone, and a system that sent every such line to a person could not be caught. The fact that is left out
is one no rule needs: the rules engine must call the medication ok without it, and the criteria of all 30 trials
were searched for rules about stable doses or recently started medications (none concerns an everyday medication).
The decoy is drawn from a random stream of its own, and a comparison of the case files confirmed that no other
line, no planted medication and no answer changed. Two other ways in which the planted medication stands out were
found and are not fixed; they are limits (below).

**Outcomes (section 4), added:** every line right, meaning that every medication on the list has the status the
answer key gives it. It is stricter than the primary outcome and is reported beside it. Also reported: for the
lists with a decoy, how often the list is decided right and how often the decoy line itself is left alone.

**The systems (section 3).** An answer that must have one entry for every line of the list (both single agents, and
the team's medication agent) and leaves lines out goes back once with the line numbers. The rule in section 4 for a
line that is still left out is unchanged: it counts as ok. Reason: in the second development run one answer of the
medication agent had no usable entry and nothing noticed. The prompts are those of the second run, word for word.
They carry a new label, `2026-12-10b`, because the message of the new check is new text that a model can see.

**The order of the last steps (section 7), made exact and enforced by the code.**

1. The development set is run once more, with the frozen versions, on the lists with the decoys (round 3).
2. Round 3 opens the test set only if it passes a gate fixed here: every case reviewed by every system, no unsafe
   clear, and every system at 95% right decisions or more. The gate is there so that a fault in the code or in the
   cases shows on the development set and not on the test set. If it is not passed, development goes on, and this
   section will say so.
3. The rule audit is recorded with every rule confirmed.
4. The versions are recorded (`python -m conmed.run freeze` refuses unless 2 and 3 hold) and the test set is run
   once.

**Frozen for the test run:** prompt version `2026-12-10b`, code version `2026-12-10.2`. (The code version was
replaced on the same day: see the next entry.)

**Limits, added to section 8.** The planted medication is the only one of its drug classes on its list, and the only
line that is not an ongoing medication whenever there is such a line. A system does not have to find the relevant
medication among similar ones. With the saturated development set, this is the main reason to expect high scores
on the test set, and a result near the ceiling for all three systems will say more about the lists than about the
systems.

**Expectation for the test set, stated so that it can be wrong:** small differences between the systems; the
largest on rules that depend on FDA's table for transporters and for moderate inhibitors, where the agent without
tools has only what the model remembers.

### 10 December 2026, after the third development run and before any test-set run

**The test set is run without a person's check of the answer key.** Section 2 says that the key needs a person's
check before the test run counts, and since the first entry of this date the code refused to open the test set
without one. The check was not made: the repository's owner chose not to do it. The lock no longer asks for it.
This is a departure from the plan, made before any model was run on a test case, and it limits what the test
result can claim:

- "Right" on the test set means "as the answer key says". An AI assistant drafted the rule specs from the criterion
  texts, and only that assistant has read them against the criteria. A mistake in a spec counts right answers as
  wrong, or wrong ones as right.
- Every report says in its summary that no person has checked the key, for as long as that is so, and
  `data/test/freeze.json` records it for the test run.

**What was done instead.** Neither of these replaces a person's check.

1. *A second reading by the assistant that drafted the specs*, on 10 December, with no model output for any test
   case. It covered each of the 31 test-set rule specs against its criterion; the answer the key gives each of the
   296 planted medications of the test set; for each of the 20 test trials, the other criteria that mention
   medications, against the medications that the trial's lists expect to be allowed; and the reference's entries
   for CYP3A, P-gp and BCRP (the three parts of FDA's table that test-set rules use) against the FDA page as it
   stood on 10 December 2026 (last modified 29 May 2026), read through an automatic summary of the page. No rule
   spec changed (the specs hash is `979e50b042432896`, as before) and no entry of the reference. One fault was
   found in the lists of one trial (below). The reader is the author, so this is not an independent check.
2. *A table that shows where a mistake in the key would surface*: Table 13 of every report, fixed here before the
   test run. A list is named in it when all three systems give it the same decision and the key gives another.
   Such a list is a mistake in the key or in the case, or a mistake that all three systems share. The table does
   not say which, and nothing is rescored. Beside it the report gives each system's right decisions with those
   lists left out, which is what the system would score if every such list were a mistake in the key (a bound, not
   a corrected result), and counts the medication lines that all three systems grade the same way against the key.
   The two tests of section 5 do not depend on such lists, because a list that every system gets wrong counts for
   neither side of a paired comparison. The table cannot show a mistake in the key on which the systems disagree
   with each other, or one that they all share with the key. On the development rounds: for round 1 it has two
   lists, both under the one rule whose cases were found to be at fault at the time (I7 of NCT05287945: the case
   did not date the blood test from which the window is counted); for round 2 it is empty.

**The cases (test set only).** Rule E7 of NCT05519241 excludes "medications that affect coagulation, such as"
aspirin above 81 mg and the anticoagulants. That class is open, and fish oil, which can be counted in it, stood as
an everyday medication with the answer "ok" on 2 of that trial's 9 lists. Fish oil is now kept out of that trial's
lists. Six of the 336 test cases changed, all of that trial; their kinds and their right decisions did not. No
other test case and no development case changed (the case files were compared), so round 3 stands.

**The lock (section 7).** The test set opens when round 3 has passed its gate, which is unchanged, and
`python -m conmed.run freeze` has recorded the prompt version, the code version and, new, a hash of the rule specs.
A review of the test set is refused if any of the three differs from what was frozen, and a new freeze is refused
once the set has been reviewed. So the key cannot be changed after the test run without the code refusing.

**Unchanged:** the prompts (`2026-12-10b`), the agents, the tools, the drug reference, the development cases, the
outcomes, and the two comparisons and their statistics. Code version `2026-12-10.3` differs from `2026-12-10.2` in
the lock, in the reports (the note on the answer key and Table 13), in the lists of one test trial, in the notebook
and in the documents. Round 3 was run with `2026-12-10.2`.

**Frozen for the test run:** prompt version `2026-12-10b`, code version `2026-12-10.3`.

**Limits, added to section 8.** No person has checked the answer key.

**A correction to the first entry of this date.** It said that the test trials' criterion texts had been read again
"by the person who wrote the rule specs". An AI assistant drafted the rule specs, and it was that assistant that
read the texts again. The sentence now says so.

**A person can still make the check** (`python -m conmed.audit sheet`, then `record`), and the reports then quote
it. If it is made after the test run and rejects a rule, the test result stays as it was scored, and the rejected
rule is named beside it.

### 10 December 2026: two additions that do not rest on the test set's answer key

Written before either addition was run with a model, and without knowledge of any result of round 3 or of the test
set: neither had been reported back to the author of this plan when this entry was written.

**Why.** The test set's answer key is one reader's reading of real criteria, and no person has checked it (the
entry above). The two additions below ask what can be said without that reading. They are added beside the test
set. They do not replace it: real criteria are what the study is about.

**A. The constructed set: an answer key that is right by the way it was made.**

- *What it is.* 8 made-up protocols with 16 medication rules, one from each family of a small grammar
  (`conmed/constructed.py`): a glucocorticoid dose limit, with and without a duration; immunosuppressants, live
  vaccines and any vaccine within a number of days; CYP3A inhibitors, CYP3A inducers and a transporter from FDA's
  table; anticoagulants; a warfarin dose; antiplatelet drugs; growth factors; antibiotics; probiotics; herbal
  supplements; acid reducers. The numbers (limits, windows) are drawn from lists with a fixed seed.
- *How the text is made.* A rule is drawn first, as clauses in the format of the study's rule specs. Code then
  writes the criterion from the clauses, one sentence for each clause, and nothing else writes or changes that text
  (`docs/constructed_rules.md` shows every clause beside its sentence). So the meaning of a criterion is the rule it
  was written from, and no reading stands between the two. Three checks keep this true, each a test: no medication
  of the reference fits two clauses of a rule with different outcomes, so the order of the sentences cannot matter;
  the two rules of a protocol never allow and restrict the same medication; and every other criterion of a protocol
  is about age, laboratory values, pregnancy and the like and names no medication or kind of medication.
- *The lists.* 159, from the same generator as the other sets: 55 with a prohibited medication, 3 left to a medical
  monitor, 20 with a needed fact not recorded, 65 near misses, 16 with nothing planted; 79 have a decoy.
- *One difference in the rules engine, found while this set was read.* The engine checks a clause's window, then its
  duration, then its dose, and stops at the first fact the list does not record. For a rule with a dose limit and a
  duration it can therefore ask for a start date when the recorded dose is already under the limit, which is wrong:
  the answer does not depend on that date. The constructed rules use the exact reading (a fact is missing only when
  every recorded condition holds). The rules of the development and test sets keep the old order, because their
  case files were built with it and must not change. Every line of both sets (899 and 2,134) was graded both ways
  and no answer differs, so neither answer key is affected (`tests/test_rules.py`).
- *The run.* Once, with the prompts and code frozen for the test set. The code opens this set only with the test
  set.
- *What is reported.* The outcomes of section 4 for each system, with intervals that resample the 8 protocols. The
  two comparisons of section 5 are computed here too and are secondary: 8 protocols give wide intervals. Table 13
  is shown as for the other sets. A list that all three systems decide against this key cannot be a misreading by
  the key's author, so each such list will be read and its cause named: a mistake the systems share, or a fault in
  a sentence, in the generator or in the drug reference.
- *What it can and cannot show.* It shows whether a system applies a rule whose meaning is certain. It does not show
  whether a system finds and reads a rule in a real protocol: these protocols are far tidier than real ones. And it
  still rests on the drug reference for which products belong to a class.
- *Expectation, stated so that it can be wrong:* all three systems at or near the ceiling. A system that does clearly
  worse here than on the test set would point at the generated wording, and that would be looked into.

**B. Reliability without an answer key.**

- *The lists.* 60 lists of the test set, drawn once with a fixed seed, every kind of list in proportion to its share
  of the set (22 with a prohibited medication, 21 near misses, 9 with a fact not recorded, 7 with nothing planted, 1
  left to a person). The kind is used to choose lists and nowhere in the scoring.
- *The variants.* Each list is written again in four ways, 240 variants in all: the same list word for word; the
  same lines in another order; the same products under other names of the drug reference (a brand for a generic
  name or the reverse, on 4 to 8 lines of a list; names that carry a strength are left alone); and one more
  everyday medication, placed anywhere on the list. None changes the right answer for the lines that were there.
- *The run.* All three systems review every variant once: 720 reviews, with the frozen prompts and code. The code
  refuses to start until the test run is complete. The variants are test-set lists in another writing, so nothing
  from this run goes into the test result, and nothing is changed after it.
- *The comparison.* A system's answer to a variant against the same system's answer to the original list, which the
  test run stored. For each system and kind of variant: the share of lists with the same decision, with an interval
  that resamples trials; the lists on which every line has the same status; the lines with the same status; and
  the decisions that changed, by direction. For the added medication: how often the decision is less strict than
  for the original list, which cannot be right, and what the added medication was called. Nothing is tested.
- *No answer key.* The scoring reads the reviews and the map of line numbers only. A test replaces every right
  answer in the case files with a wrong one and checks that no number moves (`tests/test_reliability.py`).
- *How to read it.* The word-for-word variant is the floor: it shows how much a system varies when nothing changes.
  The other three are read against it. Agreement with itself is not correctness: a system that is wrong the same
  way every time scores perfectly. One review of each variant is made, so small differences mean little.

**The lock, and the versions.** The lock on the test set now goes by the version in which anything a review depends
on last changed (`REVIEW_CODE` in `conmed/run.py`: `2026-12-10.3`), not by the version of the whole package. A test
holds a hash of those files: the agents and their prompts, the agent loop, the code checks, the tools, the model
client, the reading of criteria, the drug reference, the trials and the lists of both sets. They are byte for byte
what version `2026-12-10.3` shipped. So a test run begun with that version can be finished and scored with this one
(`2026-12-10.4`), which adds the two sets above, their scoring and their notebook steps.

**Frozen for the test run, unchanged:** prompt version `2026-12-10b`, review code `2026-12-10.3`.

### 12 December 2026, after the test run: what was added once the results had been read

**The runs.** The test set was run once, on 10 and 11 December 2026 (23:25 to 00:09 UTC), with prompt version
`2026-12-10b` and review code `2026-12-10.3`, as frozen in `data/test/freeze.json` before its first review. All
1,008 reviews succeeded at the first attempt and none was repeated. The constructed set (477 reviews) and the
reliability checks (720 reviews) followed in the same session, with the same prompts and code. The third
development run (429 reviews) had passed the gate earlier that day.

**What is reported as fixed.** Every table of `results/*/claude-haiku-5-5/prompts-2026-12-10b/report.md` was written
by code that was in the repository before the run, and is in the repository as the run wrote it.
`python -m conmed.evaluate --rescore` rebuilds each table from the stored reviews, byte for byte. The headline
numbers were also counted again from the stored reviews outside the scoring code, and agree.

**What was added after the results had been read.** One analysis, in `conmed/posthoc.py`, written to
`posthoc.md` and four `posthoc_*.csv` files beside each report. It was not fixed in advance and is labelled so
wherever it is used.

- *The question.* The team decided 27 test lists against the key and one agent with the same tools decided one.
  Reading those 27 raised a question the plan had not asked: do the team's wrong lines come from the rules of the
  answer key, or from other criteria of the protocol?
- *What it counts.* For every medication line that a system graded against the key: whether the criterion the
  system cited is a rule of the answer key, another criterion of the protocol, or none. For the team: what the
  checker of the criterion under test said about the planted medication, apart from the other checkers; and every
  other criterion under which a checker graded a line against the key, with how often the rule reader picked it and
  how often its checker called it a medication rule.
- *What it does not do.* It grades nothing again. Every list counts as the answer key has it, and no number of any
  report changes (`tests/test_posthoc.py`).
- *What it cannot show.* Whether the key or the team is right about those other criteria. The key takes only rules
  that can be read one way and leaves out criteria that hand a medication to someone's judgment; no person has
  checked that choice. `posthoc.md` prints the criteria word for word so that a reader can judge.

**A reading, not a count.** The development log sorts the seven criteria behind the team's wrong decisions into
three kinds (a catch-all that leaves "any condition or treatment" to the investigator; a criterion about a disease;
a criterion on immunosuppression that leaves the time frame or the effect to judgment). That sorting was done by
reading, by the same AI assistant that drafted the answer key, and it is stated as such.

**Nothing a review depends on was changed after the run.** The prompts, the agents, the code checks, the tools, the
rule specs, the lists and the drug reference are byte for byte what the test run used (the hash in
`tests/test_run_safety.py` still holds). Package version `2026-12-12.1` adds `conmed/posthoc.py`, its tests, the
stored reviews and results, and the write-up. Version `2026-12-12.2` adds only the citation file (`CITATION.cff`)
and `pytest.ini`, which lets a bare `pytest` command find the package.

**The test set is spent.** Its lists and their results have now been read. Any change to a prompt, an agent or a
code check from here on would be fitted to them, so it has to be tested on trials that neither set contains.
