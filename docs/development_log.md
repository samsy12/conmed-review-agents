# Development log

What each run showed, what was changed afterwards, and why: three rounds on the development set, then the one run
of the held-out test set, the constructed set and the reliability checks. The test set was not touched until the
prompts and the code were frozen (see [analysis_plan.md](analysis_plan.md)). The numbers of the three development
rounds come from the set on which the prompts were tuned, so they are optimistic.

## Round 1: 10 December 2026

Model `claude-haiku-5-5`, prompt version `2026-12-05`, code version `2026-12-05.1`. 143 cases from 10 trials, three
systems, 429 reviews, no failed call. About 16 minutes and $1.17. The cases and the stored reviews of this round are
in `data/history/round1/`, the tables in `results/history/round1/`. `python -m conmed.evaluate --rescore` rebuilds
the tables from the stored reviews.

### Result

| System | Right decision (95% CI) | Unsafe clears | Wrong exclusions | Model calls per case | Tokens per case | Seconds per case, median |
| --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 92% (83 to 97) | 0 of 70 | 0 of 92 | 1.0 | 4,624 | 3.9 |
| One agent with tools | 97% (91 to 100) | 0 of 70 | 0 of 92 | 1.6 | 8,718 | 5.3 |
| Team | 80% (67 to 91) | 0 of 70 | 0 of 92 | 8.5 | 31,625 | 15.7 |
| Team, before its verifier | 89% (78 to 97) | 0 of 70 | 0 of 92 | | | |

Tools helped one agent: +5 points (+1 to +9), 7 cases against 0. The team did worse than one agent with the same
tools: -16 points (-30 to -6), 3 cases against 26, at 3.6 times the tokens.

No system cleared a list that had a restricted medication, and none called a violation that was not there. Every
wrong decision was the same kind: a list sent to a person that should have been decided.

### What went wrong in the team

All 28 wrong decisions of the team were read case by case.

**1. The verifier stopped 12 right alerts and no wrong one.** It checked 47 alerts, all of them right.

- Six failed the quote check. The checker did not quote the criterion. It quoted the rule reader's checklist, or put
  the criterion in its own words. Criterion E2 of NCT02830724 reads "Concurrent systemic steroid therapy." The
  checker's evidence was "Exclude patients currently receiving systemic steroids".
- Six failed the lookup check. In three, the checker had converted a methylprednisolone dose with
  `prednisone_equivalent`, which answers only for a steroid the reference has, but the verifier counted `drug_facts`
  alone. In the other three the checker relied on what the model knows (FluMist, M-M-R II, warfarin).

**2. The rule reader picked criteria that are not medication rules, and their checkers hedged.** It found the
criterion under test in 123 of 123 cases, but it picked 3.9 criteria per case, and only 241 of the 563 it picked are
rules of the answer key. A checker that is handed "Adequate washout must be followed per protocol." (I18 of
NCT07297667) cannot apply it, and it cannot say so either: its only choices were to report nothing or to send
medications to a person. It sent every medication on the list to a person, in six cases, two of them lists with
nothing planted. Three more cases went the same way: two under criteria about autoimmune disease that mention how
the disease is treated, and one under a criterion about earlier immunotherapy.

**3. One criterion counts its time window from an event the case did not date.** I7 of NCT05287945 allows no
growth factor "within 3 weeks prior to the blood test". The case gave one reference date and called it the planned
first dose. Five team cases, five of the agent without tools and two of the agent with tools said that a person
must decide, because the date of the blood test was not given. That is a fair reading. The fault was in the case.

**4. Two hedges at the edge of a class.** A steroid injection into the knee under "any other form of
immunosuppressive medications", and melatonin under "herbal supplements".

**The pattern behind 2 and 4.** The team marked 38 allowed medications as needs_review. Their stated risk of being
prohibited had a median of 0.10 and never exceeded 0.50, while every one of the 51 prohibited medications had a
risk of 0.60 or more. So the checkers' doubt was already in the risk, and the status said it a second time. One
agent that sees all the criteria hedges once. A team of checkers hedges once per checker, and the merge keeps the
strictest status, so the team's hedges add up.

### What else the run showed

