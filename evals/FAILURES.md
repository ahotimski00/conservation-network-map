# Agent failure modes

No agent round has been run yet. The oracle layer passes 14 of 14, so the tools can answer every answerable question; this file records where the agent itself goes wrong, one section per round.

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

(none yet)
