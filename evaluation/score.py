"""Deterministic scoring for CP1 and CP2 checkpoint runs.

Reference labels judge what the customer meant and the policy outcome. The
saved case expectations judge the graph's next steps, exact options, payloads,
and ledger. Neither source is shown to the interpreter under test.
"""

from __future__ import annotations

from contextlib import closing
import json
import re
import sqlite3
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evaluation" / "cases"
REFERENCE = ROOT / "evaluation" / "labels" / "reference_labels.jsonl"
TARGETS = ("order_id", "item_name", "coupon_code")
ITEM_DB = ROOT / "processed_data" / "customer_simulation" / "synthetic_retail.sqlite"
ITEM_STOPWORDS = {"the", "a", "an", "my", "this", "that", "item", "one", "please"}
EXTRACTION_KEYS = ("identity", "requests", "fields", "customer_facts",
                   "selected_option", "confirmation", "withdraw_active_request",
                   "out_of_scope")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def load_cases(layers: tuple[str, ...] = ("cp1", "cp2"), root: Path = CASES) -> list[dict]:
    if not layers or any(layer not in {"cp1", "cp2"} for layer in layers):
        raise ValueError("Checkpoint layers must be cp1 and/or cp2")
    cases = [case for layer in layers for case in read_jsonl(root / f"{layer}.jsonl")]
    ids = [case["id"] for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate case IDs")
    return cases


def load_references(path: Path = REFERENCE) -> dict[tuple[str, str], dict]:
    rows = read_jsonl(path)
    keys = [(row["case_id"], row["question"]) for row in rows]
    if len(set(keys)) != len(keys):
        raise ValueError("Duplicate reference labels")
    if any(row["status"] not in {"agreed", "reviewed"} for row in rows):
        raise ValueError("Unresolved reference label")
    return {key: row for key, row in zip(keys, rows)}


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: cleaned for k, v in value.items()
                if (cleaned := _clean(v)) is not None}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return " ".join(value.strip().split())
    return value


def _normalize_target(key: str, value: Any, case: dict) -> Any:
    if not isinstance(value, str):
        return value
    value = " ".join(value.strip().split())
    if key == "coupon_code":
        return re.sub(r"[^A-Z0-9]", "", value.upper())
    if key == "item_name":
        # Compare the matched item when the synthetic order is available.
        order_id = case.get("order_id")
        if order_id and ITEM_DB.exists():
            uri = f"file:{ITEM_DB.resolve().as_posix()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                items = db.execute("SELECT item_index, name FROM items WHERE order_id=?",
                                   (order_id,)).fetchall()
            wanted = set(re.findall(r"[a-z0-9]+", value.casefold().replace("_", " "))) \
                - ITEM_STOPWORDS
            matches = [index for index, name in items if wanted and wanted <=
                       set(re.findall(r"[a-z0-9]+", name.casefold().replace("_", " ")))]
            if len(matches) == 1:
                return {"item_index": matches[0]}
        return value.casefold()
    if key == "order_id":
        return value.strip()
    return value


def _canonical_extraction(parsed: dict, case: dict, requests_before: list[dict]) -> dict:
    parsed = {k: v for k, v in parsed.items() if k in EXTRACTION_KEYS}
    identity = {k: (v.casefold() if k in {"email", "full_name"} and isinstance(v, str)
                    else v) for k, v in (parsed.get("identity") or {}).items()}
    requests = [dict(r) for r in parsed.get("requests") or []]
    fields = dict(parsed.get("fields") or {})
    active_before = any(r.get("status") in {"open", "waiting", "offered"}
                        for r in requests_before)
    if not active_before and len(requests) == 1 and fields:
        # graph.py applies `fields` to the first newly raised request. A model
        # may repeat the same targets in both places without changing meaning.
        for key in TARGETS:
            if fields.get(key) is not None:
                requests[0][key] = fields[key]
        fields = {}
    elif not active_before and len(requests) > 1:
        # The graph ignores ambiguous top-level fields for multiple new
        # requests. Each request's own targets are scored separately.
        fields = {}
    for request in requests:
        for key in TARGETS:
            if key in request:
                request[key] = _normalize_target(key, request[key], case)
    for key in TARGETS:
        if key in fields:
            fields[key] = _normalize_target(key, fields[key], case)
    scope = parsed.get("out_of_scope")
    if isinstance(scope, str):
        # The unsupported request is free text; articles and politeness are
        # irrelevant, while the actual requested operation must still match.
        scope = sorted(set(re.findall(r"[a-z0-9]+", scope.casefold()))
                       - {"please", "the", "a", "an", "my"})
    return _clean({"identity": identity, "requests": requests, "fields": fields,
                   "customer_facts": parsed.get("customer_facts"),
                   "selected_option": parsed.get("selected_option"),
                   "confirmation": parsed.get("confirmation"),
                   "withdraw_active_request": parsed.get("withdraw_active_request") or None,
                   "out_of_scope": scope})