- **An agent's right answer is not always a traced one.** One agent with tools raised 50 alerts, all right, and all
  50 quote the criterion's own words. But only 19 rest on a lookup of the drug's class or on a drug the criterion
  names. For the rest it identified the product and then relied on what the model knows: 12 of 12 vaccine alerts,
  3 of 3 growth-factor alerts, 9 of 16 steroid alerts. The team's 35 standing alerts all rest on a lookup, because
  its gate lets nothing else through.
- **The single agents' errors** were the blood-test window (above), NSAIDs under "NSAID use for pain is allowed"
  (sent to a person because the list gives no reason for use), and low-dose steroids under ">10 mg ... or any form
  of immunosuppressive therapy". The agent without tools also sent acid reducers to a person under a criterion
  about conditions that affect absorption.
- **Two faults in the scoring**, found by reading the rows behind the tables. The medication agent was marked wrong
  on 31 of 899 lines, almost all of them salt names: "metoprolol succinate" where the reference says "metoprolol".
  That also blamed the medication agent for two wrong decisions that were the checkers'. Ingredient names are now
  compared as the reference writes them: 899 of 899. No decision count changed.
- **One fault in a tool.** The medication agent asked for "flu vaccine nasal spray"; the reference knew "nasal
  spray flu vaccine" and found nothing.
- **Two things that had only been tested against a stand-in held on the real services:** the LangGraph team gave
  the same answers as the plain-Python team on 143 of 143 dry-run cases with the real LangGraph package, and the
  tool loop made its round trip on the real endpoint.

### What was changed, and why

Prompt version `2026-12-10`, code version `2026-12-10.1`. Each change answers a finding above.

| Finding | Change | Where |
| --- | --- | --- |
| Right alerts stopped for a bad quote or a missing lookup | The code checks now also run inside each checker. An answer that fails goes back once, with the reason, and the checker may correct the quote or do the lookup. The gate on the merged answer stays. An alert that the checker takes back is not cleared: it goes to a person | `conmed/runtime.py` (the `validate` hook), `conmed/agents.py` (`check_rule`), `conmed/verify.py` |
| The converter did not count as a lookup | `drug_facts` and `prednisone_equivalent` both count, under any name the reference knows for the ingredient | `conmed/verify.py` |
| Checkers quoted the rule reader's notes | The checker's message sets the criterion apart as the only text that may be quoted, and labels the notes as a reading aid | `conmed/agents.py` (`checker_message`) |
| Criteria picked that are not medication rules | One definition of a medication rule, shared by every prompt that needs it, with a test: would the criterion exclude a person who takes this kind of medication for any reason at all? A criterion about a named disease is not one, even when it mentions the treatment. Nor is one that points to a list or a protocol that was not given | `conmed/agents.py` (`SCOPE`) |
| A checker could not say "this does not apply" | It can now (`applies: false`). Its other findings are then dropped; an alert never is | `conmed/agents.py` (`clean_findings`) |
| needs_review used as a safe default | It is defined narrowly for every system: the criterion itself leaves the medication to a person, or the list marks a needed dose or date as not recorded. Doubt goes into the risk. In the team, a needs_review must name one of the two as its basis, and code sends back one that has neither | `conmed/agents.py` (`TASK`), `conmed/verify.py` (`escalation_problems`) |
| The blood-test window | Every case now says that the screening tests, registration or enrollment and the first dose all fall on the reference date. Nothing else in any case changed | `conmed/cases.py` |
| Hedges at the edge of a class, and exceptions by reason for use | Two reading rules for every system: a specific rule in a criterion beats a broader phrase beside it; where an exception depends on why a medication is taken, assume the usual reason | `conmed/agents.py` (`TASK`) |
| Salt names | Ingredient names are compared as the reference writes them, in the scoring and in the code checks | `conmed/knowledge/` (`canonical`), `conmed/evaluate.py`, `conmed/verify.py` |
| "flu vaccine nasal spray" | A name whose words are all there in another order is found, when nothing is found as written | `conmed/knowledge/` (`find`) |

The stored reviews now keep a short form of every lookup's result, so the code checks can be run again on any
stored review. Three tables were added to the report: what became of each answer the guardrail sent back, how many
alerts of every system can be traced, and what a few fixed ways of using the risk would send to a person.

