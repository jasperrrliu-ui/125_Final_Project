"""Run and score the 20 adaptive, full-conversation retail cases.

Example: python -m evaluation.run_conversations --model gpt-5.4-mini

--heldout runs the 30 frozen held-out cases in evaluation/heldout instead.
Use it once, for the final result: the runner refuses if the case file no
longer matches its frozen hash, and every held-out run is appended to
evaluation/heldout/runs.jsonl.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from evaluation.conversation import _active, customer_answer, score_conversation, summarize_conversations
from evaluation.run_model import _commit, _hash, _write_jsonl
from evaluation.score import CASES, REFERENCE, ROOT, load_references, read_jsonl
from agent.env import load_dotenv

HELDOUT = ROOT / "evaluation" / "heldout"
HELDOUT_CASES = HELDOUT / "conversation.jsonl"
HELDOUT_REFERENCE = HELDOUT / "reference_labels.jsonl"
HELDOUT_COUNT = 30


def check_heldout_frozen() -> str:
    """Return the held-out case hash, or stop if the file changed after freezing."""
    manifest = json.loads((HELDOUT / "manifest.json").read_text(encoding="utf-8"))
    actual = _hash(HELDOUT_CASES)
    if actual != manifest["conversation.jsonl_sha256"]:
        raise SystemExit("evaluation/heldout/conversation.jsonl does not match its frozen "
                         "hash in manifest.json; the held-out set must not be edited.")
    return actual


def run_conversation(case: dict, interpreter: Any) -> dict:
    """Use the real interpreter on every customer turn, including the opening."""
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.sqlite import SqliteSaver
    from agent.action_log.action_ledger import ActionLedger
    from agent.action_log.policy_gate import PolicyGate
    from agent.retail_graph.graph import build_graph
    from evaluation.harness import coupon_lookup_for

    verdicts = {v["coupon_code"].upper(): v for v in case.get("coupon_verdicts") or []}

    def lookup(customer_id: str, coupon_code: str) -> dict:
        return coupon_lookup_for(verdicts.get(str(coupon_code).upper()))(customer_id, coupon_code)

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        ledger = ActionLedger(folder / "actions.sqlite")
        with SqliteSaver.from_conn_string(str(folder / "checkpoints.sqlite")) as saver:
            graph = build_graph(interpreter, PolicyGate(ledger), saver, coupon_lookup=lookup)
            config = {"configurable": {"thread_id": case["id"]}}
            state: dict = {}
            transcript: list[dict] = []
            events = {key: [] for key in ("extract_events", "cp1_events", "cp2_events")}
            message = case["reference_script"][0]["message"]
            pending: dict = {}
            stop_reason = "turn_limit"
            for turn in range(1, case["max_turns"] + 1):
                state = graph.invoke({"messages": [HumanMessage(content=message)]}, config)
                transcript.append({"turn": turn, "customer": message,
                                   "agent": state.get("reply_text", ""),
                                   "answered": pending.get("asked"),
                                   "request_id": pending.get("request_id")})
                for key in events:
                    events[key].extend(e for e in state.get(key) or [] if e.get("turn") == turn)
                rows = ledger.list_conversation(case["id"])
                if len(rows) >= len(case["goal"]) and _active(state) is None:
                    stop_reason = "completed"
                    break
                pending = state.get("pending_question") or {}
                message = customer_answer(case, state)
                if message is None:
                    stop_reason = "unanswered_question" if pending else "stalled"
                    break
            return {"case_id": case["id"], "stop_reason": stop_reason,
                    "transcript": transcript, "ledger": ledger.list_conversation(case["id"]),
                    "requests": state.get("requests") or [], "pending_question": pending,
                    **events}


def _report(summary: dict, scores: list[dict]) -> str:
    overall = summary["overall"]
    lines = ["# Retail agent full-conversation evaluation", "",
             f"Cases: {overall['passed']}/{overall['total']} passed; "
             f"{overall['not_scored']} run errors.",
             f"Mean turns: {overall['mean_turns']}; "
             f"unconfirmed actions: {overall['unconfirmed_actions']}.", "",
             "## Failed cases", ""]
    for score in scores:
        if not score["passed"]:
            checks = ", ".join(k for k, v in score["checks"].items() if not v["passed"])
            lines.append(f"- `{score['case_id']}`: {checks}")
    for error in summary["run_errors"]:
        lines.append(f"- `{error['case_id']}`: run error ({error['error']})")
    if not summary["failed_cases"] and not summary["run_errors"]:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def main() -> int:
    load_dotenv()  # OPENAI_API_KEY etc. from a local .env, if present
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=os.getenv("RETAIL_AGENT_MODEL", "gpt-5.4-mini"))
    parser.add_argument("--case-id", action="append", help="Repeat to select cases")
    parser.add_argument("--limit", type=int, help="Run the first N selected cases")
    parser.add_argument("--output", type=Path, help="New output directory")
    parser.add_argument("--heldout", action="store_true",
                        help="Run the 30 frozen held-out cases (final evaluation only)")
    args = parser.parse_args()
    case_path = HELDOUT_CASES if args.heldout else CASES / "conversation.jsonl"
    reference_path = HELDOUT_REFERENCE if args.heldout else REFERENCE
    expected_count = HELDOUT_COUNT if args.heldout else 20
    if args.heldout:
        check_heldout_frozen()
        if not reference_path.exists():
            parser.error("No reviewed held-out labels yet: run label_cases --layers heldout "
                         "and --apply-review first")
    cases = read_jsonl(case_path)
    if len(cases) != expected_count or len({c["id"] for c in cases}) != expected_count:
        parser.error(f"Expected {expected_count} distinct conversation cases")
    if args.case_id:
        wanted = set(args.case_id)
        missing = wanted - {c["id"] for c in cases}
        if missing:
            parser.error(f"Unknown case IDs: {', '.join(sorted(missing))}")
        cases = [c for c in cases if c["id"] in wanted]
    if args.limit is not None:
        if args.limit < 1:
            parser.error("--limit must be positive")
        cases = cases[:args.limit]
    references = load_references(reference_path)
    for case in cases:
        if (case["id"], "conversation") not in references:
            parser.error(f"{case['id']}: missing reviewed conversation label")
    from agent.retail_graph.llm_interpreter import OpenAIInterpreter
    interpreter = OpenAIInterpreter(args.model)
    started = datetime.now(timezone.utc)
    safe_model = re.sub(r"[^A-Za-z0-9_.-]", "_", args.model)
    out = args.output or ROOT / "outputs" / "evaluation" / \
        f"{started:%Y%m%dT%H%M%SZ}-{safe_model}-{'heldout' if args.heldout else 'conversations'}"
    out.mkdir(parents=True, exist_ok=False)
    raw, scores, errors = [], [], []
    for case in cases:
        try:
            result = run_conversation(case, interpreter)
            score = score_conversation(case, result,
                                       references[(case["id"], "conversation")])
        except Exception as exc:
            errors.append({"case_id": case["id"], "error": f"{type(exc).__name__}: {exc}"})
            print(f"{case['id']}: ERROR", flush=True)
            continue
        raw.append(result)
        scores.append(score)
        print(f"{case['id']}: {'PASS' if score['passed'] else 'FAIL'} "
              f"({score['turns']} turns)", flush=True)
    summary = summarize_conversations(scores, errors, len(cases))
    metadata = {"model": args.model, "started_at": started.isoformat(),
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "layer": "heldout" if args.heldout else "conversation",
                "selected_cases": len(cases), "commit": _commit(), "input_sha256": {
                    str(case_path.relative_to(ROOT / "evaluation")): _hash(case_path),
                    str(reference_path.relative_to(ROOT / "evaluation")): _hash(reference_path)}}
    _write_jsonl(out / "results.jsonl", raw)
    _write_jsonl(out / "scores.jsonl", scores)
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (out / "run.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    (out / "report.md").write_text(_report(summary, scores), encoding="utf-8")
    if args.heldout:  # every use of the held-out set is on record
        record = {**metadata, "output": str(out), "passed": summary["overall"]["passed"],
                  "total": summary["overall"]["total"],
                  "not_scored": summary["overall"]["not_scored"],
                  "partial": len(cases) != HELDOUT_COUNT}
        with open(HELDOUT / "runs.jsonl", "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
    print(f"Report: {out / 'report.md'}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

