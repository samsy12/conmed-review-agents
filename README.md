# conmed-review-agents
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25256341.svg)](https://doi.org/10.5281/zenodo.25256341)

Tool-using LLM agents that check a clinical-trial participant's medication list against the trial's eligibility
criteria, and a study of whether a team of agents does that better than one agent. On a held-out test set it did
not, and the study shows why.

Every alert has to be traceable to the criterion's own words and to a lookup the agent really made. Every
medication gets a probability of being prohibited. Anything the system cannot settle goes to a person.

> **Status (12 December 2026): the study has been run.** On the held-out test set (336 medication lists from 20
> trials, run once, with the prompts and the code frozen beforehand) one agent with lookup tools decided 335 lists
> as the answer key has them, one agent without tools 332, and the team 309. **The team lost** by 8 points (95% CI
> 1 to 15) and used 4.5 times the tokens. Every one of its 27 wrong decisions came from a checker applying a
> criterion that the answer key does not treat as a medication rule; under the key's own rules it made no mistake.
> What the team bought is a trace: all 136 of its alerts quote the criterion and rest on a lookup, against 43 of
> 123 for one agent with tools. [Results](#results) has the tables, and
> [docs/development_log.md](docs/development_log.md) the full reading.
>
> **No person has checked the answer key.** An AI assistant drafted it from the criterion texts, and every report
> says so. "Right" in every table means "as that key says". Two further runs do not rest on that key: a constructed
> set whose criteria were written from their rules by code, and reliability checks that compare each system with
> itself and use no key at all.
>
> This is a research prototype with a small drug reference. It must not be used for patient care.

## The task

Trial protocols restrict other medications in ways that are tedious to check by hand: some drugs by name, some by
class, some above a dose, some within a time window. Two criteria of a real kidney-cancer trial
([NCT05665361](https://clinicaltrials.gov/study/NCT05665361)):

> **E8.** Participants receiving systemic corticosteroids at doses equivalent > 10 mg/daily of prednisone [...]
> Note: participants on steroids through a route known to result in minimal systemic exposure (topical, intranasal,
> intro-ocular, or inhalation) are eligible
>
> **E12.** Participants taking medications that are strong inhibitors or inducers of CYP3A [...]

One line from each of five of the study's lists for that trial, and the right answer:

| On the list | Right answer | Why |
| --- | --- | --- |
| `Sporanox 200 mg PO daily; ongoing, started 2026-06-23` | prohibited (E12) | Itraconazole is a strong CYP3A inhibitor in FDA's table |
| `Cartia XT 180 mg PO once a day; ongoing since Nov 2024` | ok | Diltiazem is a moderate inhibitor; E12 says strong |
| `methylprednisolone 16 mg once daily; ongoing, started 2025-07-23` | prohibited (E8) | 16 mg equals 20 mg of prednisone |
| `prednisone 10 mg once a day; ongoing, started 2026-08-01` | ok | ">10 mg" does not include 10 mg |
| `Deltasone (prednisone) (dose not recorded) once daily; ongoing since Aug 2026` | needs a person | The rule cannot be applied without the dose |

A system gets all of the trial's criteria (31 for this trial, most of them about diseases and lab values) and a
list of four to eight medications written the way lists are written: brand names, abbreviations, an occasional
misspelling. For every line it returns `ok`, `prohibited` or `needs_review`, the criterion, the words of the
criterion that decide, and a risk. A fixed rule then decides for the participant: any prohibited medication is a
**violation**; otherwise any needs_review sends the list to a **person**; otherwise the list is **clear**.

## The team

```mermaid
flowchart LR
    IN["Trial criteria and<br/>medication list"] --> RR["Rule reader<br/>no tools"]
    IN --> MA["Medication agent<br/>tool: lookup_medication"]
    RR --> D{{"dispatch<br/>one Send per rule"}}
    MA --> D
    D --> C1["Checker, rule 1<br/>code check, one retry"]
    D --> C2["Checker, rule 2<br/>code check, one retry"]
    D --> C3["Checker, rule N<br/>code check, one retry"]
    C1 --> V["Merge and gate<br/>code, no model"]
    C2 --> V
    C3 --> V
    V -->|"any alert"| H["Human review<br/>interrupt and resume"]
    V -->|"nothing flagged"| OUT["Decision"]
    H --> OUT
```

| Role | Sees | Tools | Returns |
| --- | --- | --- | --- |
| Rule reader | All criteria | None | The criteria that are medication rules, each with what it restricts and a checklist: exceptions, dose limit, time window |
| Medication agent | The list | `lookup_medication` | Each line as facts: ingredients, route, systemic or not, mg a day, state, dates, what is not recorded |
| Checker (one per rule, in parallel) | One criterion, the rule reader's notes on it, the medication facts, the list | `drug_facts`, `prednisone_equivalent`, `days_before_reference` | Whether the criterion is a medication rule at all. If so, for each medication it could concern: status, the words quoted, the numbers used, a risk |
| Code checks (no model) | Every agent's answer as it is handed on; the criteria; the receipts of every lookup | None | An answer with lines left out, or a checker's alert that cannot be traced: sent back once with the reason. On the merged answer: each alert kept, or sent to a person with the reason |

The rule reader and the medication agent run at the same time. The graph then fans out one checker per rule with
LangGraph's `Send`, and reducers collect their findings. The same agents also run as plain Python threads
(`run_team_plain`), and a test checks that both engines give the same answers with the same number of calls, so the
framework stays replaceable.

## Design decisions

**One criterion per checker.** A single agent has to keep thirty criteria in mind while reading the list. A checker
gets one criterion and one job. The cost is that facts now pass between agents, so the report measures each agent
separately and names the first step that went wrong in every case the team got wrong.
On the test set this is the decision that lost: a checker that sees one criterion cannot tell that another
one governs (see [Results](#results)).

**Each agent gets only the tools its job needs.** The medication agent can identify products but cannot look up drug
classes. Checkers can look up classes and do arithmetic but cannot re-identify products. A call to a tool an agent
was not given comes back as an error.

**No alert without a receipt.** Every tool call is logged with its arguments and its result. Before an alert stands,
code checks five things, each exactly ([conmed/verify.py](conmed/verify.py)):

1. the words the checker quotes are in the criterion;
2. the drug was looked up during this run, or the criterion names it;
3. if the quote names an enzyme or a transporter, the looked-up rows of FDA's table list the drug that way,
   strength included;
4. if the quote says "systemic", the product was not recorded as a cream, a spray, an inhaler or a joint injection;
5. a prednisone equivalent or a day count the checker states matches what code computes.

**No referral without a basis.** "Needs a person" is not a safe default: it holds up a screening. A checker may use
it in two situations, and must say which: the criterion itself leaves the medication to a person (the checker
quotes those words), or the list marks a dose or a date that the criterion needs as not recorded. Any other doubt
goes into the risk.

**A guardrail with one retry, then a gate.** The checks run twice. Inside each checker they are a guardrail: an
answer that fails goes back once, as the result of the checker's own tool call, with what failed and what to do
about it, and the checker may correct a quote, do the lookup it skipped, or decide. On the merged answer they are a
gate: an alert that still fails goes to a person with the reason. The first development run is why both exist. With
the gate alone, twelve right alerts went to a person for a quote taken from a colleague's notes or a lookup that
was skipped, and nothing was repaired.

**Code never clears a medication and never raises an alert.** An alert that a checker takes back after the check
goes to a person. A referral that a checker keeps stays a referral. So the only harm the checks can do is an
unnecessary review, and the report counts those.

**Every hand-off is checked for completeness.** An answer that must have one entry per line of the list and leaves
lines out goes back once with the line numbers, for every system. In the second development run the medication
agent once returned no usable entry at all, and nothing noticed: the decision survived only because the checkers
read the list themselves.

**Answers are tool calls with a schema, and the loop is bounded.** An agent answers by calling one final tool. An
answer sent in the same turn as lookups is handed back, so the model answers after it has read the results.
Unusable arguments are returned with the reason. After a fixed number of steps the final tool is forced. A status
that cannot be read counts as needs_review, never as ok.

**A person in the loop, without a process waiting.** With `human_review=True` the graph pauses on any alert with
`interrupt()` and saves its state under a thread id. A person's decisions resume it later with `Command(resume=...)`,
and no agent is called again. Try it: `python -m conmed.review_demo --scripted`.

**Probabilities that are checked.** Each medication gets a risk, the system's probability that it is prohibited.
The report scores the risks against the answer key (Brier score, calibration error, AUROC), fits a recalibration on
the development set, applies it unchanged to the test set, and shows what a few ways of using the risk, fixed in
advance, would send to a person.

**Every hand-off is measured.** The report says what each agent got right, names the first step that went wrong in
every case the team got wrong, follows every answer the guardrail sent back, and scores the team's answer before
any code check beside its final answer.

**The answer key is computed, not judged by a model.** Each rule comes from a real criterion and is written down as
ordered clauses that code applies ([data/rules/curated_rules.json](data/rules/curated_rules.json)). The lists are
made by code with fixed seeds. So a right answer is the output of a small rules engine, the same on every run, and
[docs/rule_audit_records.md](docs/rule_audit_records.md) shows every rule beside the criterion it was read from. The
agents never see the specs. They get the criterion text. Computed does not mean checked: an AI assistant drafted
the specs and no person has confirmed them (see Limits).

**Batch runs fail loudly and resume.** A refusal that no retry can fix (no credit, a bad key, an unknown model)
stops the run at once and is never stored as a failed answer. Ordinary failures are stored and redone on the next
pass. A stored review counts only for the prompt version and the exact list it was made on.

**The held-out set is locked in code.** A real model cannot review the test set until `python -m conmed.run freeze`
has recorded the prompts, the version of the code a review depends on and a hash of the rule specs it is to be run
with. The freeze is refused
until the development set has been run with the same prompts and passed a gate fixed in advance (every case
reviewed, no unsafe clear, every system at 95% or more). A review with other prompts, other code or changed rule
specs is refused, and so is a second freeze once the set has been run. The freeze also records whether a person
had checked the answer key by then. A test holds a hash of every file a review depends on, so a later version that
only adds analyses can finish and score the same run, and one that changes an agent cannot.

## The study

Three systems, same model, same input, same cases:

| System | What it is |
| --- | --- |
| `single_no_tools` | One agent, answering from what the model knows |
| `single_tools` | The same agent with all four lookup tools |
| `team` | The team above. Its answer before any code check is kept too |

**Data.** 44 medication rules from 30 recruiting trials on ClinicalTrials.gov (prostate, bladder, kidney and
testicular cancer): anticoagulants, systemic steroids and immunosuppressants, live vaccines, CYP3A and transporter
inhibitors and inducers, blood growth factors and a few others. The split is by trial: 10 trials and 143 cases for
development, 20 other trials and 336 cases held out for the test. Each case is one made-up participant with at most
one planted medication: prohibited, left to the sponsor's judgment, missing a fact the rule needs, or a near miss
that is allowed (an exception the criterion names, a dose at the limit, a date just outside the window, a route
that is not systemic, a similar drug the rule does not cover). In half of the lists an everyday medication also has
a dose or a start date marked "not recorded" that no rule needs; sending that line to a person is a mistake. No
patient data is used.

**Outcome.** A right decision for the participant. Two errors are counted apart: an unsafe clear, and a wrong
exclusion. A stricter outcome is reported beside it: every line of the list graded right.

**Fixed in advance.** Two comparisons on the test set (tools against no tools; the team against one agent with the
same tools), with intervals that resample whole trials and exact McNemar tests. The code checks are judged by what
they stop and what they let a checker repair, because they cannot add right decisions by themselves.
One count was added after the results had been read, and is labelled so wherever it is used: which criterion is
behind every line that a system graded against the key (`conmed/posthoc.py`).

### Two checks that do not rest on the answer key

The answer key of the two sets above is a reading of real criteria, and nobody but its author has checked it. Two
additions were fixed in the plan before they were run.

**A constructed set, where the key is right by the way it was made.** For 8 made-up protocols the rule comes first:
16 rules are drawn from a small grammar (dose limits, time windows, drug classes, rows of FDA's table, named
exceptions, a medical monitor's approval), and code then writes each criterion from its rule, one sentence for each
clause. [docs/constructed_rules.md](docs/constructed_rules.md) shows every clause beside its sentence:

| The clause, as the rules engine applies it | The sentence written from it |
| --- | --- |
| Prohibited: a glucocorticoid taken systemically (by mouth or injection); still being taken, above 15 mg of prednisone a day or its equivalent. | Current use of glucocorticoids taken by mouth or by injection at more than 15 mg of prednisone a day (or the equivalent dose of another glucocorticoid). |
| Needs a person (the criterion leaves it to the sponsor or the investigator): a glucocorticoid taken systemically (by mouth or injection); still being taken, at or under 15 mg of prednisone a day or its equivalent. | Glucocorticoids taken by mouth or by injection at 15 mg of prednisone a day or less (or the equivalent dose of another glucocorticoid) are allowed only with the approval of the medical monitor. |
| Allowed: a glucocorticoid that is not systemic (skin, nose, lung or joint); still being taken. | Glucocorticoids that are inhaled, sprayed into the nose, applied to the skin or injected into a joint are allowed. |

No medication fits two clauses of a rule with different outcomes, so each sentence can be read alone, and every
other criterion of these protocols is about age, laboratory values and the like. The three systems run on its 159
lists unchanged. It shows whether a system applies a rule whose meaning is certain. It does not show whether a
system can find and read one in a real protocol, which is what the test set is for.

**Reliability, with no answer key at all.** Sixty test-set lists are written again in four ways: word for word,
with the lines in another order, with other names for the same products (a brand for a generic name, or the
reverse), and with one more everyday medication. None of these changes the right answer for the lines that were
there. Each system's answer to a variant is compared with its own answer to the original list. The scoring never
reads the key: a test replaces every right answer in the case files with a wrong one and checks that no number
moves. This measures whether a system agrees with itself, which is not the same as being right, and the
word-for-word variant gives the floor that the other three are read against.

### Results

Claude Haiku 5.5, 10 and 11 December 2026: the third development run, then the test set, the constructed set and
the reliability checks, 2,634 reviews in about 1 hour 45 minutes for about $8.50. No call failed. The stored
reviews are in `data/`, every table, figure and report in `results/`, and `python -m conmed.evaluate --rescore`
rebuilds each table from the stored reviews.

**The held-out test set: 336 lists from 20 trials, run once**

| System | Right decisions (95% CI) | Unsafe clears | Wrong exclusions | Clear lists sent to a person | Alerts traced in full | Tokens per list | Seconds per list |
| --- | --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 332 of 336, 99% (96 to 100) | 3 of 176 | 1 of 212 | 0 of 160 | 13 of 122 | 6,196 | 3.9 |
| One agent with tools | 335 of 336, 100% (99 to 100) | 1 of 176 | 0 of 212 | 0 of 160 | 43 of 123 | 10,934 | 5.5 |
| Team | 309 of 336, 92% (85 to 98) | 0 of 176 | 11 of 212 | 16 of 160 | 136 of 136 | 48,662 | 20.1 |

An unsafe clear is a list with a restricted medication that was called clear. A wrong exclusion is a violation
called for a participant who has none. An alert is traced in full when its quote is made of the criterion's own
words and the drug was looked up during the review or is named by the criterion; the team's gate lets no other
alert through, so its column is full by construction. Intervals resample whole trials. Seconds are medians.

![Right decisions on the test set, by system](results/test/claude-haiku-5-5/prompts-2026-12-10b/right_decisions.png)

The two comparisons fixed in advance:

| Comparison | Difference in right decisions (95% CI) | Lists only the first decided right | Lists only the second decided right | p (exact McNemar, Holm-adjusted) |
| --- | --- | --- | --- | --- |
| One agent with tools against one agent without | +1 point (-1 to +4) | 4 | 1 | 0.375 |
| Team against one agent with tools | -8 points (-15 to -1) | 1 | 27 | <0.001 |

**Why the team lost.** This part was read after the run; the count behind it is in
[`posthoc.md`](results/test/claude-haiku-5-5/prompts-2026-12-10b/posthoc.md) and was not fixed in advance.

- **Under the rules of the answer key the team made no mistake.** Its rule reader picked the criterion under test
  in 296 of 296 lists, and the checker of that criterion graded the planted medication as the key has it in 296 of
  296.
- **All 27 wrong decisions come from seven other criteria, in 5 of the 20 trials.** The team graded 121 medication
  lines against the key, and every one of them cites a criterion that the key does not treat as a medication rule.
  Where such a checker flagged a medication, the merge kept the strictest status and the list was lost.

| Kind of criterion (sorted by reading) | Wrong decisions | Example |
| --- | --- | --- |
| A catch-all that leaves "any condition or treatment" to the investigator | 12 | "Any medical condition or treatment for a condition that, in the opinion of the investigator, might interfere with participation in the study [...]" ([NCT06673329](https://clinicaltrials.gov/study/NCT06673329)). Its checker sent levothyroxine, statins and acetaminophen to a person, in 19 of that trial's 22 lists |
| A criterion about a disease | 9 | A criterion on brain metastases whose last sentence says that such patients "shall not have received corticosteroid therapy for at least 2 weeks" ([NCT07469683](https://clinicaltrials.gov/study/NCT07469683)). Its checker applied the two weeks to every participant |
| A criterion on immunosuppression that leaves the time frame or the effect to judgment | 6 | "administration of immunosuppressants in a time frame that would impede interpretation of brodalumab administration" (NCT06673329). Its checker sent prednisone to a person three times and called it prohibited once |

- **One agent reading all the criteria did not do this.** Every system had the same instructions about diseases
  and about what counts as a medication rule. The agent that sees the whole protocol let the specific steroid rule
  govern and left the catch-alls alone. A checker that sees one criterion has nothing to weigh it against.
- **The code checks could not catch it.** The gate examined 136 alerts and passed them all, 12 of them wrong: each
  quoted the criterion's own words and rested on a lookup. The checks ask whether a finding is supported by its
  evidence. Whether the criterion is a medication rule at all is a question they do not ask.
- **Tools fix what the model misremembers.** All four wrong decisions of the agent without tools are drugs it
  placed wrongly in FDA's table (it did not know ticagrelor and febuxostat as BCRP inhibitors). With the tools the
  same agent got all four right. Its one remaining mistake is the reverse: a criterion names phenobarbital as a
  strong CYP3A4 inducer, FDA's table lists it as moderate, and the agent let the lookup overrule the criterion.

**The constructed set: 159 lists for 8 made-up protocols, whose key is right by the way it was made**

| System | Right decisions (95% CI) | Unsafe clears | Wrong exclusions |
| --- | --- | --- | --- |
| One agent, no tools | 155 of 159, 97% (94 to 100) | 2 of 78 | 2 of 104 |
| One agent with tools | 159 of 159 | 0 of 78 | 0 of 104 |
| Team | 158 of 159, 99% (98 to 100) | 1 of 78 | 0 of 104 |

Where every other criterion is plainly about something else, the team is level with one agent. Its one mistake is
a hand-off that failed: the rule reader left a rule out in 8 of one protocol's 24 lists, no checker ever saw it,
and one list with a prohibited medication was called clear. The agent without tools again misplaced drugs in FDA's
table, four times.

**Reliability: 60 test-set lists, each written again in four ways. No answer key is used**

| System | The same list again | Lines in another order | Other names for the same products | One more everyday medication | Lines with the same status |
| --- | --- | --- | --- | --- | --- |
| One agent, no tools | 60 of 60 | 60 of 60 | 60 of 60 | 60 of 60 | 1,548 of 1,548 |
| One agent with tools | 60 of 60 | 60 of 60 | 60 of 60 | 60 of 60 | 1,548 of 1,548 |
| Team | 57 of 60 | 58 of 60 | 59 of 60 | 59 of 60 | 1,494 of 1,548 |

The first four columns count lists that got the same decision as the original. Both single agents gave every line
the status they had given it in the test run. The team did not: one list was a violation in the test run and clear
when it was reviewed again word for word. Of the 54 lines on which the team disagrees with itself, 53 involve only
criteria outside the answer key, so the scope mistake is not even a stable one.

**The development set** (143 lists from 10 trials; the prompts were tuned on it, so it is not a result)

| System | Round 1 | Round 2 | Round 3 |
| --- | --- | --- | --- |
| One agent, no tools | 92% (83 to 97) | 143 of 143 | 143 of 143 |
| One agent with tools | 97% (91 to 100) | 143 of 143 | 143 of 143 |
| Team | 80% (67 to 91) | 143 of 143 | 143 of 143 |

Round 1 was lost on a task that was not fully specified: every system sent lists to a person that it should have
decided, and the team most. After the prompts said exactly when "needs a person" applies and what counts as a
medication rule, all three systems were perfect, twice. That predicted nothing about 20 new trials.

### What the study says about agent teams

1. **Splitting a task trades context for focus, and here context was worth more.** One checker per criterion made
   each job small. It also took away the one thing needed to know that a criterion does not apply: the other
   criteria.
2. **More agents are more chances to be wrong, and a strictest-answer merge keeps every one of them.** The rule
   reader handed on 5.1 criteria per list, and fewer than half of them were rules of the answer key.
3. **A check on evidence is not a check on scope.** Quotes, receipts and recomputed numbers made every alert
   traceable. They did not make a wrong alert right.
4. **A hand-off can lose a rule without anyone noticing.** What the rule reader leaves out, no checker sees.
5. **The team's safety margin is not shown.** No unsafe clear on the test set against one for the single agent; one
   against none on the constructed set. One list either way.
6. **Only held-out trials told the systems apart**, and the difference was in trials whose criteria the development
   set did not have. Agreement of a system with itself needed no answer key and pointed the same way.

For this task and this model, one agent with lookup tools is the system to build on. The part of the team worth
keeping is the trace, and the checks that produce it do not need a team: the report already applies them to the
single agents' alerts.

## Run it

```bash
pip install -r requirements.txt
pytest

# Free dry run: scripted stand-in model, LangGraph team, scoring, report
python -m conmed.run all --scripted --data-dir dryrun/data
python -m conmed.evaluate --data-dir dryrun/data --outdir dryrun/results
python -m conmed.review_demo --scripted           # pause on an alert, decide, resume

# A real model: copy .env.example to .env and fill it in
python -m conmed.check_api                         # one small call: does a tool loop make the round trip?
python -m conmed.run review --set dev --limit 6    # six cases, all three systems
python -m conmed.run review --set dev              # the development set
python -m conmed.evaluate --set dev                # tables, figures and a report in results/
python -m conmed.show --set dev --wrong            # one case in full: every agent's answer and the code checks
python -m conmed.evaluate --rescore                # rebuild every committed table from the stored reviews
python -m conmed.run gate                          # has the development run with the current prompts passed?
python -m conmed.run freeze                        # open the test set (needs the gate)
python -m conmed.audit sheet                       # optional: the sheet for a person's check of the answer key

# After the test run: the two checks that do not rest on its answer key
python -m conmed.run review --set constructed      # made-up protocols whose criteria were written from their rules
python -m conmed.evaluate --set constructed
python -m conmed.reliability review                # test-set lists written four other ways
python -m conmed.reliability score                 # each system against its own answer to the original list
python -m conmed.reliability dry --data-dir dryrun/reliability   # the same, free, with the stand-in model

# Added after the results were read: which criterion is behind each line graded against the key
python -m conmed.posthoc --set test
```

`colab_conmed.ipynb` runs the same steps in Google Colab on a CPU runtime; its first step asks for a zip of this
repository. Any OpenAI-compatible endpoint whose models call tools will work; the study uses Claude Haiku 5.5.

The repository holds the reviews of the study's own runs. So the scoring commands work as they are, with no model
and no key, and a review command with the same model finds nothing left to do. To run the study again, start from
a copy without `data/*/reviews.jsonl` and `data/test/freeze.json`, and move `results/` aside so that old tables are
not taken for new ones.

## What is where

| Path | What it holds |
| --- | --- |
| `conmed/agents.py` | The three systems, the prompts and the team's agents |
| `conmed/graph.py` | The team as a LangGraph graph, with the human-review pause |
| `conmed/runtime.py` | The agent loop: lookups, then one final tool call, with a hook for a guardrail in code |
| `conmed/tools.py` | The four lookup tools and the receipts |
| `conmed/verify.py` | The code checks on alerts and on referrals to a person |
| `conmed/rules.py` | The rules engine that computes the answer key |
| `conmed/cases.py` | The case generator |
| `conmed/knowledge/` | The drug reference and its sources |
| `conmed/run.py`, `conmed/evaluate.py` | The batch runner and the scoring |
| `conmed/show.py` | One case in full, from the stored reviews |
| `conmed/audit.py` | The sheet and the record for a person's check of the rule specs (optional; not made so far) |
| `conmed/constructed.py` | The made-up protocols: a grammar of rules, and the code that writes a criterion from a rule |
| `conmed/reliability.py` | Lists written another way, and the scoring of each system against itself |
| `conmed/posthoc.py` | After the run: which criterion is behind each line a system graded against the key (added once the results had been read) |
| `conmed/fakes.py` | The scripted stand-in model for the dry run and the tests |
| `scripts/` | Builds the rule specs and the drug reference |
| `data/` | The trials, the rule specs, the case sets (development, test, constructed, reliability), the stored reviews (`data/history/` for earlier rounds) and the freeze record of the test run |
| `results/` | Tables, figures, a report and the prompts for every scored run |
| `docs/` | The analysis plan, the development log, the rule audit records and the constructed rules |
| `CITATION.cff` | How to cite the repository; GitHub and Zenodo read it |
| `tests/` | 272 tests, none of which calls a model or the network |

## Sources

- Trials and eligibility criteria: [ClinicalTrials.gov](https://clinicaltrials.gov) API, sampled 2 December 2026.
- CYP enzyme and transporter inhibitors and inducers: FDA,
  [Examples of Drugs that Interact with CYP Enzymes and Transporter Systems](https://www.fda.gov/drugs/drug-interactions-labeling/healthcare-professionals-fdas-examples-drugs-interact-cyp-enzymes-and-transporter-systems),
  Table 1. FDA calls the table a guide, not a complete list.
- Corticosteroid dose equivalents: Liu D, et al. Allergy Asthma Clin Immunol 2013;9:30,
  [Table 3](https://aacijournal.biomedcentral.com/articles/10.1186/1710-1492-9-30/tables/3).
- Live and non-live vaccines: CDC, [U.S. vaccine names](https://www.cdc.gov/vaccines/hcp/vaccines-us/index.html).

## Limits

- **No person has checked the answer key.** An AI assistant drafted the rule specs from the criterion text, and the
  product names, classes and usual doses in the drug reference are general drug knowledge that has not been checked
  against a drug database. Before the test run the same assistant read every test-set rule, and the answer for
  every planted medication, against the criteria once more; that is not an independent check. So "right" in every
  table means "as the key says". Each report lists the lists that all three systems decide the same way against the
  key (Table 13), which is where a mistake in the key would show first; there is no such list in the test set, the
  constructed set or the last development round. A person can still make the check (`python -m conmed.audit sheet`),
  and the reports then quote it. A pharmacist has not reviewed the key or the
  reference. The constructed set takes the reading out of the key, and the reliability checks use no key, but both
  still lean on the same drug reference.
- **The result depends on what the key counts as a medication rule.** The key takes only rules that read one way
  and leaves out criteria that hand a medication to someone's judgment. Every wrong decision of the team is under a
  criterion the key left out. In four of the 27 the team sent prednisone to a person under a criterion that does
  speak of immunosuppressants, and a pharmacist might call that right. Nothing was rescored.
- **Why the team lost was worked out after the results were seen**, by the AI assistant that drafted the key. The
  count can be made again (`python -m conmed.posthoc`); sorting the seven criteria into three kinds is a reading.
- **The lists are made by code, and they are easy.** Real lists are messier, and a real participant can take two
  restricted medications. Here the planted medication is the only one of its drug classes on its list, and the only
  line that is not an ongoing medication whenever there is such a line, so a system never has to find the relevant
  medication among similar ones. The single agents' scores near the ceiling say more about the lists than about the
  agents.
- **Only rules that read one way were taken into the key.** How a system should handle a criterion that needs
  clinical judgment is not measured. The test set shows only that the team applied such criteria and the single
  agents did not.
- **The lists give no diagnoses and no reasons for use**, and every system is told to judge the medications alone
  and to assume the usual reason for a product. A real review would ask why a participant takes a steroid.
- **The tools and the answer key share one reference.** That isolates reading and tool use, which is the question,
  but it says nothing about the quality of drug databases, and it favors any system that uses the tools.
- **One model, one run per case.**
- **Claude is reached through its OpenAI-compatible endpoint**, which does not return the model's thinking, so that
  thinking is not carried from one tool round to the next. A client for the native Messages API would keep it.

## Next

For the team, three changes that the result points to: decide once for each protocol, with every criterion in
view, which criteria are medication rules, and reuse that for every list of the trial; show each checker the other
rules of the protocol, so that a specific rule can beat a general one; and keep catch-all criteria out of the
per-line decision. None of this has been tried. The test set is spent, so it has to be tested on trials that
neither set contains. For one agent with tools: the team's code checks as a gate on its alerts.

Then harder lists: fifteen to twenty medications, more than one restricted medication, and look-alikes of the
planted kind on the same list. Evidence agents that read FDA labels and PubMed for interactions the protocol does
not name, with adverse-event reporting statistics shown as reporting signals and not as risks. A review screen for
the pharmacist. The lookup tools as an MCP server. A check of the drug reference against RxNorm and RxClass.

## Cite

[`CITATION.cff`](CITATION.cff) holds the citation data. GitHub shows it under "Cite this repository" on the
repository's page.

## License

MIT. See [LICENSE](LICENSE).
