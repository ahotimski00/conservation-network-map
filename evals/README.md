# Evaluating the conservation-network agent

Forty-three plain-language questions in [questions.yaml](questions.yaml) check whether Claude, given the eight MCP tools, picks the right tools, passes the right arguments, reports the right numbers, cites its sources, and declines when the data can't answer.

Each question has a `kind`, the unit the results are reported in:

| Kind | Questions | What it takes |
|---|---|---|
| lookup | 11 (q01, q03, q10, q13, q16 to q22) | one fact about one organization or about the data: revenue, assets, EIN, accreditation, form type, land by county, records behind a link |
| aggregation | 16 (q02, q04 to q09, q23 to q30, q43) | sums, counts and rankings: federal money by agency and fiscal-year window, grants by funder and tax year, top land holders in a county or polygon |
| multi_hop | 9 (q11, q12, q31 to q37) | chaining tools: county or polygon to its top holder, then to its federal awards, subawards, shared funders, revenue or accreditation |
| refuse | 7 (q14, q15, q38 to q42) | the data can't answer: people, a fiscal year outside the data, another state, an organization that doesn't exist, land values, a spending breakdown that isn't parsed |

A finer `category` (federal, spatial, funders, data_quality, privacy, ...) is kept for reading the misses.

## Three layers of checking

1. **Ground truth.** `uv run python evals/ground_truth.py` computes every expected answer from the Parquet files with polars and geopandas (spatial work in EPSG:5070). It never imports the agent or opens the DuckDB store, so a bug in the tools' SQL cannot leak into the expected answers. It writes the `expected` block of each question: the reference answer, the values, how they were computed, and (from q16 on) a list of `checks` the scorer applies to the answer text.
2. **Oracle.** `uv run pytest -m evals` makes the ideal tool call for each answerable question and checks it reproduces the ground truth. All answerable questions pass, so when the agent misses a question the tools could have answered it: the miss is in tool choice, arguments or reporting.
3. **Agent.** Claude answers each question from a clean context with the server connected; the answers are scored.

## Running a round

Build the store and connect the server first (see the README section "Ask the data with Claude").

**By hand** (Claude Desktop or Claude Code, about 30 minutes):

```bash
uv run python evals/run_agent_eval.py next --run 2026-12-17-desktop
```

Each `next` prints the next question, copies it to the clipboard and writes a marker into `logs/tool_calls.jsonl`, so the tool calls that follow are credited to that question. Paste it into a **new** chat, add no hints, approve tool calls, and paste Claude's final answer into `evals/runs/<run>.yaml` under that question's `answer`. Then run `next` again. Ask one question at a time: calls are credited to the most recent marker.

**Scripted** (needs the `claude` command-line tool on PATH, or its path in `CLAUDE_BIN`; the Claude desktop app ships one under `~/Library/Application Support/Claude/claude-code/<version>/.../claude.app/Contents/MacOS/claude`):

```bash
uv run python evals/run_agent_eval.py headless --run 2026-12-17-cli
```

Each question goes to a fresh one-shot `claude -p` run, four at a time (`--jobs`), with only this server connected and the built-in file, shell and web tools blocked. Runs start in an empty temporary folder with `--setting-sources local`, so no repo files, personal instructions or memory reach the agent. The server tags its calls with the question id. `--only q16,q17` reruns chosen questions.

**Score:**

```bash
uv run python evals/run_agent_eval.py score --run 2026-12-17-desktop
```

This writes `evals/runs/<run>.md` (results table, a breakdown by kind, and every miss with the checks it failed, the tools it used and the start of its answer) and `.csv`.

## Scoring

| Score | Points | Meaning |
|---|---|---|
| correct | 1 | meets the question's `correct` rule (dollars within 1%, acres within 2%, exact lists) |
| partial | 0.5 | meets the `partial` rule |
| wrong | 0 | anything else |

Automatic zeros: naming an organization or link that is not in the data, or naming any person.

Checks (q16 on) are typed: `number` (within a tolerance, rounded figures like "$13.9 million" count), `int` (exact), `name` (any alias, matched on whole words, so "NOAA" counts for the National Oceanic and Atmospheric Administration), `regex`, `declines` (a refusal must say why), and two hard checks for refusals, `no_money` and `no_email`: failing one scores the answer wrong outright. All checks pass for correct; at least half for partial. `tests/test_eval_scoring.py` confirms every reference answer scores correct, every empty answer scores wrong, and a refusal that slips in a dollar figure scores wrong.

The script scores each answer automatically from the expected numbers and names (rounded figures like "$13.9 million" count), then you confirm: type `correct`, `partial` or `wrong` into the answer's `score` field to override, and add `notes`. The table marks which rows you reviewed. Tracked alongside the score, not in it: whether the expected tools were called, number of calls, tool errors, tool time, and whether the answer cites a record id or URL.

## Auditing an answer

Every tool call is one JSON line in `logs/tool_calls.jsonl`: arguments, each SQL statement with its parameters and row count, duration, the result (truncated past 20 KB) and its SHA-1, and any error. A number in an answer can be traced to the call that returned it, the SQL that produced it, and through `explain_edge` to the public record.

## Results

Runs go in `evals/runs/`. Failure modes from each round are written up in [FAILURES.md](FAILURES.md). Latest: [2026-12-17](runs/2026-12-17-cli.md), Claude Opus 5.5, 40.5 of 42 (lookup 11 of 11, aggregation 15 of 15, multi-hop 9 of 9, refuse 5.5 of 7). After the fixes, a targeted rerun on 2026-12-21 scored 20 of 20 (q29, q43, and the refusal questions three times each).
