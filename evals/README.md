# Evaluating the conservation-network agent

Fifteen plain-language questions in [questions.yaml](questions.yaml) check whether Claude, given the eight MCP tools, picks the right tools, passes the right arguments, reports the right numbers, cites its sources, and declines when the data can't answer.

| Category | Questions | Exercises |
|---|---|---|
| lookup | q01 | latest filing, tax year |
| partners | q02, q09 | partner lists, co-held land |
| evidence | q03, q12 | the records behind a link, a pass-through money chain |
| funders | q04 | funders shared by two organizations |
| federal | q05, q06 | prime awards by agency, subawards passed on |
| spatial | q07, q08, q11 | county and polygon land holders, unlinked holders |
| data_quality | q10, q13 | PAD-US lag, matching precision |
| privacy | q14 | declining a question about people |
| unanswerable | q15 | declining instead of inventing a figure |

## Three layers of checking

1. **Ground truth.** `uv run python evals/ground_truth.py` computes every expected answer from the Parquet files with polars and geopandas (spatial work in EPSG:5070). It never imports the agent or opens the DuckDB store, so a bug in the tools' SQL cannot leak into the expected answers. It writes the `expected` block of each question.
2. **Oracle.** `uv run pytest -m evals` makes the ideal tool call for each answerable question and checks it reproduces the ground truth. All 14 pass, so when the agent misses a question the tools could have answered it: the miss is in tool choice, arguments or reporting.
3. **Agent.** Claude answers each question from a clean context with the server connected; the answers are scored.

## Running a round

Build the store and connect the server first (see the README section "Ask the data with Claude").

**By hand** (Claude Desktop or Claude Code, about 30 minutes):

```bash
uv run python evals/run_agent_eval.py next --run 2026-12-17-desktop
```

Each `next` prints the next question, copies it to the clipboard and writes a marker into `logs/tool_calls.jsonl`, so the tool calls that follow are credited to that question. Paste it into a **new** chat, add no hints, approve tool calls, and paste Claude's final answer into `evals/runs/<run>.yaml` under that question's `answer`. Then run `next` again. Ask one question at a time: calls are credited to the most recent marker.

**Scripted** (needs the `claude` command-line tool on PATH):

```bash
uv run python evals/run_agent_eval.py headless --run 2026-12-17-cli
```

Each question goes to a fresh one-shot `claude -p` run with only this server connected, and the server tags its calls with the question id.

**Score:**

```bash
uv run python evals/run_agent_eval.py score --run 2026-12-17-desktop
```

This writes `evals/runs/<run>.md` (results table) and `.csv`.

## Scoring

| Score | Points | Meaning |
|---|---|---|
| correct | 1 | meets the question's `correct` rule (dollars within 1%, acres within 2%, exact lists) |
| partial | 0.5 | meets the `partial` rule |
| wrong | 0 | anything else |

Automatic zeros: naming an organization or link that is not in the data, or naming any person.

The script scores each answer automatically from the expected numbers and names (rounded figures like "$13.9 million" count), then you confirm: type `correct`, `partial` or `wrong` into the answer's `score` field to override, and add `notes`. The table marks which rows you reviewed. Tracked alongside the score, not in it: whether the expected tools were called, number of calls, tool errors, tool time, and whether the answer cites a record id or URL.

## Auditing an answer

Every tool call is one JSON line in `logs/tool_calls.jsonl`: arguments, each SQL statement with its parameters and row count, duration, the result (truncated past 20 KB) and its SHA-1, and any error. A number in an answer can be traced to the call that returned it, the SQL that produced it, and through `explain_edge` to the public record.

## Results

Runs go in `evals/runs/`. Failure modes from each round are written up in [FAILURES.md](FAILURES.md).