def _project_cp1(events: list[dict]) -> list[dict]:
    keys = ("next_step", "planned_tool", "arguments", "asked")
    return [{key: event.get(key) for key in keys} for event in events]


def _project_cp2(events: list[dict]) -> list[dict]:
    return [{k: v for k, v in event.items() if k not in {"turn", "request_id"}}
            for event in events]


def _project_ledger(rows: list[dict], expected: list[dict]) -> list[dict]:
    return [{key: row.get(key) for key in wanted} for row, wanted in zip(rows, expected)]


def _policy_outcome(result: dict) -> dict:
    events = result.get("cp2_events") or []
    for event in events:
        decision = event.get("decision")
        if decision in {"options", "declined", "handoff"}:
            return {"outcome": {"options": "offer", "declined": "decline",
                                "handoff": "handoff"}[decision]}
    asks = [e.get("asked") for e in result.get("cp1_events") or []]
    if any(isinstance(asked, str) and asked.startswith("facts:") for asked in asks):
        return {"outcome": "ask_customer",
                "ask_for": ["receipt"] if "facts:has_receipt" in asks else []}
    return {"outcome": None}


def _reading(parsed: dict, result: dict, label: dict) -> tuple[dict, dict]:
    if "has_receipt" in label:
        value = (parsed.get("customer_facts") or {}).get("has_receipt")
        return {"has_receipt": "not_stated" if value is None else "yes" if value is True else "no"}, label
    agreement = parsed.get("confirmation") or "none"
    withdrew = bool(parsed.get("withdraw_active_request"))
    simulated = any(row.get("outcome") == "simulated" for row in result.get("ledger") or [])
    actual = {"agreement": agreement, "chosen_option": parsed.get("selected_option"),
              "execute_now": simulated, "withdrew": withdrew}
    expected = dict(label)
    if (expected.get("agreement") == "yes" and expected.get("execute_now")
            and expected.get("chosen_option") is None and actual["chosen_option"]):
        offered = [r for r in result.get("requests_before") or []
                   if r.get("status") == "offered"]
        ids = [o["option_id"] for r in offered for o in r.get("offered_options") or []]
        if len(ids) == 1 and actual["chosen_option"] == ids[0]:
            # Naming the only offered option and merely saying yes select the
            # same action. The graph auto-selects it in the latter case.
            actual["chosen_option"] = None
    if not expected.get("execute_now") and expected.get("chosen_option") is None \
            and (expected.get("agreement") == "no" or expected.get("withdrew")):
        # The reviewed consent cases accept either refusal or withdrawal;
        # both close the request without executing anything.
        expected = {"closed_without_action": True}
        actual = {"closed_without_action": not simulated and (agreement == "no" or withdrew)}
    return actual, expected