One change answers no finding. The plan says that the test set is run once, after the prompts are frozen and the
answer key has been checked. That is now enforced: `python -m conmed.run review --set test` refuses a real model
until `python -m conmed.run freeze` has recorded the prompts and the code, and the freeze refuses until the check
is complete.

Not changed: the model, the drug reference's data, the rule specs, the medications and the answer key of every case
in both sets, the split, the two comparisons and their statistics.

### What round 2 should show

Stated before the run, so that it can be wrong.

1. The guardrail repairs alerts: corrected alerts appear in Table 8, and fewer than 12 right alerts go to a person.
2. The rule reader still finds the criterion under test in every case, and picks fewer than 3.9 criteria per case.
3. Fewer lists with nothing restricted are sent to a person (round 1: team 12, one agent with tools 4).
4. **Unsafe clears stay at zero.** Every change above pushes away from needs_review, and a checker can now say that
   its criterion does not apply. If a restricted list is cleared in round 2, the new rules went too far, and that
   comes before anything else.

If the team still does worse than one agent with the same tools, that is the finding, and the test set will say
whether it holds on trials the prompts were not tuned on.

## Round 2: 10 December 2026

Model `claude-haiku-5-5`, prompt version `2026-12-10`, code version `2026-12-10.1`. The same 143 cases with the new
header line, 429 reviews, no failed call. About 16 minutes and $1.19. Cases and reviews are in
`data/history/round2/`, the tables in `results/history/round2/`.

### Result

| System | Right decision | Every line right | Unsafe clears | Wrong exclusions | Model calls per case | Tokens per case |
| --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 143 of 143 | 143 of 143 | 0 of 70 | 0 of 92 | 1.0 | 5,130 |
| One agent with tools | 143 of 143 | 143 of 143 | 0 of 70 | 0 of 92 | 1.6 | 9,203 |
| Team | 143 of 143 | 143 of 143 | 0 of 70 | 0 of 92 | 7.4 | 33,012 |

