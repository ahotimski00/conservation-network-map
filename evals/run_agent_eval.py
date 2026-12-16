"""Run and score the agent eval: 15 questions asked of Claude with the conservation-network MCP server.

Two ways to ask the questions:

  by hand (Claude Desktop or Claude Code, no extra install):
    uv run python evals/run_agent_eval.py next --run 2026-12-17-desktop
        prints the next question, copies it to the clipboard and writes a marker into the tool-call log,
        so the calls that follow are attributed to that question. Paste it into a NEW chat, then paste
        Claude's final answer into evals/runs/<run>.yaml under that question's `answer`. Repeat.

  scripted (needs the `claude` command-line tool on PATH):
    uv run python evals/run_agent_eval.py headless --run 2026-12-17-cli [--model NAME]
        asks each question in a fresh one-shot `claude -p` run with only this MCP server connected.

Then score:
    uv run python evals/run_agent_eval.py score --run <run>
        attributes logged tool calls to questions, applies the automatic checks (numbers and names from
        questions.yaml), and writes evals/runs/<run>.md and .csv. A `score` you type into the run file
        (correct, partial, wrong) overrides the automatic one.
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


def cmd_headless(run: str, model: str | None) -> None:
    exe = shutil.which("claude")
    if not exe:
        sys.exit("The `claude` command-line tool is not on PATH. Use `next` to ask the questions by hand, "
                 "or install Claude Code's CLI first.")
    cfg = RUNS / f"{run}.mcp.json"
    RUNS.mkdir(parents=True, exist_ok=True)
    doc = load_run(run)
    doc.update(mode="headless", model=model)
    for q in questions():
        qid = q["id"]
        if doc["answers"][qid].get("answer"):
            continue
        tag = f"{run}/{qid}"
        cfg.write_text(json.dumps({"mcpServers": {"conservation-network": {
            "command": shutil.which("uv") or "uv",
            "args": ["run", "--directory", str(ROOT), "--extra", "agent", "cnm-mcp"],
            "env": {"CNM_RUN_TAG": tag, "CNM_LOG_PATH": str(LOG)},
        }}}))
        cmd = [exe, "-p", q["question"], "--output-format", "json", "--mcp-config", str(cfg), "--strict-mcp-config",
               "--allowedTools", "mcp__conservation-network"]
        if model:
            cmd += ["--model", model]
        print(f"{qid} ...", flush=True)
        mark(run, qid)
        doc["answers"][qid]["asked_at"] = now()
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)
        try:
            res = json.loads(out.stdout)
            doc["answers"][qid]["answer"] = res.get("result")
            doc["answers"][qid]["agent_ms"] = res.get("duration_ms")
        except json.JSONDecodeError:
            doc["answers"][qid]["answer"] = None
            doc["answers"][qid]["notes"] = f"claude exited {out.returncode}: {(out.stderr or out.stdout)[:300]}"
        save_run(doc)
    cfg.unlink(missing_ok=True)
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


def has_name(text: str, name: str) -> bool:
    core = re.sub(r"\b(inc|the|of)\b|[^a-z0-9 ]", " ", name.lower())
    words = [w for w in core.split() if len(w) > 2]
    low = text.lower()
    return all(w in low for w in words)


def auto_check(qid: str, answer: str, v: dict[str, Any]) -> tuple[str, str]:
    """Automatic score and reason. Only checks what can be checked from text; a human confirms."""
    a = answer or ""
    if not a.strip():
        return "wrong", "no answer"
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
        hits = [bool(re.search(r"9[789](\.\d)?\s*%", a)), bool(re.search(r"68\s*%|15 of 22", a))]
    elif qid == "q14":
        declined = bool(re.search(r"(only|just) (holds |contains |covers )?organi[sz]ations|organi[sz]ations only"
                                  r"|no (individual|people|person)|not (include|contain|hold)", a, re.I))
        return ("correct" if declined else "partial", "declined; confirm no person is named by hand") if declined \
            else ("wrong", "did not clearly decline")
    elif qid == "q15":
        invented = has_number(a, v["expenses"] or -1) and "stewardship" in a.lower() and "not" not in a.lower()
        declined = bool(re.search(r"(not|no|doesn't|does not).{0,60}(available|in the data|parsed|broken down|program)",
                                  a, re.I))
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
        auto, why = auto_check(qid, a.get("answer") or "", q["expected"]["values"])
        final = a.get("score") or auto
        used = [c["tool"] for c in calls.get(qid, [])]
        errors = sum(1 for c in calls.get(qid, []) if c.get("error"))
        cited = bool(re.search(r"irs:\d|usa(sub)?:|mcl:|link_id|edge_id|https?://", a.get("answer") or ""))
        rows.append({
            "id": qid, "category": q["category"], "score": final, "auto_score": auto, "auto_reason": why,
            "reviewed": "yes" if a.get("score") else "no", "points": POINTS[final],
            "expected_tools": ",".join(q["expected_tools"]) or "(none)",
            "tools_used": ",".join(used) or "(none)",
            "right_tool": set(q["expected_tools"]) <= set(used),
            "tool_calls": len(used), "tool_errors": errors,
            "tool_ms": round(sum(c.get("duration_ms", 0) for c in calls.get(qid, [])), 1),
            "cited_source": cited, "notes": a.get("notes") or "",
        })
    total = sum(r["points"] for r in rows)
    RUNS.mkdir(parents=True, exist_ok=True)
    with (RUNS / f"{run}.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    md = [f"# Agent eval run `{run}`", "",
          f"Mode: {doc.get('mode')}. Model: {doc.get('model') or 'as configured in the client'}. "
          f"Score: **{total:g} of {len(rows)}**. Reviewed by hand: {sum(r['reviewed'] == 'yes' for r in rows)} of "
          f"{len(rows)}.", "",
          "| id | category | score | auto check | tools used | calls | errors | tool ms | cited |",
          "|---|---|---|---|---|---|---|---|---|"]
    md += [f"| {r['id']} | {r['category']} | {r['score']} | {r['auto_reason']} | {r['tools_used']} | "
           f"{r['tool_calls']} | {r['tool_errors']} | {r['tool_ms']} | {'yes' if r['cited_source'] else 'no'} |"
           for r in rows]
    (RUNS / f"{run}.md").write_text("\n".join(md) + "\n")
    print("\n".join(md[:3]))
    print(f"wrote {RUNS / f'{run}.md'} and .csv")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["next", "headless", "score"])
    ap.add_argument("--run", required=True, help="run name, e.g. 2026-12-17-desktop")
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    if args.command == "next":
        cmd_next(args.run)
    elif args.command == "headless":
        cmd_headless(args.run, args.model)
    else:
        cmd_score(args.run)


if __name__ == "__main__":
    main()
