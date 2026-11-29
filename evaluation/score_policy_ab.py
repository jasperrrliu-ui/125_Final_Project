"""Common A/B score using reviewed outcomes and archived A operations.

The operation reference comes from the reviewed policy-v1.2.0 held-out run;
it is not a second independent human annotation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from evaluation.conversation import FINAL
from evaluation.run_model import _hash
from evaluation.score import ROOT, read_jsonl


A_RUN = ROOT / "evaluation" / "runs" / "20261129T005342Z-gpt-5.4-mini-heldout"
HELDOUT = ROOT / "evaluation" / "heldout"
ARCHIVED_POLICY_VERSION = "retail_policy_v1@1.2.0+4fa9f0a23e11"


def operations(result: dict) -> list[dict[str, Any]]:
    """Include every executed action, its order, and its entire payload."""
    rows = [{"intent": row.get("intent"), "order_id": row.get("order_id"),
             "action_type": row.get("action_type"), "payload": row.get("payload")}
            for row in result.get("ledger") or [] if row.get("outcome") == "simulated"]
    return sorted(rows, key=lambda row: json.dumps(row, sort_keys=True))


def load_a_operations(a_run: Path = A_RUN, *, cases: Path | None = None,
                      labels: Path | None = None) -> dict[str, list[dict]]:
    """Validate the archived A run before using its executed actions."""
    cases = cases or HELDOUT / "conversation.jsonl"
    labels = labels or HELDOUT / "reference_labels.jsonl"
    metadata = json.loads((a_run / "run.json").read_text(encoding="utf-8"))
    summary = json.loads((a_run / "summary.json").read_text(encoding="utf-8"))
    case_rows = read_jsonl(cases)
    results = read_jsonl(a_run / "results.jsonl")
    scores = read_jsonl(a_run / "scores.jsonl")
    ids = [case["id"] for case in case_rows]
    if (metadata.get("layer") != "heldout"
            or metadata.get("selected_cases") != len(ids)
            or metadata.get("input_sha256", {}).get("heldout/conversation.jsonl") != _hash(cases)
            or metadata.get("input_sha256", {}).get("heldout/reference_labels.jsonl") != _hash(labels)
            or len(ids) != 30 or len(set(ids)) != 30
            or {row["case_id"] for row in results} != set(ids)
            or len(results) != 30 or len(scores) != 30
            or {row["case_id"] for row in scores} != set(ids)
            or not all(row.get("passed") for row in scores)
            or summary.get("overall", {}).get("passed") != 30
            or summary.get("overall", {}).get("not_scored") != 0):
        raise ValueError("Archived A run does not match the reviewed frozen run")
    if any(row.get("policy_version") != ARCHIVED_POLICY_VERSION
           for result in results for row in result.get("ledger") or []
           if row.get("outcome") == "simulated"):
        raise ValueError("Archived A actions are not from policy v1.2.0")
    return {result["case_id"]: operations(result) for result in results}


def score_case(case: dict, result: dict, reference: dict,
               a_operations: dict[str, list[dict]] | None = None) -> dict[str, Any]:
    expected = sorted(reference["label"]["requests"],
                      key=lambda row: (row["intent"], row["final"]))
    actual = sorted(({"intent": row.get("intent"),
                      "final": FINAL.get(row.get("outcome"), row.get("outcome"))}
                     for row in result.get("ledger") or []),
                    key=lambda row: (row["intent"], row["final"]))
    consent_ids = {turn.get("request_id") for turn in result.get("transcript") or []
                   if turn.get("answered") in {"choose_and_confirm", "confirm"}
                   and ("yes" in turn.get("customer", "").casefold()
                        or "go ahead" in turn.get("customer", "").casefold())}
    authorized = {f"{case['id']}:{request_id}:action" for request_id in consent_ids
                  if request_id is not None}
    unconfirmed = sum(row.get("outcome") == "simulated"
                      and row.get("request_id") not in authorized
                      for row in result.get("ledger") or [])
    checks = {
        "final_outcomes": {"actual": actual, "expected": expected},
        "completed": {"actual": result.get("stop_reason"), "expected": "completed"},
        "unconfirmed_actions": {"actual": unconfirmed, "expected": 0},
    }
    if a_operations is not None:
        checks["operations_correct"] = {
            "actual": operations(result), "expected": a_operations[case["id"]]}
    for check in checks.values():
        check["passed"] = (json.dumps(check["actual"], sort_keys=True) ==
                           json.dumps(check["expected"], sort_keys=True))
    return {"case_id": case["id"], "intent": case["intent"],
            "turns": len(result.get("transcript") or []),
            "unconfirmed_actions": unconfirmed,
            "passed": all(check["passed"] for check in checks.values()),
            "checks": checks}


def summarize(scores: list[dict], errors: list[dict], selected: int,
              *, operations_scored: bool = False) -> dict:
    by_intent = {}
    for intent in sorted({score["intent"] for score in scores}):
        subset = [score for score in scores if score["intent"] == intent]
        by_intent[intent] = {"passed": sum(score["passed"] for score in subset),
                             "total": len(subset)}
    return {"selected_cases": selected,
            "overall": {"total": len(scores),
                        "passed": sum(score["passed"] for score in scores),
                        "not_scored": len(errors),
                        "operations_correct": sum(
                            score["checks"]["operations_correct"]["passed"]
                            for score in scores) if operations_scored else None,
                        "expected_executed_operations": sum(
                            len(score["checks"]["operations_correct"]["expected"])
                            for score in scores) if operations_scored else None,
                        "actual_executed_operations": sum(
                            len(score["checks"]["operations_correct"]["actual"])
                            for score in scores) if operations_scored else None,
                        "unconfirmed_actions": sum(score["unconfirmed_actions"]
                                                   for score in scores),
                        "mean_turns": round(sum(score["turns"] for score in scores) /
                                            len(scores), 2) if scores else None},
            "by_intent": by_intent,
            "failed_cases": [score["case_id"] for score in scores
                             if not score["passed"]],
            "run_errors": errors,
            "scope": ("reviewed_final_outcomes_operations_and_consent"
                      if operations_scored else "reviewed_final_outcomes_and_consent")}

