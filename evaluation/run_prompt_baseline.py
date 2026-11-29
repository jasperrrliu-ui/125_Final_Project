"""Run the policy-in-prompt decision ablation on conversation cases."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from time import perf_counter
from typing import Any

from evaluation.conversation import _active, customer_answer
from evaluation.prompt_baseline import (BaselineSimulationGate, OpenAIPolicyClient,
                                        PolicyDecisionProvider, PolicyPromptSources)
from evaluation.run_model import _commit, _hash, _write_jsonl
from evaluation.score import CASES, REFERENCE, ROOT, load_references, read_jsonl
from evaluation.score_policy_ab import A_RUN, load_a_operations, score_case, summarize
from evaluation.sources import GUIDELINES, POLICY
from agent.env import load_dotenv


def run_case(case: dict, interpreter: Any, policy_client: Any,
             sources: PolicyPromptSources) -> dict:
    """Use the same graph, reads, customer, and confirmation path as production."""
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.sqlite import SqliteSaver
    from agent.action_log.action_ledger import ActionLedger
    from agent.retail_graph.graph import build_graph
    from agent.retail_tools.read_tools import lookup_order
    from evaluation.harness import coupon_lookup_for

    verdicts = {v["coupon_code"].upper(): v for v in case.get("coupon_verdicts") or []}

    def lookup(customer_id: str, coupon_code: str) -> dict:
        return coupon_lookup_for(verdicts.get(str(coupon_code).upper()))(customer_id, coupon_code)

    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        ledger = ActionLedger(folder / "actions.sqlite")
        gate = BaselineSimulationGate(ledger)
        provider = PolicyDecisionProvider(
            policy_client, sources, order_lookup=lookup_order,
            coupon_lookup=lookup, policy=gate.policy)
        with SqliteSaver.from_conn_string(str(folder / "checkpoints.sqlite")) as saver:
            graph = build_graph(interpreter, gate, saver, coupon_lookup=lookup,
                                decision_provider=provider)
            config = {"configurable": {"thread_id": case["id"]}, "recursion_limit": 100}
            state: dict = {}
            transcript: list[dict] = []
            events = {key: [] for key in ("extract_events", "cp1_events", "cp2_events")}
            message = case["reference_script"][0]["message"]
            pending: dict = {}
            stop_reason = "turn_limit"
            for turn in range(1, case["max_turns"] + 1):
                started = perf_counter()
                state = graph.invoke({"messages": [HumanMessage(content=message)]}, config)
                print(f"  turn {turn}: {perf_counter() - started:.1f}s, "
                      f"{len(provider.calls)} policy calls so far", flush=True)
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
            return {"case_id": case["id"], "baseline": "prompt",
                    "stop_reason": stop_reason, "transcript": transcript,
                    "ledger": ledger.list_conversation(case["id"]),
                    "requests": state.get("requests") or [],
                    "pending_question": pending,
                    "policy_decision_calls": provider.calls, **events}


def _diagnostics(results: list[dict], errors: list[dict], selected: int) -> dict:
    turns = [len(r["transcript"]) for r in results]
    needs = Counter(name for result in results
                    for call in result["policy_decision_calls"]
                    if call["raw_decision"].get("kind") == "need"
                    for name in call["raw_decision"].get("need") or [])
    return {"selected_cases": selected, "completed": sum(
            r["stop_reason"] == "completed" for r in results),
            "run_errors": errors, "mean_turns": round(sum(turns) / len(turns), 2)
            if turns else None,
            "simulated_actions": sum(row.get("outcome") == "simulated"
                                     for r in results for row in r["ledger"]),
            "blocked_actions": sum(row.get("outcome") == "blocked"
                                   for r in results for row in r["ledger"]),
            "policy_model_calls": sum(len(r["policy_decision_calls"]) for r in results),
            "model_need_facts": dict(sorted(needs.items())),
            "unaskable_fact_handoffs": sum(
                row.get("reason_code") == "model_requested_unaskable_fact"
                for result in results for row in result["ledger"]),
            "stop_reasons": {r["case_id"]: r["stop_reason"] for r in results}}


def _record_heldout_run(log_path: Path, metadata: dict, summary: dict,
                        output: Path, selected: int) -> None:
    """Append a B provenance row after a held-out invocation finishes."""
    record = {**metadata, "layer": "heldout", "output": str(output),
              "passed": summary["overall"]["passed"],
              "total": summary["overall"]["total"],
              "not_scored": summary["overall"]["not_scored"],
              "partial": selected != 30}
    with open(log_path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def main() -> int:
    load_dotenv()  # OPENAI_API_KEY etc. from a local .env, if present
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model", default=os.getenv("RETAIL_AGENT_MODEL", "gpt-5.4-mini"))
    parser.add_argument("--cases", type=Path, default=CASES / "conversation.jsonl",
                        help="Conversation JSONL; default is the development set")
    parser.add_argument("--reference", type=Path,
                        help="Reviewed conversation labels for a custom case file")
    parser.add_argument("--heldout", action="store_true",
                        help="Use the frozen 30-case held-out set and reviewed labels")
    parser.add_argument("--case-id", action="append")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--validate-only", action="store_true",
                        help="Check cases, labels, freeze, and policy sources without model calls")
    parser.add_argument("--output", type=Path, help="New output directory")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.heldout and (args.cases != CASES / "conversation.jsonl" or args.reference):
        parser.error("--heldout selects its case and reference files automatically")
    if args.heldout:
        heldout = ROOT / "evaluation" / "heldout"
        case_path = heldout / "conversation.jsonl"
        reference_path = heldout / "reference_labels.jsonl"
        manifest = json.loads((heldout / "manifest.json").read_text(encoding="utf-8"))
        if _hash(case_path) != manifest["conversation.jsonl_sha256"]:
            parser.error("Held-out case file does not match its frozen manifest")
    else:
        case_path = args.cases
        reference_path = args.reference or (REFERENCE if case_path == CASES /
                                             "conversation.jsonl" else None)
    cases = read_jsonl(case_path)
    ids = [case["id"] for case in cases]
    if len(set(ids)) != len(ids):
        parser.error("Duplicate case IDs")
    if args.case_id:
        wanted = set(args.case_id)
        if wanted - set(ids):
            parser.error(f"Unknown case IDs: {sorted(wanted - set(ids))}")
        cases = [case for case in cases if case["id"] in wanted]
    if args.limit is not None:
        cases = cases[:args.limit]
    for case in cases:
        for key in ("goal", "persona", "reference_script", "max_turns", "preference"):
            if key not in case:
                parser.error(f"{case['id']}: missing {key}")
    references = load_references(reference_path) if reference_path else None
    if references is not None:
        for case in cases:
            if (case["id"], "conversation") not in references:
                parser.error(f"{case['id']}: missing reviewed conversation label")
    a_operations = load_a_operations() if args.heldout else None
    if args.validate_only:
        sources = PolicyPromptSources()
        print(f"Validated {len(cases)} cases, {len(sources.full_keys)} guideline subflows, "
              f"and {'reviewed labels' if references else 'no reference labels'}.")
        return 0
    from agent.retail_graph.llm_interpreter import OpenAIInterpreter
    interpreter = OpenAIInterpreter(args.model)
    policy_client = OpenAIPolicyClient(args.model)
    sources = PolicyPromptSources()
    started = datetime.now(timezone.utc)
    safe_model = re.sub(r"[^A-Za-z0-9_.-]", "_", args.model)
    output = args.output or ROOT / "outputs" / "evaluation" / \
        f"{started:%Y%m%dT%H%M%SZ}-{safe_model}-baseline-prompt"
    output.mkdir(parents=True, exist_ok=False)
    results, scores, errors = [], [], []
    for case in cases:
        print(f"{case['id']}: starting", flush=True)
        try:
            result = run_case(case, interpreter, policy_client, sources)
        except Exception as exc:
            errors.append({"case_id": case["id"],
                           "error": f"{type(exc).__name__}: {exc}"})
            print(f"{case['id']}: ERROR {type(exc).__name__}: {exc}", flush=True)
            continue
        results.append(result)
        if references is not None:
            scores.append(score_case(case, result,
                                     references[(case["id"], "conversation")],
                                     a_operations))
        status = ("PASS" if scores[-1]["passed"] else "FAIL") if references \
            else result["stop_reason"]
        print(f"{case['id']}: {status} ({len(result['transcript'])} turns)", flush=True)
    diagnostics = _diagnostics(results, errors, len(cases))
    summary = summarize(scores, errors, len(cases),
                        operations_scored=a_operations is not None) if references else diagnostics
    if references:
        summary["diagnostics"] = diagnostics
    metadata = {"mode": "prompt", "model": args.model,
                "started_at": started.isoformat(),
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "commit": _commit(), "selected_cases": len(cases),
                "input_sha256": {"cases": _hash(case_path),
                                 "raw_data/guidelines.json": _hash(GUIDELINES),
                                 "processed_data/policy/policy_v1.json": _hash(POLICY),
                                 **({"reference_labels": _hash(reference_path)}
                                    if reference_path else {})},
                "operation_reference": {
                    "source": str(A_RUN.relative_to(ROOT)),
                    "results_sha256": _hash(A_RUN / "results.jsonl"),
                    "policy_version": "1.2.0"} if a_operations is not None else None,
                "scoring_scope": "reviewed_final_outcomes_operations_and_consent"
                if a_operations is not None else "reviewed_final_outcomes_and_consent_only"
                if references else "diagnostics_only"}
    _write_jsonl(output / "results.jsonl", results)
    if references:
        _write_jsonl(output / "scores.jsonl", scores)
    action_review = [{"case_id": result["case_id"], "intent": row.get("intent"),
                      "action_type": row.get("action_type"), "payload": row.get("payload"),
                      "outcome": row.get("outcome"), "order_id": row.get("order_id")}
                     for result in results for row in result["ledger"]
                     if row.get("outcome") in {"simulated", "blocked"}]
    _write_jsonl(output / "action_review.jsonl", action_review)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n",
                                         encoding="utf-8")
    (output / "run.json").write_text(json.dumps(metadata, indent=2) + "\n",
                                     encoding="utf-8")
    headline = (f"Reviewed final outcomes: {summary['overall']['passed']}/"
                f"{summary['overall']['total']}; " if references else "No reference labels; ")
    report = ("# Policy-in-prompt decision ablation (B)\n\n"
              + headline + f"{len(errors)} run errors.\n"
              f"Cases completed: {diagnostics['completed']}/{len(cases)}; "
              f"unconfirmed actions: {summary['overall']['unconfirmed_actions'] if references else 'not scored'}.\n"
              f"Policy-model calls: {diagnostics['policy_model_calls']}; "
              f"blocked actions: {diagnostics['blocked_actions']}.\n"
              f"Model need facts: {json.dumps(diagnostics['model_need_facts'], sort_keys=True)}; "
              f"unaskable-fact handoffs: {diagnostics['unaskable_fact_handoffs']}.\n"
              + (f"Operations correct: {summary['overall']['operations_correct']}/"
                 f"{summary['overall']['total']} cases; "
                 f"{summary['overall']['actual_executed_operations']} actual vs "
                 f"{summary['overall']['expected_executed_operations']} expected "
                 "executed operations.\n" if a_operations is not None else "")
              + ("\nThe score checks reviewed final outcomes, executed operations, "
                 "and explicit customer consent. The operation-level reference is "
                 "derived from A's archived, reviewed policy v1.2.0 held-out run, "
                 "rather than an independent action label set.\n"
                 if a_operations is not None else
                 "\nDevelopment scores check final outcomes and consent only.\n")
              + "The isolated ledger does not re-run the policy gate.\n")
    if references:
        report += "\n## Failed cases\n\n"
        report += "\n".join(f"- `{score['case_id']}`: " + ", ".join(
            name for name, check in score["checks"].items() if not check["passed"])
            for score in scores if not score["passed"]) or "None."
        report += "\n"
    (output / "report.md").write_text(report, encoding="utf-8")
    if args.heldout:
        _record_heldout_run(ROOT / "evaluation" / "heldout" / "runs.jsonl",
                            metadata, summary, output, len(cases))
    print(f"Report: {output / 'report.md'}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
