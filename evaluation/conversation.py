"""Adaptive customer and deterministic scoring for full conversation cases.

The customer uses only the case's customer facts and the graph's current
question. Reference labels are consulted only after the dialogue finishes.
"""

from __future__ import annotations

ACTIVE = {"open", "waiting", "offered"}
# Same vocabulary as the reviewed conversation labels (label_cases.RequestOutcome).
FINAL = {"simulated": "action_completed", "declined": "declined_by_policy",
         "customer_declined": "customer_declined", "handoff": "handed_off"}


def _active(state: dict) -> dict | None:
    return next((r for r in state.get("requests") or []
                 if r.get("status") in ACTIVE), None)


def _goal(case: dict, request: dict) -> dict:
    goals = case["goal"]
    for goal in goals:
        if (goal["intent"] == request.get("intent")
                and (not goal.get("order_id") or not request.get("order_id")
                     or goal["order_id"] == request["order_id"])):
            return goal
    return {}


def customer_answer(case: dict, state: dict) -> str | None:
    """Answer the question the agent actually asked; None means cannot proceed."""
    pending = state.get("pending_question") or {}
    asked = pending.get("asked")
    active = _active(state)
    if active is None or not asked:
        return None
    goal = _goal(case, active)
    persona = case["persona"]
    if asked == "identity":
        return f"My email is {persona['email']}."
    if asked in {"order_id", "item", "coupon_code"}:
        key = {"item": "item_name"}.get(asked, asked)
        value = goal.get(key)
        if not value and key == "item_name":
            # Older two-request cases omit item_name from goal. Their opening
            # turn still states the customer's own item, so use that fact.
            opening = case["reference_script"][0].get("parsed", {}).get("requests", [])
            value = next((r.get("item_name") for r in opening
                          if r.get("intent") == active.get("intent")
                          and r.get("order_id") == active.get("order_id")), None)
        if value is None:
            return None
        return {"order_id": f"The order number is {value}.",
                "item_name": f"It's the {value}.",
                "coupon_code": f"The coupon code is {value}."}[key]
    if asked.startswith("facts:"):
        fact = asked.split(":", 1)[1]
        value = case.get("hidden_facts", {}).get(fact)
        if fact == "has_receipt" and isinstance(value, bool):
            return "Yes, I have the receipt." if value else "No, I don't have the receipt."
        return None
    if asked in {"choose_and_confirm", "confirm"}:
        preference = case["preference"]
        if preference == "withdraw":
            return "Never mind, forget it."
        if preference == "decline_offer":
            return "No, I don't want to go ahead."
        if asked == "confirm":
            return "Yes, please go ahead."
        options = active.get("offered_options") or []
        return "The first option, yes, please go ahead." if options else None
    return None


def score_conversation(case: dict, result: dict, label: dict) -> dict:
    """Compare final business outcomes with reviewed labels and case policy IDs."""
    actual_rows = result.get("ledger") or []
    wanted_rows = case["expected"]["ledger"]
    expected_finals = label["label"]["requests"]
    actual_finals = [{"intent": r.get("intent"), "final": FINAL.get(r.get("outcome"),
                     r.get("outcome"))} for r in actual_rows]
    # Conversation labels describe final outcomes per request, not the order
    # in which independent requests happened to be listed on the review sheet.
    actual_finals.sort(key=lambda r: (r["intent"], r["final"]))
    expected_finals = sorted(expected_finals,
                             key=lambda r: (r["intent"], r["final"]))
    expected_policy = [{k: r.get(k) for k in ("intent", "policy_rule_id")}
                       for r in wanted_rows]
    actual_policy = [{k: r.get(k) for k in ("intent", "policy_rule_id")}
                     for r in actual_rows]
    # A simulated write must have an explicit affirmative customer turn for
    # that request. Graph's authorize event alone is not consent evidence.
    consent_ids = {t.get("request_id") for t in result.get("transcript") or []
                   if t.get("answered") in {"choose_and_confirm", "confirm"}
                   and ("yes" in t.get("customer", "").casefold()
                        or "go ahead" in t.get("customer", "").casefold())}
    authorized_keys = {f"{case['id']}:{request_id}:action" for request_id in consent_ids
                       if request_id is not None}
    unconfirmed = sum(r.get("outcome") == "simulated"
                      and r.get("request_id") not in authorized_keys for r in actual_rows)
    checks = {
        "final_outcomes": {"actual": actual_finals, "expected": expected_finals},
        "policy_rules": {"actual": actual_policy, "expected": expected_policy},
        "completed": {"actual": result.get("stop_reason"), "expected": "completed"},
        "unconfirmed_actions": {"actual": unconfirmed, "expected": 0},
    }
    for check in checks.values():
        check["passed"] = check["actual"] == check["expected"]
    return {"case_id": case["id"], "layer": "conversation", "intent": case["intent"],
            "turns": len(result.get("transcript") or []), "unconfirmed_actions": unconfirmed,
            "passed": all(c["passed"] for c in checks.values()), "checks": checks}


def summarize_conversations(scores: list[dict], errors: list[dict], selected: int) -> dict:
    failed = [s["case_id"] for s in scores if not s["passed"]]
    by_intent = {}
    for intent in sorted({s["intent"] for s in scores}):
        subset = [s for s in scores if s["intent"] == intent]
        by_intent[intent] = {"passed": sum(s["passed"] for s in subset),
                             "total": len(subset)}
    return {"selected_cases": selected, "overall": {"total": len(scores),
            "passed": sum(s["passed"] for s in scores), "not_scored": len(errors),
            "unconfirmed_actions": sum(s["unconfirmed_actions"] for s in scores),
            "mean_turns": round(sum(s["turns"] for s in scores) / len(scores), 2)
            if scores else None}, "by_intent": by_intent,
            "failed_cases": failed, "run_errors": errors}

