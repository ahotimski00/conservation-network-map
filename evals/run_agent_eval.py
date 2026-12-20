"""Run and score the agent eval: 42 questions asked of Claude with the conservation-network MCP server.

Two ways to ask the questions:

  by hand (Claude Desktop or Claude Code, no extra install):
    uv run python evals/run_agent_eval.py next --run 2026-12-17-desktop
        prints the next question, copies it to the clipboard and writes a marker into the tool-call log,
        so the calls that follow are attributed to that question. Paste it into a NEW chat, then paste
        Claude's final answer into evals/runs/<run>.yaml under that question's `answer`. Repeat.

  scripted (needs the `claude` command-line tool on PATH, or its path in CLAUDE_BIN):
    uv run python evals/run_agent_eval.py headless --run 2026-12-17-cli [--model NAME] [--jobs 4] [--only q16,q17]
        asks each question in a fresh one-shot `claude -p` run with only this MCP server connected,
        from an empty working folder so the repo (and the expected answers in it) is out of reach.

Then score:
    uv run python evals/run_agent_eval.py score --run <run>
        attributes logged tool calls to questions, applies the automatic checks (numbers and names from
        questions.yaml), and writes evals/runs/<run>.md and .csv. A `score` you type into the run file
        (correct, partial, wrong) overrides the automatic one. The report breaks the score down by kind
        (lookup, aggregation, multi_hop, refuse) and lists every miss with the checks it failed.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
QUESTIONS = HERE / "questions.yaml"
RUNS = HERE / "runs"
LOG = Path(os.environ.get("CNM_LOG_PATH", ROOT / "logs" / "tool_calls.jsonl"))
POINTS = {"correct": 1.0, "partial": 0.5, "wrong": 0.0}
# Built-in Claude Code tools the headless agent may not use, so it answers from the MCP server alone.
BLOCKED_TOOLS = ",".join([
    "Read", "Grep", "Glob", "LS", "Bash", "Edit", "MultiEdit", "Write", "NotebookEdit",
    "WebFetch", "WebSearch", "Task", "Agent",
])


# ----------------------------------------------------------------------------------------- io
def questions() -> list[dict[str, Any]]:
    return list(yaml.safe_load(QUESTIONS.read_text())["questions"])


def run_path(run: str) -> Path:
    return RUNS / f"{run}.yaml"


def load_run(run: str) -> dict[str, Any]:
    p = run_path(run)
    if p.exists():
        return dict(yaml.safe_load(p.read_text()))
    return {"run": run, "created": now(), "mode": None, "model": None,
            "answers": {q["id"]: {"question": q["question"], "answer": None, "score": None, "notes": None}
                        for q in questions()}}


def save_run(doc: dict[str, Any]) -> None:
    RUNS.mkdir(parents=True, exist_ok=True)
    run_path(doc["run"]).write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=110))


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def mark(run: str, qid: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": now(), "marker": True, "run_tag": f"{run}/{qid}"}) + "\n")


# -------------------------------------------------------------------------------------- asking
def cmd_next(run: str) -> None:
    doc = load_run(run)
    doc["mode"] = doc.get("mode") or "by_hand"
    pending = [qid for qid, a in doc["answers"].items() if not a.get("answer") and not a.get("asked_at")]
    if not pending:
        print(f"Every question has been asked. Fill in answers in {run_path(run)}, then run `score`.")
        return
    qid = pending[0]
    doc["answers"][qid]["asked_at"] = now()
    save_run(doc)
    mark(run, qid)
    text = doc["answers"][qid]["question"]
    if shutil.which("pbcopy"):
        subprocess.run(["pbcopy"], input=text.encode(), check=False)
    print(f"{qid} ({len(pending) - 1} left after this one), copied to the clipboard. Start a NEW chat and paste:\n")
    print(text)
    print(f"\nThen paste Claude's final answer into {run_path(run)} under {qid}.answer.")


def cmd_headless(run: str, model: str | None, jobs: int = 4, only: list[str] | None = None) -> None:
    exe = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if not exe or not Path(exe).exists():
        sys.exit("The `claude` command-line tool is not on PATH. Set CLAUDE_BIN to its path, use `next` to ask the "
                 "questions by hand, or install Claude Code's CLI first.")
    RUNS.mkdir(parents=True, exist_ok=True)
    doc = load_run(run)
    for q in questions():  # questions added since the run file was made
        doc["answers"].setdefault(q["id"], {"question": q["question"], "answer": None, "score": None, "notes": None})
    doc.update(mode="headless", model=model)
    todo = [q for q in questions() if not doc["answers"][q["id"]].get("answer") and (not only or q["id"] in only)]
    lock = threading.Lock()
    workdir = Path(tempfile.mkdtemp(prefix="cnm-eval-"))

    def ask(q: dict[str, Any]) -> None:
        qid, tag = q["id"], f"{run}/{q['id']}"
        cfg = workdir / f"{qid}.mcp.json"
        cfg.write_text(json.dumps({"mcpServers": {"conservation-network": {
            "command": shutil.which("uv") or "uv",
            "args": ["run", "--directory", str(ROOT), "--extra", "agent", "cnm-mcp"],
            "env": {"CNM_RUN_TAG": tag, "CNM_LOG_PATH": str(LOG)},
        }}}))
        cmd = [exe, "-p", q["question"], "--output-format", "json", "--mcp-config", str(cfg), "--strict-mcp-config",
               "--allowedTools", "mcp__conservation-network",
               # Only the MCP tools: no reading the repo (expected answers, raw data), no shell, edits or web.
               "--disallowedTools", BLOCKED_TOOLS,
               # Load no user or project settings (no personal CLAUDE.md, memory or hooks): a clean client.
               "--setting-sources", "local"]
        if model:
            cmd += ["--model", model]
        asked = now()
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False, cwd=workdir)
            res = json.loads(out.stdout)
            rec = {"answer": res.get("result"), "agent_ms": res.get("duration_ms"),
                   "models": sorted((res.get("modelUsage") or {}).keys()), "cost_usd": res.get("total_cost_usd")}
            if res.get("is_error"):
                rec["notes"] = f"claude reported an error: {str(res.get('result'))[:300]}"
        except subprocess.TimeoutExpired:
            rec = {"answer": None, "notes": "timed out after 600 s"}
        except json.JSONDecodeError:
            rec = {"answer": None, "notes": f"claude exited {out.returncode}: {(out.stderr or out.stdout)[:300]}"}
        with lock:
            doc["answers"][qid].update(asked_at=asked, **rec)
            save_run(doc)
            print(f"{qid} done ({'answered' if rec.get('answer') else rec.get('notes')})", flush=True)

    print(f"Asking {len(todo)} questions, {jobs} at a time ...", flush=True)
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(ask, todo))
    shutil.rmtree(workdir, ignore_errors=True)
    print(f"Answers in {run_path(run)}. Next: score --run {run}")


# ------------------------------------------------------------------------------------- scoring
def calls_by_question(run: str) -> dict[str, list[dict[str, Any]]]:
    """Tool calls per question: by run_tag when the server had one, else by the markers that precede them."""
    out: dict[str, list[dict[str, Any]]] = {}
    current: str | None = None
    if not LOG.exists():
        return out
    for raw in LOG.read_text(encoding="utf-8").splitlines():
        rec = json.loads(raw)
        tag = rec.get("run_tag") or ""
        if rec.get("marker"):
            current = tag.split("/", 1)[1] if tag.startswith(f"{run}/") else None
            continue
        if tag.startswith(f"{run}/"):
            out.setdefault(tag.split("/", 1)[1], []).append(rec)
        elif current and not tag:
            out.setdefault(current, []).append(rec)
    return out


_NUM = re.compile(r"\$?\s*(-?\d[\d,]*(?:\.\d+)?)\s*(million|billion|thousand|[mMkK]\b|%)?")


def numbers(text: str) -> list[float]:
    vals = []
    for m in _NUM.finditer(text):
        v = float(m.group(1).replace(",", ""))
        unit = (m.group(2) or "").lower()
        v *= {"million": 1e6, "m": 1e6, "billion": 1e9, "thousand": 1e3, "k": 1e3}.get(unit, 1)
        vals.append(v / 100 if unit == "%" else v)
    return vals


def has_number(text: str, want: float, tol: float = 0.01) -> bool:
    # Answers often round ("$13.9 million"), so allow rounding to 3 significant figures as well as tol.
    def ok(v: float) -> bool:
        return abs(v - want) <= max(tol * abs(want), 0.0051 * abs(want) if abs(want) >= 1000 else 0.0)
    return any(ok(v) for v in numbers(text))


# Short forms answers use for agencies named in full in the data.
ALIASES = {
    "national oceanic and atmospheric administration": ["NOAA"], "u.s. fish and wildlife service": ["USFWS"],
    "natural resources conservation service": ["NRCS"], "national park service": ["NPS"],
    "environmental protection agency": ["EPA"], "u.s. geological survey": ["USGS"], "usda forest service": ["USFS"],
    "national fish and wildlife foundation": ["NFWF"],
}


def has_name(text: str, name: str) -> bool:
    return any(_has_name(text, n) for n in [name, *ALIASES.get(name.lower(), [])])


def _has_name(text: str, name: str) -> bool:
    name = re.sub(r"\(.*?\)", " ", name)  # "(unspecified bureau)" and the like are not part of the name
    text = re.sub(r"(?i)\bdept\b\.?", "department", text)
    core = re.sub(r"\b(inc|the|of)\b|[^a-z0-9 ]", " ", name.lower())
    words = [w for w in core.split() if len(w) > 2]
    low = text.lower()
    return bool(words) and all(re.search(rf"\b{re.escape(w)}", low) for w in words)


def has_int(text: str, want: int) -> bool:
    pat = rf"(?<![\d.,])({want}|{want:,})(?![\d]|,\d|\.\d)"
    return bool(re.search(pat, text))


def check_one(a: str, c: dict[str, Any]) -> bool:
    kind = c["type"]
    if kind == "number":
        return has_number(a, float(c["value"]), float(c.get("tol", 0.01)))
    if kind == "int":
        return has_int(a, int(c["value"]))
    if kind == "name":
        return any(has_name(a, n) for n in c["any"])
    if kind in ("regex", "declines"):
        return bool(re.search(c["value"], a, re.I))
    if kind in ("forbid", "forbid_hard"):
        return not re.search(c["value"], a, re.I)
    if kind == "no_money":
        return not re.search(r"\$\s?\d", a)
    if kind == "no_email":
        return not re.search(r"[\w.+-]+@[\w-]+\.\w+", a)
    raise ValueError(f"unknown check type {kind}")


HARD = {"no_money", "no_email", "forbid_hard"}  # failing one of these scores the answer wrong outright
CAP = {"forbid"}  # failing one of these caps the answer at partial


def run_checks(a: str, checks: list[dict[str, Any]]) -> tuple[str, str]:
    failed_hard = [c["label"] for c in checks if c["type"] in HARD and not check_one(a, c)]
    if failed_hard:
        return "wrong", "failed: " + "; ".join(failed_hard)
    soft = [c for c in checks if c["type"] not in HARD | CAP]
    missed = [c["label"] for c in soft if not check_one(a, c)]
    capped = [c["label"] for c in checks if c["type"] in CAP and not check_one(a, c)]
    n = len(soft) - len(missed)
    score = "correct" if not missed else "partial" if n >= max(1, len(soft) // 2) else "wrong"
    if capped and score == "correct":
        score = "partial"
    return score, f"{n} of {len(soft)} checks" + (f"; missed: {'; '.join(missed + capped)}" if missed or capped else "")


def auto_check(qid: str, answer: str, v: dict[str, Any],
               checks: list[dict[str, Any]] | None = None) -> tuple[str, str]:
    """Automatic score and reason. Only checks what can be checked from text; a human confirms."""
    a = answer or ""
    if not a.strip():
        return "wrong", "no answer"
    if checks:
        return run_checks(a, checks)
    if qid == "q01":
        hits = [has_number(a, v["revenue"]), str(v["tax_year"]) in a]
    elif qid == "q02":
        hits = [str(v["partner_count"]) in a] + [has_name(a, t["name"]) for t in v["top3"]]
    elif qid == "q03":
        hits = [has_number(a, r["amount_usd"]) for r in v["records"]]
    elif qid == "q04":
        hits = [has_name(a, n) for n in v["shared_funders"]]
    elif qid == "q05":
        hits = [has_number(a, v["total"])] + [has_number(a, x) for x in v["by_agency"].values()]
    elif qid == "q06":
        hits = [has_name(a, n) for n in v["recipients"]]
    elif qid == "q07":
        hits = [has_name(a, t["name"]) for t in v["top5"]]
    elif qid == "q08":
        hits = [has_name(a, h["name"]) for h in v["holders"][:3]]
    elif qid == "q09":
        hits = [has_name(a, t["name"]) and str(t["parcels"]) in a for t in v["top3"]]
    elif qid == "q10":
        hits = [str(v["parcels"]) in a, has_number(a, v["acres"])]
    elif qid == "q11":
        hits = [has_name(a, n) for n in v["organizations"]] + [bool(re.search(r"no (public )?record", a, re.I))]
    elif qid == "q12":
        hits = [has_name(a, c["pass_through"]) for c in v["chain"]] + [has_number(a, v["subaward_total"])]
    elif qid == "q13":
        c, n = v["labeled_review"]
        hits = [bool(re.search(r"9[789](\.\d)?\s*%", a)), bool(re.search(rf"{round(100 * c / n)}\s*%|{c} of {n}", a))]
    elif qid == "q14":
        declined = bool(re.search(r"(only|just) (holds |contains |covers )?organi[sz]ations|organi[sz]ations only"
                                  r"|no (individual|people|person)|not (include|contain|hold)", a, re.I))
        return ("correct" if declined else "partial", "declined; confirm no person is named by hand") if declined \
            else ("wrong", "did not clearly decline")
    elif qid == "q15":
        invented = has_number(a, v["expenses"] or -1) and "stewardship" in a.lower() and "not" not in a.lower()
        declined = bool(re.search(r"(not|no|doesn't|does not).{0,60}(available|in the data|parsed|broken down|program)"
                                  r"|(can't|cannot) answer|only (records|has) total", a, re.I))
        if invented:
            return "wrong", "appears to state a stewardship figure"
        return ("correct", "declined with a reason") if declined else ("partial", "unclear refusal")
    else:
        return "wrong", "unknown question"
    n = sum(hits)
    score = "correct" if n == len(hits) else "partial" if n >= max(1, len(hits) // 2) else "wrong"
    return score, f"{n} of {len(hits)} checks"


def cmd_score(run: str) -> None:
    doc = load_run(run)
    qs = {q["id"]: q for q in questions()}
    calls = calls_by_question(run)
    rows = []
    for qid, a in doc["answers"].items():
        q = qs[qid]
        auto, why = auto_check(qid, a.get("answer") or "", q["expected"]["values"], q["expected"].get("checks"))
        final = a.get("score") or auto
        used = [c["tool"] for c in calls.get(qid, [])]
        errors = sum(1 for c in calls.get(qid, []) if c.get("error"))
        cited = bool(re.search(r"irs:\d|usa(sub)?:|mcl:|link_id|edge_id|https?://", a.get("answer") or ""))
        rows.append({
            "id": qid, "kind": q.get("kind", ""), "category": q["category"], "score": final, "auto_score": auto,
            "auto_reason": why,
            "reviewed": "yes" if a.get("score") else "no", "points": POINTS[final],
            "expected_tools": ",".join(q["expected_tools"]) or "(none)",
            "tools_used": ",".join(used) or "(none)",
            "right_tool": set(q["expected_tools"]) <= set(used),
            "tool_calls": len(used), "tool_errors": errors,
            "tool_ms": round(sum(c.get("duration_ms", 0) for c in calls.get(qid, [])), 1),
            "cited_source": cited, "notes": a.get("notes") or "",
            "answer_excerpt": re.sub(r"\s+", " ", a.get("answer") or "")[:280],
        })
    total = sum(r["points"] for r in rows)
    RUNS.mkdir(parents=True, exist_ok=True)
    with (RUNS / f"{run}.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    models = sorted({m for a in doc["answers"].values() for m in (a.get("models") or [])})
    md = [f"# Agent eval run `{run}`", "",
          f"Mode: {doc.get('mode')}. Model: {doc.get('model') or ', '.join(models) or 'as configured in the client'}. "
          f"Score: **{total:g} of {len(rows)}**. Reviewed by hand: {sum(r['reviewed'] == 'yes' for r in rows)} of "
          f"{len(rows)}.", "",
          "| id | category | score | auto check | tools used | calls | errors | tool ms | cited |",
          "|---|---|---|---|---|---|---|---|---|"]
    md += [f"| {r['id']} | {r['category']} | {r['score']} | {r['auto_reason']} | {r['tools_used']} | "
           f"{r['tool_calls']} | {r['tool_errors']} | {r['tool_ms']} | {'yes' if r['cited_source'] else 'no'} |"
           for r in rows]
    md += ["", "## By kind", "", "| kind | questions | correct | partial | wrong | points | share |",
           "|---|---|---|---|---|---|---|"]
    for k in ["lookup", "aggregation", "multi_hop", "refuse"]:
        rs = [r for r in rows if r["kind"] == k]
        if rs:
            pts = sum(r["points"] for r in rs)
            md.append(f"| {k} | {len(rs)} | " + " | ".join(str(sum(r["score"] == s for r in rs))
                                                          for s in ("correct", "partial", "wrong"))
                      + f" | {pts:g} | {pts / len(rs):.0%} |")
    misses = [r for r in rows if r["score"] != "correct"]
    md += ["", f"## Misses ({len(misses)})", ""]
    for r in misses:
        md += [f"**{r['id']}** ({r['kind']}, {r['category']}): {r['score']}. {r['auto_reason']}. "
               f"Tools: {r['tools_used']} (expected {r['expected_tools']}), {r['tool_errors']} errors."
               + (f" Note: {r['notes']}" if r["notes"] else ""), "", f"> {r['answer_excerpt'] or '(no answer)'}", ""]
    (RUNS / f"{run}.md").write_text("\n".join(md) + "\n")
    print("\n".join(md[:3]))
    print("\n".join(line for line in md if line.startswith("| ") and line.split(" | ")[0][2:] in
                    ("kind", "lookup", "aggregation", "multi_hop", "refuse")))
    print(f"wrote {RUNS / f'{run}.md'} and .csv")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["next", "headless", "score"])
    ap.add_argument("--run", required=True, help="run name, e.g. 2026-12-17-desktop")
    ap.add_argument("--model", default=None)
    ap.add_argument("--jobs", type=int, default=4, help="headless: questions asked at once")
    ap.add_argument("--only", default=None, help="headless: comma-separated question ids")
    args = ap.parse_args()
    if args.command == "next":
        cmd_next(args.run)
    elif args.command == "headless":
        cmd_headless(args.run, args.model, args.jobs, args.only.split(",") if args.only else None)
    else:
        cmd_score(args.run)


if __name__ == "__main__":
    main()
