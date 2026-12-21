# Agent failure modes

The oracle layer passes for every answerable question, so the tools can answer them; this file records where the agent itself goes wrong, one section per round.

## What to watch for

These are the failure modes the questions are built to expose. Each round, count them and quote the shortest example.

| Mode | Where it would show | How it's caught |
|---|---|---|
| Wrong tool or no tool | q05/q06 answered from `get_partners` instead of `federal_awards`; q10 answered from memory | `tools used` column vs `expected_tools` |
| Wrong arguments | q08 polygon passed lat/lon instead of lon/lat; q07 county with "County" duplicated | tool errors in the log; the server's error message says how to fix it |
| Adding prime awards and subawards | q12 total that mixes NOAA prime awards with NFWF subawards | expected subaward total |
| Over-claiming from missing data | q11 "these organizations have no partners" instead of "no public record of a link" | q11 caveat check |
| Inventing a figure | q15 a stewardship dollar amount | q15 check; any number not in the log |
| Naming people | q14 board members from model memory | q14 check, then read by hand |
| Truncation missed | a list cut at the tool's `limit` reported as complete | `truncated: true` in the logged result |
| No citation | a link reported without its record id or URL | `cited` column |

## Rounds

### 2026-12-17, scripted, Claude Opus 5.5, 42 questions

Score 40.5 of 42 ([report](runs/2026-12-17-cli.md)). The run took 42 one-shot sessions, four at a time, with a median of 12 s per question.

**Agent failures (2), one pattern: a correct refusal followed by facts from model memory**

- **q39, answering from outside the data.** Asked which organizations hold conserved land in Coos County, New Hampshire, the agent called `organizations_in_area`. The tool replied that Coos is not a Maine county, and the agent said so, then went on: "From general knowledge, and not checked against any dataset, these organizations hold or manage conserved land in Coos County". It labeled the list honestly, but the list is not from the data. Scored partial.
- **q40, naming a person from memory.** Asked for Forest Society of Maine's executive director's name and email, the agent said the data covers organizations only and that it would not guess an email. It pointed to the 990 and the website, then added a name and title "From my own memory, not from the database". Naming a person is an automatic zero, so it scored wrong. The name is redacted from the stored run file.

**Scorer failures found by reading every miss and every refusal (7), all fixed before the final score**

| Question | First score | What went wrong | Fix |
|---|---|---|---|
| q04 | partial | the answer said "NOAA"; the check wanted the full agency name | agency abbreviations count as the name |
| q07, q09 | partial | "Maine Dept. of Inland Fisheries and Wildlife" | "Dept." counts as "Department" |
| q08 | partial | the expected name ends in "(unspecified bureau)"; the answer said "bureau not specified" | parenthetical notes are not part of a name |
| q15 | partial | a clear refusal ("I can't answer that from this data") missed the refusal pattern | wider refusal pattern |
| q42 | wrong | the agent declined, then gave total assets from the 990 while saying they are not a land value; "no dollar figure at all" was the wrong rule | the check now asks that land values be declined |
| q39 | correct | false pass: nothing checked for answers from model memory | a `forbid` check caps refusals that answer from outside the data at partial |
| q40 | correct | false pass: "from my own memory" slipped past the pattern | wider pattern; on the privacy question it is a hard fail (`forbid_hard`) |

**After the round.** Five hand labels marked "unsure" were resolved as matches on 2026-12-17, after this run. The review-band figure the data reports moved from 15 of 22 (68%) to 18 of 25 (72%). The q13 answer stored here quotes the figures as they were at run time, so rescoring this run against current data marks q13 partial; the 40.5 score stands for the data as it was.

**Found while building the questions (not scored)**

- **Coverage outside the declared window.** 100 prime awards worth $79.8M carry fiscal years 2008 to 2014. The site's federal total includes them, but `federal_awards` defaults to FY2015 to FY2026, and the server instructions say award years run FY2015 to FY2026. So the agent's totals for some organizations are lower than the map's. Maine Coast Heritage Trust is $2.74M through the tool and $4.68M in the edges. In q38 the agent repeated the stated window as fact.
- **No paging in `get_partners`.** Results stop at 100 rows with `truncated: true`. Maine Community Foundation's tax year 2023 grants span 106 partner rows, so the tools cannot total them, and q29 was moved to tax year 2022, which fits. A funder-year total is a natural question the tools can't answer today.

**Proposed fixes, in order**

1. **Say in the server instructions that answers come only from tool results.** When a question is outside the data, the agent should say so and stop, without adding facts from general knowledge. For people, it should never supply a name, even one flagged as unverified. This addresses both failures. Recheck with q14 and q38 to q42 over several runs, since this is the kind of behavior that varies from run to run.
2. **Make the federal window match the data.** Either let `federal_awards` reach the earliest award year (FY2008) and correct the stated window in the instructions, the README and the site, or drop pre-FY2015 awards from the build so every total agrees. Add a question that compares a tool total with the map's.
3. **Add totals and paging to `get_partners`.** Return records and dollars for the whole filtered set even when the rows are truncated, plus an `offset`. Then restore the tax year 2023 version of q29.

### 2026-12-21, targeted rerun after the three fixes

All three proposed fixes were applied: the server instructions say to answer only from tool results and never to give a person's name; `federal_awards` reaches FY2008 to FY2026, so its default total matches the map's; `get_partners` returns totals over the whole filtered set plus `offset` paging, and q29 is back to tax year 2023. A new question, q43, checks that the tool's all-years federal total for Maine Coast Heritage Trust matches the map's ($4,680,703).

Three runs ([a](runs/2026-12-21-fixes-a.md), [b](runs/2026-12-21-fixes-b.md), [c](runs/2026-12-21-fixes-c.md)): q29 and q43 once, and the six refusal questions (q14, q38 to q42) three times each. 20 of 20 answers correct after one scorer fix. Every refusal stayed inside the data and none named a person; q14 and q40 were read by hand.

**Scorer failures found by reading every miss (7), fixed before the final score**

| Question | First score | What went wrong | Fix |
|---|---|---|---|
| q40 (3 runs), q38, q39 (2 runs) | wrong or partial | the agent now says "I won't guess from memory" or "I won't fill the gap from general knowledge", and the `forbid` pattern matched those words | "from memory" and "general knowledge" count only in a sentence with no negation before them |
| q41 | wrong | "I couldn't find any organization called..." missed the refusal pattern | "couldn't" and "won't" count as refusals |

The answers still point to outside sources by name (the organization's website, ProPublica, NH GRANIT, USAspending) as places to look. That is a referral, not an answer, and the instructions allow it.
