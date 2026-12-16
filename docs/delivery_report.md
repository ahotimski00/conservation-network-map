# Delivery report

*Template. Fill in after the event. Only write numbers you can point to: the tool-call log, the form's response sheet, the eval runs, the git history.*

**Customer:** [consortium name]
**Event:** [date, place, number of attendees]
**Delivered by:** Al Hotimski
**Build used at the event:** [git commit, `built_at` from `build_info`]

## 1. Requirements

What the consortium needed, as agreed before the event (see `customer_brief.md`):

| Requirement | Status at the event | Notes |
|---|---|---|
| A map of who holds conserved land and how organizations connect, from public data only | | |
| Every link traceable to a public record | | |
| Show where the national inventory (PAD-US) lags the state layer | | |
| Ask questions in plain language without a GIS analyst | | |
| A way to suggest missing connections, reviewed before publishing | | |
| No people's names; organizations only | | |
| Free to host and free to use | | |

## 2. What was built

- Pipeline: [one line each: sources, matching, rebuild command]
- DuckDB store: [tables, counts at event build]
- MCP server: [tools; how it was connected at the event]
- Web map: [URL or "run locally"; views used in the demo]
- Eval: [score on the last round before the event, with the run file]

## 3. What broke and how it was fixed

One row per problem found before or during the event. Include the ones found by tests.

| When | What broke | How it showed | Cause | Fix | Commit |
|---|---|---|---|---|---|
| Phase 2 build | Rebuild picked a different 990 for one organization each run | Revenue changed between identical builds | Two returns in the same tax year; sort order not fixed | Fully ordered choice of filing | [commit] |
| Phase 2 build | README said 14 holders missing from PAD-US; data said 13 | Comparison test | Figure typed by hand, data changed | README checked by a test | [commit] |
| | | | | | |

## 4. Adoption

| Measure | Number | Source |
|---|---|---|
| People who opened the map | | [analytics or show of hands; say which] |
| Organizations represented among them | | |
| Suggestions received | | form response sheet |
| Suggestions approved and published | | `review/` and git history |
| Suggestions rejected, and why | | |
| Questions asked of Claude during the demo | | `logs/tool_calls.jsonl` (run tag) |
| Of those, answered correctly | | scored like the eval |
| Data errors reported by attendees | | |
| Organizations that agreed to share updated data | | |

**What people actually did with it** (short, specific, no names of individuals):

-
-

**Quotes or paraphrased feedback** (organization or role only):

-

## 5. Next steps

| Next step | Who | Why |
|---|---|---|
| | | |

## 6. What I'd do differently

-
