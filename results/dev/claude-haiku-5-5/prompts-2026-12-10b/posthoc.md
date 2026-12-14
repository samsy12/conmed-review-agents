# After the run: where the lines against the answer key came from (dev set, claude-haiku-5-5)

_Written by `conmed/posthoc.py`, prompt version 2026-12-10b, 143 cases. **This analysis was not fixed in advance.** It was added after the results had been read (`docs/analysis_plan.md`, 12 December 2026). It counts what the stored reviews say; it grades nothing again, and every number of `report.md` stands as it is._

**Table A. Lines graded against the answer key, by the criterion the system cited.** A rule of the answer key is a criterion that the key treats as a medication rule. Another criterion of the protocol is any other one. A line that a system called ok cites none.

| System | Lines graded against the key | Citing a rule of the answer key | Citing another criterion of the protocol | Citing none (called ok) | Wrong decisions | Wrong decisions in which every such line cites another criterion |
| --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 0 | 0 | 0 | 0 | 0 | 0 |
| One agent with tools | 0 | 0 | 0 | 0 | 0 | 0 |
| Team | 6 | 0 | 6 | 0 | 0 | 0 |


**Table B. The team's checker of the criterion under test, apart from the other checkers.** Each checker applies one criterion, and the merge keeps the strictest status for a line, so a planted medication that its own checker graded as the key has it can still end up otherwise.

| Measure | Result |
| --- | --- |
| Planted medications | 123 |
| Rule reader picked the criterion under test | 123 of 123 |
| The checker of that criterion graded the planted medication as the key has it | 123 of 123 |
| Planted medications whose final status differs from the key | 0 of 123 |
| - the final status comes from a finding under another criterion | 0 |
| - the criterion under test was not picked, so nothing checked it | 0 |


**Table C. The other criteria under which the team's checkers graded a line against the key.** None of them is a rule of the answer key. A wrong decision is put down to the criterion behind its strictest such line, so each is counted once.

| Trial | Criterion | Lists of the trial | Picked by the rule reader | Its checker called it a medication rule | Lists with a line graded against the key under it | Lines | Of these, the planted medication | Wrong decisions put down to it |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| NCT02830724 | I17 | 10 | 1 | 1 | 1 | 6 | 0 | 0 |


The criteria of Table C, word for word:

- **NCT02830724 I17.** Total bilirubin less than or equal to 2.0 mg/dL, except in patients with Gilbert s Syndrome who must have a total bilirubin less than 3.0 mg/dL.: Patients must have completed any prior systemic therapy at the time of enrollment.


**How to read it.** A line under "another criterion" is counted as wrong because the answer key holds that this criterion restricts no medication. The key takes only rules that can be read one way, and no person has checked it. Where such a criterion leaves a medication to someone's judgment, a reader may side with the system; the criteria are printed above so that this can be judged.
