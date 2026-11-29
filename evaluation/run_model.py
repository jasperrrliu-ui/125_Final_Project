"""Run the retail interpreter on CP1/CP2 cases and score the results.

Example: python -m evaluation.run_model --model gpt-5.4-mini --layers cp1,cp2
Results go under outputs/evaluation/ by default. This command never sends
reference labels to the interpreter; they are used only after each run.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Callable

from evaluation.score import CASES, REFERENCE, ROOT, load_cases, load_references, score_case, summarize
from agent.env import load_dotenv


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str) + "\n")


def _report(summary: dict, scores: list[dict], errors: list[dict]) -> str:
    overall = summary["overall"]
    lines = ["# Retail agent checkpoint evaluation", "",
             f"Cases: {overall['total']} scored; {overall['passed']} passed; "
             f"{len(errors)} run errors.",
             f"Unconfirmed actions: {overall['unconfirmed_actions']}.", "",
             "## By layer", "", "| Layer | Passed | Total |", "| --- | ---: | ---: |"]
    for name, info in summary["by_layer"].items():
        lines.append(f"| {name} | {info['passed']} | {info['total']} |")
    lines += ["", "## Failed cases", ""]
    for score in scores:
        if not score["passed"]:
            failed = ", ".join(name for name, check in score["checks"].items()
                               if not check["passed"])
            lines.append(f"- `{score['case_id']}`: {failed}")
    for error in errors:
        lines.append(f"- `{error['case_id']}`: run error ({error['error']})")
    if not summary["failed_cases"] and not errors:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def run_batch(cases: list[dict], references: dict, interpreter: Any,
              execute: Callable[[dict, Any], dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """Keep running after one failed case; return raw runs, scores, errors."""
    raw, scores, errors = [], [], []
    for case in cases:
        try:
            result = execute(case, interpreter)
            score = score_case(case, result, references)
        except Exception as exc:
            errors.append({"case_id": case["id"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        raw.append(result)
        scores.append(score)
        print(f"{case['id']}: {'PASS' if score['passed'] else 'FAIL'}", flush=True)
    return raw, scores, errors


def main() -> int:
    load_dotenv()  # OPENAI_API_KEY etc. from a local .env, if present
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=os.getenv("RETAIL_AGENT_MODEL", "gpt-5.4-mini"))
    parser.add_argument("--layers", default="cp1,cp2", help="cp1, cp2, or cp1,cp2")
    parser.add_argument("--case-id", action="append", help="Run only this case ID; repeatable")
    parser.add_argument("--limit", type=int, help="Run the first N selected cases")
    parser.add_argument("--output", type=Path, help="Output directory (must not exist)")
    args = parser.parse_args()
    layers = tuple(dict.fromkeys(x.strip() for x in args.layers.split(",") if x.strip()))
    cases = load_cases(layers)
    if args.case_id:
        wanted = set(args.case_id)
        found = {case["id"] for case in cases}
        if wanted - found:
            parser.error(f"Unknown case IDs: {', '.join(sorted(wanted - found))}")
        cases = [case for case in cases if case["id"] in wanted]
    if args.limit is not None:
        if args.limit < 1:
            parser.error("--limit must be positive")
        cases = cases[:args.limit]
    references = load_references()
    # Validate labels before making any paid model calls.
    for case in cases:
        needed = {"extraction"} if case["layer"] == "cp1" else \
            {"policy", "reading"} if case["category"] == "receipt_answer" else \
            {"reading"} if case["category"] == "consent" else {"policy"}
        missing = needed - {question for id_, question in references if id_ == case["id"]}
        if missing:
            parser.error(f"{case['id']}: missing labels {sorted(missing)}")
    from agent.retail_graph.llm_interpreter import OpenAIInterpreter
    from evaluation.harness import run_case

    interpreter = OpenAIInterpreter(args.model)
    started = datetime.now(timezone.utc)
    safe_model = re.sub(r"[^A-Za-z0-9_.-]", "_", args.model)
    out = args.output or ROOT / "outputs" / "evaluation" / \
        f"{started:%Y%m%dT%H%M%SZ}-{safe_model}"
    out.mkdir(parents=True, exist_ok=False)
    raw, scores, errors = run_batch(cases, references, interpreter, run_case)
    summary = summarize(scores)
    summary["run_errors"] = errors
    summary["selected_cases"] = len(cases)
    summary["overall"]["not_scored"] = len(errors)
    metadata = {"model": args.model, "started_at": started.isoformat(),
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "layers": layers, "selected_cases": len(cases), "commit": _commit(),
                "policy_version": json.loads((ROOT / "processed_data" / "policy" /
                                              "policy_v1.json").read_text(encoding="utf-8"))["version"],
                "input_sha256": {**{f"cases/{layer}.jsonl": _hash(CASES / f"{layer}.jsonl")
                                    for layer in layers},
                                 "labels/reference_labels.jsonl": _hash(REFERENCE)}}
    _write_jsonl(out / "results.jsonl", raw)
    _write_jsonl(out / "scores.jsonl", scores)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (out / "run.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    (out / "report.md").write_text(_report(summary, scores, errors), encoding="utf-8")
    print(f"Report: {out / 'report.md'}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
