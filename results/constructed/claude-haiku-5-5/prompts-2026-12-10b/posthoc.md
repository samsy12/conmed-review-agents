# After the run: where the lines against the answer key came from (constructed set, claude-haiku-5-5)

_Written by `conmed/posthoc.py`, prompt version 2026-12-10b, 159 cases. **This analysis was not fixed in advance.** It was added after the results had been read (`docs/analysis_plan.md`, 12 December 2026). It counts what the stored reviews say; it grades nothing again, and every number of `report.md` stands as it is._

**Table A. Lines graded against the answer key, by the criterion the system cited.** A rule of the answer key is a criterion that the key treats as a medication rule. Another criterion of the protocol is any other one. A line that a system called ok cites none.

| System | Lines graded against the key | Citing a rule of the answer key | Citing another criterion of the protocol | Citing none (called ok) | Wrong decisions | Wrong decisions in which every such line cites another criterion |
| --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 4 | 2 | 0 | 2 | 4 | 0 |
| One agent with tools | 0 | 0 | 0 | 0 | 0 | 0 |
| Team | 1 | 0 | 0 | 1 | 1 | 0 |


**Table B. The team's checker of the criterion under test, apart from the other checkers.** Each checker applies one criterion, and the merge keeps the strictest status for a line, so a planted medication that its own checker graded as the key has it can still end up otherwise.

| Measure | Result |
| --- | --- |
| Planted medications | 143 |
| Rule reader picked the criterion under test | 140 of 143 |
| The checker of that criterion graded the planted medication as the key has it | 140 of 140 |
| Planted medications whose final status differs from the key | 1 of 143 |
| - the final status comes from a finding under another criterion | 0 |
| - the criterion under test was not picked, so nothing checked it | 1 |


**Table C.** No checker of the team graded a line against the key under a criterion outside the key.


**How to read it.** A line under "another criterion" is counted as wrong because the answer key holds that this criterion restricts no medication. The key takes only rules that can be read one way, and no person has checked it. Where such a criterion leaves a medication to someone's judgment, a reader may side with the system; the criteria are printed above so that this can be judged.