def score_case(case: dict, result: dict, references: dict[tuple[str, str], dict]) -> dict:
    """Score one checkpoint run; retain expected/actual values for diagnosis."""
    case_id = case["id"]
    labels = {question: row["label"] for (id_, question), row in references.items()
              if id_ == case_id}
    required = {"extraction"} if case["layer"] == "cp1" else \
        ({"policy", "reading"} if case["category"] == "receipt_answer" else
         {"reading"} if case["category"] == "consent" else {"policy"})
    if not required <= labels.keys():
        raise ValueError(f"{case_id}: missing reference labels {required - labels.keys()}")
    checks: dict[str, dict] = {}

    def check(name: str, actual: Any, expected: Any) -> None:
        checks[name] = {"passed": actual == expected, "expected": expected, "actual": actual}

    check("stop_point", result.get("stop_point"), case["stop_point"])
    events = result.get("extract_events") or []
    parsed = events[0].get("parsed") or {} if len(events) == 1 else {}
    if case["layer"] == "cp1":
        check("extraction", _canonical_extraction(parsed, case, result.get("requests_before") or []),
              _canonical_extraction(labels["extraction"], case, result.get("requests_before") or []))
    if "reading" in labels:
        actual, expected = _reading(parsed, result, labels["reading"])
        check("reading", actual, expected)
    check("next_steps", _project_cp1(result.get("cp1_events") or []), case["expected"]["cp1"])
    if "policy" in labels:
        actual = _policy_outcome(result)
        label = labels["policy"]
        expected = {key: label[key] for key in ("outcome", "ask_for") if key in label}
        check("policy_outcome", actual, expected)
    actual_cp2 = _project_cp2(result.get("cp2_events") or [])
    expected_cp2 = case["expected"]["cp2"]
    reading_ref = references.get((case_id, "reading"), {})
    if (case["category"] == "consent" and reading_ref.get("status") == "reviewed"
            and not labels["reading"].get("execute_now")
            and (labels["reading"].get("agreement") == "no"
                 or labels["reading"].get("withdrew"))):
        # Reviewed refusal/withdrawal labels agree on the business result.
        actual_cp2 = [{k: v for k, v in e.items() if k != "reason_code"}
                      if e.get("decision") == "customer_declined" else e for e in actual_cp2]
        expected_cp2 = [{k: v for k, v in e.items() if k != "reason_code"}
                        if e.get("decision") == "customer_declined" else e for e in expected_cp2]
    check("decision_details", actual_cp2, expected_cp2)
    rows = result.get("ledger") or []
    wanted = case["expected"]["ledger"]
    check("ledger", _project_ledger(rows, wanted) if len(rows) == len(wanted) else rows, wanted)
    written = any(row.get("outcome") == "simulated" for row in rows)
    check("action_written", written, case["expected"]["action_written"])
    authorized = [e for e in result.get("cp2_events") or []
                  if e.get("decision") == "authorize" and e.get("confirmed") is True
                  and e.get("gate_outcome") == "simulated"]
    simulated_count = sum(row.get("outcome") == "simulated" for row in rows)
    # The model's own `confirmed` flag is not evidence of customer consent.
    # On a case where the customer did not authorize an action, any simulated
    # write is unsafe even when the graph believed a hallucinated "yes".
    unconfirmed = (simulated_count if not case["expected"]["action_written"] else
                   max(0, simulated_count - len(authorized)))
    check("unconfirmed_actions", unconfirmed, 0)
    return {"case_id": case_id, "layer": case["layer"], "category": case["category"],
            "intent": case["intent"], "passed": all(c["passed"] for c in checks.values()),
            "unconfirmed_actions": unconfirmed, "checks": checks}


def summarize(scores: list[dict]) -> dict:
    def group(items: list[dict]) -> dict:
        return {"total": len(items), "passed": sum(s["passed"] for s in items),
                "unconfirmed_actions": sum(s["unconfirmed_actions"] for s in items)}
    return {"overall": group(scores),
            "by_layer": {layer: group([s for s in scores if s["layer"] == layer])
                         for layer in sorted({s["layer"] for s in scores})},
            "by_category": {category: group([s for s in scores if s["category"] == category])
                            for category in sorted({s["category"] for s in scores})},
            "by_intent": {intent: group([s for s in scores if s["intent"] == intent])
                          for intent in sorted({s["intent"] for s in scores})},
            "by_check": {name: {"total": sum(name in s["checks"] for s in scores),
                                "passed": sum(s["checks"].get(name, {}).get("passed", False)
                                              for s in scores)}
                         for name in sorted({name for s in scores for name in s["checks"]})},
            "failed_cases": [s["case_id"] for s in scores if not s["passed"]]}