Every system gave every one of the 899 medication lines the status the answer key gives it. The scoring was checked
before this was believed: the tables were rebuilt from the stored reviews, the lines were compared with the key
outside the scoring code, and answers were read. They reason from the rules they were given ("the specific
corticosteroid rule governs over the broader immunosuppressive phrase"; "36 days before the reference date, which is
outside the 4-week window").

### The predictions

1. *The guardrail repairs alerts.* **Half wrong.** No right alert went to a person (round 1: 12). But the guardrail
   repaired nothing, because it had nothing to send back: all 51 alerts carried a quote from the criterion and
   rested on a lookup in the checker's first answer. The fix was the checker's instructions and the layout of its
   message. Whether the send-back repairs anything with a real model is still not measured.
2. *The rule reader finds every criterion under test and picks fewer criteria.* **Right.** 123 of 123, and 2.9
   criteria per case instead of 3.9.
3. *Fewer clear lists are sent to a person.* **Right.** None, for any system (round 1: team 12, one agent with
   tools 4).
4. *Unsafe clears stay at zero.* **Right.**

### What the result means

**The development set can no longer tell the systems apart.** Three things explain a perfect score, and none of
them is that the task is solved.

- The prompts were fitted to this set. The reading rules written after round 1 name the situations these ten trials
  contain. That is what a development set is for, and it is why its numbers do not count.
- Round 1's differences between the systems came from a task that was not fully specified, not from the
  architectures. Once every system was told when "needs a person" applies and what counts as a medication rule, the
  agent without tools was as right as the team.
- The lists are easy in ways that real lists are not. This was checked on the case files of both sets, with no
  model involved. (a) "Not recorded" stood only on a planted medication whose right answer is "needs a person", in
  16 of 16 development lists and 49 of 49 test lists, so that answer could be given from two words. (b) The planted
  medication is the only one of its drug classes on its list, in every list. (c) Whenever a list has a line that is
  not an ongoing medication, it is the planted one.

**What the team added was not accuracy.** It cost 3.6 times the tokens of one agent with tools and 6.4 times those
of one agent without. What it has that the others do not is a trace: all 51 of its alerts rest on a lookup of the
drug's class or on a drug the criterion names, against 17 of 51 for one agent with tools and 3 of 51 without.

### What else the run showed

- **A hand-off failed silently.** In one of 143 team reviews the medication agent looked up all eight products and
  then returned an answer with no usable entry. Nothing noticed. The checkers read the list themselves and the
  decision was right, because the right answer happened to be "needs a person". On a list with a prohibited
  medication the gate would have sent a right alert to a person ("the medication agent did not identify this
  product").
- **The checkers used their new right to say no.** They called 43 of the 408 criteria handed to them "not a
  medication rule", and never a rule of the answer key.
- **The same input does not give the same output.** The rule reader gets the same text for every case of a trial.
  For one trial it picked between 2 and 10 criteria over 12 runs. It picked the criterion under test every time.
- **The stated risks separate cleanly.** No allowed medication got a risk above 0.30 from any system, and no
  prohibited one a risk below 0.85.

### What was changed, and why

Prompt version `2026-12-10b`, code version `2026-12-10.2`. The prompts are those of round 2, word for word; the new
label marks the new check on incomplete answers, whose message a model can see.

| Finding | Change | Where |
| --- | --- | --- |
| "Not recorded" gave the answer away | In half of the lists of both sets, one everyday medication now has its dose or its start date marked "not recorded". No rule needs that fact: the rules engine must still call the medication ok, and the criteria of all 30 trials were searched for rules about stable doses or recent starts (none concerns an everyday medication). Sending such a line to a person is now a countable mistake. No other line of any list changed, and no answer | `conmed/cases.py` (`_decoy`) |
| An answer with lines left out went unnoticed | Every answer that must have one entry per line (both single agents, and the medication agent) is checked for it. An incomplete one goes back once with the line numbers. A list sent as JSON text, or "Line 3" for 3, is now read | `conmed/agents.py` (`missing_lines`, `_items`, `_line`) |
| A right decision can hide a wrong line | The report adds a stricter outcome: every line of the list has the status the answer key gives it | `conmed/evaluate.py` |
| Nothing tested that the pipeline itself leaves a right answer alone | The stand-in model can now answer by the key with no planted mistake. A test runs it through all three systems on all 479 cases and requires every line to come out as the key has it | `conmed/fakes.py`, `tests/test_team.py` |
| The freeze depended on a person remembering the order of steps | The code refuses to open the test set unless the development set has been run in full with the same prompts, with no unsafe clear and every system at 95% right decisions or more | `conmed/run.py` (`dev_gate`) |

Not changed: the prompts, the rule specs, the drug reference, the planted medication of every case and its answer,
the two comparisons and their statistics. Not fixed, and listed as a limit: the planted medication still stands out
in the ways (b) and (c) above.

### What round 3 should show

Round 3 runs the frozen prompts on the development lists with the decoys. Stated before the run.

1. It passes the gate: every case reviewed, no unsafe clear, every system at 95% or more.
2. Some decoy lines are sent to a person, by every system, but few: under 5 of the 82 lists that have one. There is
   no expectation which system handles them best. A checker sees one criterion and can ask whether that criterion
   needs the missing fact; a single agent has to ask it for thirty criteria at once.
3. If an answer comes back incomplete, the send-back completes it.

If round 3 does not pass the gate, the test set stays closed and development goes on. If it passes, the test set is
run once with these versions, and its result is the study's result, whatever it is. The expectation for it, so that
it can be wrong: small differences between the systems, largest on the rules that depend on FDA's table for
transporters, where the agent without tools has only what the model remembers.

## Round 3: 10 December 2026

Model `claude-haiku-5-5`, prompt version `2026-12-10b`, code version `2026-12-10.2`. The 143 development lists with
the decoys, 429 reviews, no failed call. About 15 minutes and $1.15. The reviews are in `data/dev/reviews.jsonl`, the
tables in `results/dev/claude-haiku-5-5/prompts-2026-12-10b/`.

### Result

| System | Right decision | Every line right | Unsafe clears | Wrong exclusions | Model calls per case | Tokens per case |
| --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 143 of 143 | 143 of 143 | 0 of 70 | 0 of 92 | 1.0 | 5,132 |
| One agent with tools | 143 of 143 | 143 of 143 | 0 of 70 | 0 of 92 | 1.6 | 9,312 |
| Team | 143 of 143 | 142 of 143 | 0 of 70 | 0 of 92 | 7.1 | 31,404 |

The gate passed. The test set was run about two hours later.

### The predictions

1. *It passes the gate.* **Right.**
2. *Some decoy lines are sent to a person, by every system, but few.* **Wrong.** No system sent a decoy line to a
   person. Both single agents called all 82 ok. The team called 81 ok and one prohibited, on the list below.
3. *An incomplete answer is completed by the send-back.* **Not tested here:** no answer came back incomplete. On the
   test set one did (the agent without tools), and the send-back completed it.

### What this round showed and nobody read

On one list (`NCT02830724-E2-P4`) a checker was handed inclusion criterion I17, which is about bilirubin and ends
"Patients must have completed any prior systemic therapy at the time of enrollment". It called all six everyday
medications on the list prohibited, as systemic therapy that was not completed. The list had a prohibited
medication anyway, so the decision was right, and the gate counts decisions. This is the failure that decided the
test set, seen once in 143 lists. The tables of round 3 were not read before the test run. The gate that opens the
test set counts decisions, and it had passed.

## The test run: 10 and 11 December 2026

Model `claude-haiku-5-5`, prompt version `2026-12-10b`, review code `2026-12-10.3` (package `2026-12-10.4`), the
team on LangGraph. The freeze was recorded at 23:25 UTC; 336 lists by three systems, 1,008 reviews in 44 minutes,
none failed and none repeated. About $3.79. The reviews are in `data/test/reviews.jsonl`, the tables in
`results/test/claude-haiku-5-5/prompts-2026-12-10b/`. The run was made once and nothing was changed after it.

### Result

| System | Right decision (95% CI) | Every line right | Unsafe clears | Wrong exclusions | Clear lists sent to a person | Model calls per case | Tokens per case | Seconds per case, median |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 332 of 336, 99% (96 to 100) | 332 of 336 | 3 of 176 | 1 of 212 | 0 of 160 | 1.0 | 6,196 | 3.9 |
| One agent with tools | 335 of 336, 100% (99 to 100) | 335 of 336 | 1 of 176 | 0 of 212 | 0 of 160 | 1.6 | 10,934 | 5.5 |
| Team | 309 of 336, 92% (85 to 98) | 291 of 336 | 0 of 176 | 11 of 212 | 16 of 160 | 10.2 | 48,662 | 20.1 |

The two comparisons fixed in advance:

| Comparison | Difference in right decisions (95% CI) | Only the first right | Only the second right | p, Holm-adjusted |
| --- | --- | --- | --- | --- |
| One agent with tools against one agent without | +1 point (-1 to +4) | 4 | 1 | 0.375 |
| Team against one agent with tools | -8 points (-15 to -1) | 1 | 27 | <0.001 |

The team lost to one agent with the same tools, and the difference is not chance. It caught all 124 prohibited
medications and called no restricted list clear. Its 27 wrong decisions are 16 clear lists sent to a person, 5
clear lists called a violation, and 6 lists that needed a person called a violation. No list is decided against the
key by all three systems (Table 13 of the report is empty).

### The expectation, stated before the run

*Small differences between the systems, largest on the rules that depend on FDA's table for transporters, where the
agent without tools has only what the model remembers.* **Right for the single agents, wrong for the team.**

- All four wrong decisions of the agent without tools are under one criterion (`NCT06995677` E23: moderate and
  strong CYP3A4 inhibitors and inducers, P-gp and BCRP inhibitors). It did not know that FDA's table lists
  ticagrelor and febuxostat as BCRP inhibitors and ciprofloxacin as a moderate CYP3A inhibitor, and it took
  modafinil for a moderate inducer. With the lookup tools the same agent got all four right.
- The one wrong decision of the agent with tools is the reverse mistake. Criterion I31 of `NCT03866382` names
  phenobarbital among its strong CYP3A4 inducers. The lookup says FDA's table lists it as moderate, and the agent
  let the lookup overrule the criterion's own words. The team got this list right.
- The team was 8 points below, and not on FDA's table: it decided all 32 lists of that family right.

### Why the team lost

Read after the run, with a count that was not fixed in advance (`conmed/posthoc.py`; `posthoc.md` beside the
report).

**Every wrong decision of the team came from a criterion that the answer key does not treat as a medication rule.**
The team graded 121 medication lines against the key, in 45 lists. Not one of them cites a rule of the answer key.
On the key's own 31 rules the team made no mistake: the rule reader picked the criterion under test in 296 of 296
lists, and the checker of that criterion graded the planted medication as the key has it in 296 of 296. In 19 of
them another checker, applying another criterion, then flagged the same medication, and the merge keeps the
strictest status.

Seven criteria, in 5 of the 20 trials, account for all 27 wrong decisions. Sorted by reading (the count is in
`posthoc_other_criteria.csv`, the sorting is the author's):

| Kind of criterion | Wrong decisions | Example |
| --- | --- | --- |
| A catch-all that leaves "any condition or treatment" to the investigator (3 criteria) | 12 | `NCT06673329` E16: "Any medical condition or treatment for a condition that, in the opinion of the investigator, might interfere with participation in the study [...]". Its checker sent everyday medications to a person in 19 of that trial's 22 lists: levothyroxine, statins, acetaminophen |
| A criterion about a disease (2 criteria) | 9 | `NCT07469683` E2 is about brain metastases; patients who have them and are eligible "shall not have received corticosteroid therapy for at least 2 weeks". Its checker applied the two weeks to every participant, although no list shows brain metastases; four of its six reasons say as much |
| A criterion on immunosuppression that leaves the time frame or the effect to judgment (2 criteria) | 6 | `NCT06673329` E20: "administration of immunosuppressants in a time frame that would impede interpretation of brodalumab administration". Its checker sent prednisone to a person three times and called it prohibited once |

What this says about the design:

- **The cost of one criterion per checker is scope.** A checker sees one criterion and is asked whether it
  restricts a medication on the list. It cannot see that another criterion of the same protocol already governs
  steroids with a dose limit, so the rule "the specific rule beats the broader phrase" has nothing to work on. One
  agent that reads all the criteria applied that rule and did not apply the catch-alls. Every system had the same
  instructions about diseases and about what a medication rule is.
- **More chances, strictest answer.** On these trials the rule reader picked 5.1 criteria per list (2.6 on the
  development set), and only 639 of the 1,704 picks were rules of the answer key. Each pick is one more checker
  that can be wrong, and one wrong checker decides the list.
- **The code checks cannot catch it.** The gate examined 136 alerts and passed all 136, 12 of them wrong. Each of
  the 12 quoted the criterion's own words and rested on a lookup. A referral under a catch-all names its basis
  correctly too: the criterion does leave it to the investigator. The checks test whether a finding is supported by
  its evidence. Whether the criterion is a medication rule at all is a question they do not ask. The send-back was
  used four times (one alert, three referrals without a basis) and changed no decision.
- **The development set did not contain it.** Ten trials are not enough kinds of criteria. The prompts name the
  situations those ten trials have; the 20 test trials had catch-alls that the prompts do not name.

**Where a reader might side with the team.** The answer key takes only rules that can be read one way, and counts
the six lists of the third kind as wrong. In four of them the team sent prednisone to a person under a criterion
that does speak of immunosuppressants and does leave the matter to judgment. A pharmacist might call that right.
The other two of the six were called prohibited, which the criterion does not support, and the 21 wrong decisions
of the first two kinds have no such excuse. No person has checked the key, and nothing was rescored.

## The constructed set: 11 December 2026

The same prompts and code, in the same session: 159 lists for 8 made-up protocols, 477 reviews in 15 minutes, none
failed. About $0.96. Tables in `results/constructed/claude-haiku-5-5/prompts-2026-12-10b/`.

| System | Right decision (95% CI) | Unsafe clears | Wrong exclusions | Tokens per case |
| --- | --- | --- | --- | --- |
| One agent, no tools | 155 of 159, 97% (94 to 100) | 2 of 78 | 2 of 104 | 3,701 |
| One agent with tools | 159 of 159 | 0 of 78 | 0 of 104 | 8,078 |
| Team | 158 of 159, 99% (98 to 100) | 1 of 78 | 0 of 104 | 22,636 |

*Expectation, stated before the run: all three at or near the ceiling.* **Right.** No list is decided against this
key by all three systems, so there was no such list to read. Every line that any system graded against the key
was read instead; there are five.

- The agent without tools made the same kind of mistake as on the test set, four times: it did not know two BCRP
  inhibitors of FDA's table (ticagrelor, febuxostat again), remembered pantoprazole as one, and remembered
  phenobarbital as a strong CYP3A inducer.
- The team's one mistake is an unsafe clear, and it is a hand-off that failed. The rule reader left criterion E6 of
  one protocol ("Current use of medications that FDA's table of examples lists as inhibitors of BCRP.") out in 8 of
  that protocol's 24 lists, and 3 of the 8 are lists whose planted medication it governs. What the rule reader
  leaves out no checker sees. Twice the planted medication was allowed, so nothing showed; once it was curcumin,
  which is prohibited, and the list was called clear.
- With every other criterion plainly about something else, the team graded no line under a criterion outside the
  key (`posthoc.md`), and it was level with one agent with tools: 158 against 159. That fits the reading of the
  test set: the team applies a rule as well as one agent does, and loses where a protocol has criteria that only
  look like medication rules.

## The reliability checks: 11 December 2026

60 test-set lists, each written again in four ways, 720 reviews in 31 minutes, none failed. About $2.63. No answer
key is used. Tables in `results/reliability/claude-haiku-5-5/prompts-2026-12-10b/`.

| System | The same list again | Lines in another order | Other names | One more medication | All 240 | Lines with the same status |
| --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 60 of 60 | 60 of 60 | 60 of 60 | 60 of 60 | 240 of 240 | 1,548 of 1,548 |
| One agent with tools | 60 of 60 | 60 of 60 | 60 of 60 | 60 of 60 | 240 of 240 | 1,548 of 1,548 |
| Team | 57 of 60 | 58 of 60 | 59 of 60 | 59 of 60 | 233 of 240 | 1,494 of 1,548 |

Both single agents gave every one of the 1,548 lines the status they had given it in the test run. That was checked
before it was believed: every variant review was made after the original, none of the 180 word-for-word repeats
has the original's token count, and the counts were made again outside the scoring code.

The team changed 7 decisions, 3 of them on the list that had not changed at all. One list was a violation in the
test run and clear when reviewed again word for word. Of the 54 lines on which the team disagrees with itself, 53
involve only criteria outside the answer key: flagged in one review and not in the other, or flagged differently.
So the scope mistake is not even a stable one: a checker given the same criterion and the same list applies it one
time and not the next. The 54th line is a prohibited medication that was sent to a person the second time.

## What the study showed

1. **One agent with lookup tools was the best system on every count but one.** Most right decisions on the test set
   (335 of 336), on the constructed set (159 of 159), the same answer every time (240 of 240), a quarter of the
   team's tokens. The count it loses is the trace: 43 of its 123 alerts rest on a lookup made during the review or
   on a drug the criterion names; all 136 of the team's do.
2. **Tools fix what the model misremembers.** Every wrong decision of the agent without tools, on both sets, is a
   drug it placed wrongly in FDA's table.
3. **The team applied rules as well as one agent and lost on scope.** It never misapplied a rule of the answer key.
   It lost by treating seven other criteria as medication rules, in a quarter of the trials, and not the same way
   twice.
4. **The team's safety margin is not shown.** It called no restricted list clear on the test set, against one for
   the agent with tools. On the constructed set it is the other way round, one against none. One list either way.
5. **Checks on evidence do not check scope.** Every wrong alert of the team passed all five code checks.
6. **A perfect development score predicted nothing.** All three systems were at 143 of 143 before the test run.

What would be changed next, and none of it has been tried: decide once for each protocol, with every criterion in
view, which criteria are medication rules, and reuse that for every list of the trial; show each checker the other
rules of the protocol, so that a specific rule can beat a general one; keep catch-all criteria out of the per-line
decision and report them once for the participant. The test set is spent, so any of this has to be tested on
trials that neither set contains.
