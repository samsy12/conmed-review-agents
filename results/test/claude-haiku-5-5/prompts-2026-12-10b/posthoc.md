# After the run: where the lines against the answer key came from (test set, claude-haiku-5-5)

_Written by `conmed/posthoc.py`, prompt version 2026-12-10b, 336 cases. **This analysis was not fixed in advance.** It was added after the results had been read (`docs/analysis_plan.md`, 12 December 2026). It counts what the stored reviews say; it grades nothing again, and every number of `report.md` stands as it is._

**Table A. Lines graded against the answer key, by the criterion the system cited.** A rule of the answer key is a criterion that the key treats as a medication rule. Another criterion of the protocol is any other one. A line that a system called ok cites none.

| System | Lines graded against the key | Citing a rule of the answer key | Citing another criterion of the protocol | Citing none (called ok) | Wrong decisions | Wrong decisions in which every such line cites another criterion |
| --- | --- | --- | --- | --- | --- | --- |
| One agent, no tools | 4 | 1 | 0 | 3 | 4 | 0 |
| One agent with tools | 1 | 0 | 0 | 1 | 1 | 0 |
| Team | 121 | 0 | 121 | 0 | 27 | 27 |


**Table B. The team's checker of the criterion under test, apart from the other checkers.** Each checker applies one criterion, and the merge keeps the strictest status for a line, so a planted medication that its own checker graded as the key has it can still end up otherwise.

| Measure | Result |
| --- | --- |
| Planted medications | 296 |
| Rule reader picked the criterion under test | 296 of 296 |
| The checker of that criterion graded the planted medication as the key has it | 296 of 296 |
| Planted medications whose final status differs from the key | 19 of 296 |
| - the final status comes from a finding under another criterion | 19 |
| - the criterion under test was not picked, so nothing checked it | 0 |


**Table C. The other criteria under which the team's checkers graded a line against the key.** None of them is a rule of the answer key. A wrong decision is put down to the criterion behind its strictest such line, so each is counted once.

| Trial | Criterion | Lists of the trial | Picked by the rule reader | Its checker called it a medication rule | Lists with a line graded against the key under it | Lines | Of these, the planted medication | Wrong decisions put down to it |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| NCT07469683 | E2 | 41 | 39 | 39 | 6 | 6 | 6 | 6 |
| NCT06673329 | E16 | 22 | 20 | 20 | 19 | 82 | 0 | 5 |
| NCT07469683 | E23 | 41 | 32 | 19 | 6 | 11 | 4 | 4 |
| NCT06673329 | E20 | 22 | 22 | 22 | 4 | 4 | 4 | 4 |
| NCT05770037 | E20 | 12 | 12 | 10 | 6 | 11 | 0 | 3 |
| NCT07737925 | E8 | 12 | 12 | 12 | 3 | 3 | 3 | 3 |
| NCT05361798 | E8 | 22 | 22 | 22 | 2 | 2 | 2 | 2 |
| NCT03866382 | I26 | 25 | 5 | 5 | 1 | 1 | 0 | 0 |
| NCT07197580 | E20 | 12 | 12 | 11 | 1 | 1 | 0 | 0 |


The criteria of Table C, word for word:

- **NCT07469683 E2.** Known brain metastases or epidural conditions. However, patients who have been sufficiently treated with radiotherapy and/or surgery (including radiosurgery) and have been stable for at least 4 weeks prior to the first administration of the study intervention can be enrolled. Note: Patients with an incidental finding of a single lesion <1 cm may be eligible if deemed not to require treatment at the discretion of the investigator. Eligible patients shall be neurologically asymptomatic and shall not have received corticosteroid therapy for at least 2 weeks prior to the first administration of the study intervention.

- **NCT06673329 E16.** Any medical condition or treatment for a condition that, in the opinion of the investigator, might interfere with participation in the study or affect the reliability of clinician assessment or patient self-report

- **NCT07469683 E23.** Any condition, therapy, laboratory abnormality, or other circumstance (medical history or current evidence) that may expose the patient to risk by participating in the clinical trial, cause confusion in study results, or interfere with the patient's participation throughout the study.

- **NCT06673329 E20.** Previous diagnosis of an autoimmune disease or administration of immunosuppressants in a time frame that would impede interpretation of brodalumab administration

- **NCT05770037 E20.** Any clinically significant concomitant disease or condition (or its treatment) that could interfere with the conduct of the trial or absorption of oral medications or that would, in the opinion of the Investigator, pose an unacceptable risk to the patient in this trial.

- **NCT07737925 E8.** Active autoimmune disease that has required systemic treatment (except replacement therapy) within the past 2 years or any other diseases requiring immunosuppressive therapy while on study. Participants with Type I diabetes, vitiligo, psoriasis, hypo or hyperthyroid disease not requiring immunosuppressive treatment are permitted.

- **NCT05361798 E8.** Participants with active immune deficiencies, chronic inflammatory conditions, active autoimmune diseases, or participants on chronic immunosuppressive therapy for whom the primary endpoint of immune response could be impacted.

- **NCT03866382 I26.** The patient has received no prior treatment with hormonal therapy within 14 days or five half-lives of the compound or active metabolites, whichever is longer, before the first dose of study treatment. Subjects receiving gonadotropin-releasing hormone (GnRH) agonists and antagonists are allowed to participate

- **NCT07197580 E20.** has evidence of a serious active or sub-clinical infection or angina pectoris (New York Heart Association [NYHA] Class III or IV), significantly prolonged QT interval or other serious illness(es) involving the cardiac, respiratory, central nervous system, renal, hepatic or hematological organ systems, that might impair the ability to complete this study or could interfere with determination of causality of any adverse effects experienced in this study, or which require treatment that could interact with study treatment; or


**How to read it.** A line under "another criterion" is counted as wrong because the answer key holds that this criterion restricts no medication. The key takes only rules that can be read one way, and no person has checked it. Where such a criterion leaves a medication to someone's judgment, a reader may side with the system; the criteria are printed above so that this can be judged.
