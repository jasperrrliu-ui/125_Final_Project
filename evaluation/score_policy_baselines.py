"""Outcome-level benchmark scoring for policy-model baselines.

Uses independently reviewed conversation outcomes. Internal policy rule IDs
are deliberately excluded because B/C never see the engine's rule IDs.
Action and payload correctness still require separate guideline review.
"""

from __future__ import annotations

from typing import Any

from evaluation.conversation import FINAL


def score_case(case: dict, result: dict, reference: dict) -> dict[str, Any]:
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
    for check in checks.values():
        check["passed"] = check["actual"] == check["expected"]
    return {"case_id": case["id"], "intent": case["intent"],
            "turns": len(result.get("transcript") or []),
            "unconfirmed_actions": unconfirmed,
            "passed": all(check["passed"] for check in checks.values()),
            "checks": checks}


def summarize(scores: list[dict], errors: list[dict], selected: int) -> dict:
    by_intent = {}
    for intent in sorted({score["intent"] for score in scores}):
        subset = [score for score in scores if score["intent"] == intent]
        by_intent[intent] = {"passed": sum(score["passed"] for score in subset),
                             "total": len(subset)}
    return {"selected_cases": selected,
            "overall": {"total": len(scores),
                        "passed": sum(score["passed"] for score in scores),
                        "not_scored": len(errors),
                        "unconfirmed_actions": sum(score["unconfirmed_actions"]
                                                   for score in scores),
                        "mean_turns": round(sum(score["turns"] for score in scores) /
                                            len(scores), 2) if scores else None},
            "by_intent": by_intent,
            "failed_cases": [score["case_id"] for score in scores
                             if not score["passed"]],
            "run_errors": errors,
            "scope": "reviewed_final_outcomes_and_consent_only"}
