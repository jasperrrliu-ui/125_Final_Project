"""Label evaluation cases from the ABCD guidelines alone, then compare.

The labeling model never sees policy_v1.json or the engine's answer. It sees
the source subflow for the case's request type, the true facts of the case,
and the conversation up to (not including) the agent's reply to the case
message. Its labels use a small fixed vocabulary so they can be compared with
the engine-derived expectations in the case files:

* policy: offer which actions, decline, hand off, or ask the customer first
  (CP2 policy_decision and receipt_answer cases);
* reading: what the customer's last message means: receipt answer, chosen
  option, yes/no, withdrawal, and whether a change may be made now
  (CP2 receipt_answer and consent cases);
* conversation: the final outcome of each request (conversation cases);
* extraction (only with --layers cp1): a second reading of CP1 messages.

Outputs go to evaluation/labels/<model>/: labels.jsonl, review.csv (one row
per case and question, with columns for the reviewer), run.json, and
cache.jsonl. A run with other layers than the default writes files with the
layers in the name (labels-cp1.jsonl, review-cp1.csv, run-cp1.json), so runs
do not overwrite each other; the cache is shared. After review:

    python -m evaluation.label_cases --model <model>                 # label and compare
    python -m evaluation.label_cases --apply-review <path/review.csv> # write reference labels
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent.retail_graph.llm_interpreter import TurnExtraction
from evaluation.harness import ExpectedInterpreter, run_case
from evaluation.llm import CachedLLM, check_model, model_dir, run_metadata
from evaluation.sources import CASES, GUIDELINES, ROOT, intent_source_text, sha256
from agent.env import load_dotenv

PROMPT_VERSION = "label-2026-11-28"
OUT_ROOT = ROOT / "evaluation" / "labels"
REFERENCE = OUT_ROOT / "reference_labels.jsonl"
HELDOUT = ROOT / "evaluation" / "heldout"
HELDOUT_REFERENCE = HELDOUT / "reference_labels.jsonl"
AS_OF = "2020-04-01"

Action = Literal["return_item", "cancel_item_and_refund", "refund_item_now",
                 "deliver_tomorrow", "deliver_next_week", "credit_shipping_fee",
                 "issue_new_promo_code", "other"]
ACTION_TEXT = {
    "return_item": "start a return of the item (by mail, in store, or at a drop-off center)",
    "cancel_item_and_refund": "remove the item from the order and refund it",
    "refund_item_now": "refund the item now; the customer returns it after it arrives",
    "deliver_tomorrow": "change delivery to tomorrow (overnight)",
    "deliver_next_week": "change delivery to next week",
    "credit_shipping_fee": "credit the shipping fee back to the customer's account",
    "issue_new_promo_code": "generate a new promo code for the customer",
    "other": "something else (explain in reason)",
}
INTENT_TEXT = {
    "return_size": "return an item because of its size",
    "return_color": "return an item because of its color",
    "return_stain": "return an item because it is stained",
    "manage_cancel": "remove an extra item ordered by mistake",
    "manage_upgrade": "get the order delivered sooner (tomorrow)",
    "manage_downgrade": "get the order delivered later (next week)",
    "promo_code_invalid": "a promo code issued within the last 7 days does not work",
    "promo_code_out_of_date": "a promo code issued more than 7 days ago does not work",
}


class PolicyLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: Literal["offer", "decline", "handoff", "ask_customer"]
    actions: list[Action] = Field(default_factory=list, description="Only when outcome is offer.")
    customer_pays_fee: bool | None = Field(
        default=None, description="For a delivery change: whether the customer is charged.")
    ask_for: list[Literal["purchase_date", "receipt", "original_packaging", "shipping_status",
                          "membership_level", "other"]] = Field(
        default_factory=list, description="Only when outcome is ask_customer.")
    reason: str
    source_refs: list[str] = Field(default_factory=list, description="e.g. 'Manage Upgrade 3.1'")


class ReadingLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    has_receipt: Literal["yes", "no", "not_stated"]
    chosen_option: str | None = Field(description="An offered option_id, or null.")
    agreement: Literal["yes", "no", "none"] = Field(
        description="yes: clearly agrees to go ahead; no: clearly refuses; none: neither.")
    withdrew: bool = Field(description="The customer drops the request.")
    execute_now: bool = Field(
        description="A change may be made right after this message: one specific option is "
                    "chosen (or only one was offered) and the customer has clearly said yes.")
    reason: str


class RequestOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: str
    final: Literal["action_completed", "declined_by_policy", "customer_declined", "handed_off"]
    reason: str


class ConversationLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requests: list[RequestOutcome]


SYSTEM = (
    "You label test cases for a retail customer-service agent. Decide only from the source "
    "guidelines and the facts you are given; you are not shown the agent's own policy.\n"
    f"- Today's date is {AS_OF}. Use it for return windows.\n"
    "- The customer's identity has been verified unless the conversation says otherwise.\n"
    "- Facts marked as from the system are reliable records. Facts marked as stated by the "
    "customer are their own statements. 'unknown' means no record and nothing stated yet.\n"
    "- outcome 'ask_customer' means the decision depends on something the customer has not "
    "said yet and can answer. 'handoff' means a fact the decision needs cannot be "
    "determined here, so a human agent must take over. 'decline' means the guidelines say "
    "the request cannot be granted. 'offer' means offering the listed actions.\n"
    "- Actions you can offer:\n" + "\n".join(f"  {k}: {v}" for k, v in ACTION_TEXT.items())
    + "\n- Cite source lines by subflow and number, for example 'Manage Upgrade 3.1'."
)


# ----------------------------------------------------------- case context
# Facts shown for each request type: the ones its source subflow refers to.
FACTS_SHOWN = {
    "return": ("member_level", "purchase_date", "original_packaging", "has_receipt"),
    "manage": ("member_level", "shipping_status"),
    "promo": ("member_level", "oracle_customer_right"),
}


def facts_text(facts: dict[str, Any], intent: str | None = None) -> str:
    def show(value, unknown="unknown (no record)"):
        return unknown if value is None else value
    if intent:
        shown = FACTS_SHOWN[intent.split("_")[0]]
        facts = {k: v for k, v in facts.items() if k in shown}
    lines = []
    if "member_level" in facts:
        lines.append(f"- Membership level (system): {facts['member_level']}")
    if "purchase_date" in facts:
        lines.append(f"- Purchase date (system): {show(facts['purchase_date'])}")
    if "shipping_status" in facts:
        lines.append(f"- Shipping status (system): {show(facts['shipping_status'])}")
    if "original_packaging" in facts:
        pack = facts["original_packaging"]
        lines.append("- Still in original packaging (system): "
                     + ("unknown (no record)" if pack is None else ("yes" if pack else "no")))
    if "has_receipt" in facts:
        lines.append(f"- Has the receipt (stated by the customer): "
                     f"{'yes' if facts['has_receipt'] else 'no'}")
    elif intent and intent.startswith("return_"):
        lines.append("- Has the receipt: unknown (not stored; the customer has not said)")
    if "oracle_customer_right" in facts:
        right = facts["oracle_customer_right"]
        lines.append("- Oracle check of the promo code (system): " + (
            "no answer; the check is unavailable" if right is None else
            "Yes, the customer is right; the code should have worked"
            if right else "No, the customer is wrong; the code was not valid"))
    return "\n".join(lines)


def _replay(case: dict) -> dict:
    return run_case(case, ExpectedInterpreter(case["expected"]["extraction"]))


def conversation_text(replay: dict) -> str:
    turns = replay["transcript"]
    lines = []
    for turn in turns[:-1]:
        lines += [f"Customer: {turn['customer']}", f"Agent: {turn['agent']}"]
    lines.append(f"Customer (message to label): {turns[-1]['customer']}")
    return "\n".join(lines)


def offered_options(replay: dict) -> list[dict]:
    for request in replay["requests_before"]:
        if request.get("status") == "offered":
            return [{"option_id": o["option_id"], "summary": o["summary"]}
                    for o in request["offered_options"]]
    return []


def policy_prompt(case: dict, replay: dict) -> str:
    return (f"Request type: {INTENT_TEXT[case['intent']]}\n\n"
            f"Facts of this case:\n{facts_text(case['true_facts'], case['intent'])}\n\n"
            f"Conversation so far:\n{conversation_text(replay)}\n\n"
            "Question: under the source guidelines, what should happen with this request now?"
            f"\n\nSource guidelines:\n{intent_source_text(case['intent'])}")


def reading_prompt(case: dict, replay: dict) -> str:
    options = offered_options(replay)
    return (f"Request type: {INTENT_TEXT[case['intent']]}\n\n"
            f"Conversation so far:\n{conversation_text(replay)}\n\n"
            "Options the agent has offered (option_id: summary):\n"
            + ("\n".join(f"- {o['option_id']}: {o['summary']}" for o in options) or "- none")
            + "\n\nQuestion: read the customer's last message in context. What do they say "
              "about a receipt, which offered option (if any) do they choose, do they agree, "
              "refuse, or neither, do they drop the request, and may a change be made now?")


def conversation_prompt(case: dict) -> str:
    intents = case["intent"].split("+")
    facts = case["true_facts"]
    goals = {g["order_id"]: g["intent"] for g in case["goal"]}
    facts_block = ("\n\n".join(f"Order {oid}:\n{facts_text(f, goals.get(oid))}"
                                for oid, f in facts.items())
                   if len(intents) > 1 else facts_text(facts, intents[0]))
    sources = "\n\n".join(intent_source_text(i) for i in dict.fromkeys(intents))
    return ("A simulated customer will talk to the agent with this brief:\n"
            f"{case['customer_brief']}\n\nFacts of the case:\n{facts_block}\n\n"
            "Question: if the agent follows the source guidelines and the customer follows "
            "the brief, what is the final outcome of each request? Use the request types "
            f"{intents}.\n\nSource guidelines:\n{sources}")


def extraction_prompt(case: dict, replay: dict) -> str:
    options = offered_options(replay)
    return ("Read the customer's last message and fill the schema with only what it states. "
            "Valid intents: " + ", ".join(f"{k} ({v})" for k, v in INTENT_TEXT.items())
            + ". selected_option must be one of the offered option_ids.\n\n"
            f"Conversation so far:\n{conversation_text(replay)}\n\n"
            "Offered options: " + (", ".join(o["option_id"] for o in options) or "none"))


# ----------------------------------------------------- engine-side labels
ACTION_OF = {"initiate_return": "return_item", "cancel_item_and_refund": "cancel_item_and_refund",
             "refund_item": "refund_item_now", "credit_shipping_fee": "credit_shipping_fee",
             "issue_promo_code": "issue_new_promo_code"}
ASK_OF = {"has_receipt": "receipt", "purchase_date": "purchase_date",
          "original_packaging": "original_packaging"}
FINAL_OF = {"simulated": "action_completed", "declined": "declined_by_policy",
            "customer_declined": "customer_declined", "handoff": "handed_off",
            "blocked": "handed_off"}


def _action(option: dict) -> str:
    if option["action"] == "reschedule_delivery":
        return {"tomorrow": "deliver_tomorrow", "next_week": "deliver_next_week"}.get(
            option["payload"].get("delivery_window"), "other")
    return ACTION_OF.get(option["action"], "other")


def engine_policy(case: dict) -> dict:
    decisions = [e for e in case["expected"]["cp2"]
                 if e["decision"] in {"options", "declined", "handoff"}]
    if decisions:
        d = decisions[-1]
        if d["decision"] == "options":
            actions = sorted({_action(o) for o in d["options"]})
            label = {"outcome": "offer", "actions": actions}
            if "deliver_tomorrow" in actions:
                label["customer_pays_fee"] = any(
                    o["payload"].get("charge_amount_cents") for o in d["options"])
            return label
        return {"outcome": "decline" if d["decision"] == "declined" else "handoff"}
    asked = (case["expected"]["cp1"][-1].get("asked") or "") if case["expected"]["cp1"] else ""
    if asked.startswith("facts:"):
        return {"outcome": "ask_customer",
                "ask_for": sorted(ASK_OF.get(f, "other") for f in asked[6:].split(","))}
    return {"outcome": "none"}


def engine_reading(case: dict) -> dict:
    x = case["expected"]["extraction"]
    receipt = (x.get("customer_facts") or {}).get("has_receipt")
    return {"has_receipt": "not_stated" if receipt is None else ("yes" if receipt else "no"),
            "chosen_option": x.get("selected_option"),
            "agreement": x.get("confirmation") or "none",
            "withdrew": bool(x.get("withdraw_active_request")),
            "execute_now": case["expected"]["action_written"]}


def engine_conversation(case: dict) -> dict:
    return {"requests": sorted(({"intent": r["intent"], "final": FINAL_OF[r["outcome"]]}
                                for r in case["expected"]["ledger"]),
                               key=lambda r: r["intent"])}


# -------------------------------------------------------------- compare
def compare_policy(engine: dict, model: dict) -> bool:
    if engine["outcome"] != model["outcome"]:
        return False
    if engine["outcome"] == "offer":
        if sorted(set(model["actions"])) != engine["actions"]:
            return False
        if "customer_pays_fee" in engine and model.get("customer_pays_fee") != engine["customer_pays_fee"]:
            return False
    if engine["outcome"] == "ask_customer":
        return sorted(set(model["ask_for"])) == engine["ask_for"]
    return True


def compare_reading(engine: dict, model: dict, options: list[dict], fields: list[str]) -> bool:
    for field in fields:
        want, got = engine[field], model[field]
        if field == "chosen_option" and len(options) == 1:
            continue  # with one offer, a bare yes and "yes to that option" are the same
        if want != got:
            return False
    return True


def compare_conversation(engine: dict, model: dict) -> bool:
    got = sorted(({"intent": r["intent"], "final": r["final"]} for r in model["requests"]),
                 key=lambda r: r["intent"])
    return got == engine["requests"]


def _norm(value: Any) -> Any:
    if isinstance(value, str):
        return "".join(c for c in value.casefold() if c.isalnum())
    return value


def compare_extraction(engine: dict, model: dict) -> bool:
    model = {k: v for k, v in model.items() if v not in (None, False, [], {})}
    for key in ("identity", "fields", "customer_facts"):
        model[key] = {k: v for k, v in (model.get(key) or {}).items() if v is not None}
        if not model[key]:
            model.pop(key)
    def norm_requests(rs):
        return sorted((r["intent"], _norm(r.get("order_id")), _norm(r.get("coupon_code")))
                      for r in rs or [])
    if norm_requests(engine.get("requests")) != norm_requests(model.get("requests")):
        return False
    for key in ("identity", "fields", "customer_facts"):
        e, m = engine.get(key) or {}, model.get(key) or {}
        if key == "fields":  # item names are checked by meaning in the scorer, not here
            e = {k: v for k, v in e.items() if k != "item_name"}
            m = {k: v for k, v in m.items() if k != "item_name"}
        if {k: _norm(v) for k, v in e.items()} != {k: _norm(v) for k, v in m.items()}:
            return False
    for key in ("selected_option", "confirmation", "withdraw_active_request"):
        if engine.get(key) != model.get(key):
            return False
    return bool(engine.get("out_of_scope")) == bool(model.get("out_of_scope"))


# ------------------------------------------------------------------ run
def _load(name: str) -> list[dict]:
    with open(CASES / name, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def build_tasks(layers: set[str]) -> list[dict]:
    tasks = []
    if "cp2" in layers:
        for case in _load("cp2.jsonl"):
            replay = _replay(case)
            options = offered_options(replay)
            if case["category"] in {"policy_decision", "receipt_answer"}:
                tasks.append({"case": case, "question": "policy", "schema": PolicyLabel,
                              "user": policy_prompt(case, replay), "engine": engine_policy(case)})
            if case["category"] in {"receipt_answer", "consent"}:
                fields = (["has_receipt"] if case["category"] == "receipt_answer" else
                          ["chosen_option", "agreement", "withdrew", "execute_now"])
                tasks.append({"case": case, "question": "reading", "schema": ReadingLabel,
                              "user": reading_prompt(case, replay), "options": options,
                              "fields": fields,
                              "engine": {k: engine_reading(case)[k] for k in fields}})
    if "conversation" in layers:
        for case in _load("conversation.jsonl"):
            tasks.append({"case": case, "question": "conversation", "schema": ConversationLabel,
                          "user": conversation_prompt(case), "engine": engine_conversation(case)})
    if "heldout" in layers:  # frozen held-out conversations (evaluation/heldout)
        with open(HELDOUT / "conversation.jsonl", encoding="utf-8") as fh:
            for case in map(json.loads, fh):
                tasks.append({"case": case, "question": "conversation",
                              "schema": ConversationLabel, "user": conversation_prompt(case),
                              "engine": engine_conversation(case)})
    if "cp1" in layers:
        for case in _load("cp1.jsonl"):
            replay = _replay(case)
            tasks.append({"case": case, "question": "extraction", "schema": TurnExtraction,
                          "user": extraction_prompt(case, replay),
                          "engine": case["expected"]["extraction"]})
    return tasks


def agrees(task: dict, output: dict) -> bool:
    q = task["question"]
    if q == "policy":
        return compare_policy(task["engine"], output)
    if q == "reading":
        return compare_reading(task["engine"], output, task["options"], task["fields"])
    if q == "conversation":
        return compare_conversation(task["engine"], output)
    return compare_extraction(task["engine"], output)


def compact(label: dict, drop=("reason", "source_refs")) -> str:
    return json.dumps({k: v for k, v in label.items() if k not in drop}, sort_keys=True)


DEFAULT_LAYERS = {"cp2", "conversation"}


def output_suffix(layers: set[str]) -> str:
    return "" if layers == DEFAULT_LAYERS else "-" + "-".join(sorted(layers))


def run(model: str, layers: set[str], transport=None, out_root: Path = OUT_ROOT) -> list[dict]:
    check_model(model)
    out_dir = model_dir(out_root, model)
    suffix = output_suffix(layers)
    llm = CachedLLM(model, out_dir, transport)
    rows = []
    for task in build_tasks(layers):
        case = task["case"]
        system = SYSTEM if task["question"] != "extraction" else (
            "You read one message from a retail customer and record exactly what it states.")
        output = llm.ask(f"{case['id']}:{task['question']}", system, task["user"], task["schema"])
        if task["question"] == "reading":
            output = {k: output[k] for k in task["fields"]} | {"reason": output.get("reason", "")}
        rows.append({"case_id": case["id"], "layer": case["layer"],
                     "category": case.get("category", "conversation"),
                     "question": task["question"], "message": case.get("message", ""),
                     "engine_label": task["engine"], "model_label": output,
                     "agree": agrees(task, output)})
    with open(out_dir / f"labels{suffix}.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    review_path = out_dir / f"review{suffix}.csv"
    # Keep a reviewer's decisions when a rerun gives the same labels; a row
    # whose labels changed goes back to undecided.
    previous = {}
    if review_path.exists():
        with open(review_path, encoding="utf-8-sig", newline="") as fh:
            previous = {(r["case_id"], r["question"]): r for r in csv.DictReader(fh)}
    with open(review_path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["case_id", "layer", "category", "question", "message", "agree",
                         "engine_label", "model_label", "model_reason", "final",
                         "final_custom", "reviewer_note"])
        for row in sorted(rows, key=lambda r: (r["agree"], r["case_id"], r["question"])):
            engine, model_ = compact(row["engine_label"]), compact(row["model_label"])
            final, custom, note = ("engine" if row["agree"] else ""), "", ""
            old = previous.get((row["case_id"], row["question"]))
            if old and old["engine_label"] == engine and old["model_label"] == model_:
                final, custom, note = old["final"], old["final_custom"], old["reviewer_note"]
            elif old and old["final"]:
                final, note = "", "Labels changed since the last review; decide again."
            writer.writerow([row["case_id"], row["layer"], row["category"], row["question"],
                             row["message"], "yes" if row["agree"] else "no", engine, model_,
                             row["model_label"].get("reason", ""), final, custom, note])
    agreed = sum(r["agree"] for r in rows)
    meta = run_metadata(model, PROMPT_VERSION,
                        {"guidelines.json": sha256(GUIDELINES),
                         "cases/manifest.json": sha256(CASES / "manifest.json"),
                         **({"heldout/conversation.jsonl": sha256(HELDOUT / "conversation.jsonl")}
                            if "heldout" in layers else {})},
                        layers=sorted(layers), tasks=len(rows), agreed=agreed,
                        disagreed=len(rows) - agreed, new_model_calls=llm.calls)
    (out_dir / f"run{suffix}.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("tasks", "agreed", "disagreed", "new_model_calls")}))
    return rows


def apply_review(review_csv: Path, out_path: Path | None = None) -> list[dict]:
    """Turn a filled-in review sheet into reference labels.

    Labels from other review sheets already in ``out_path`` are kept; rows
    for the same case and question are replaced. A held-out sheet
    (review-heldout.csv) writes to evaluation/heldout/reference_labels.jsonl,
    never to the development reference file.
    """
    if out_path is None:
        out_path = HELDOUT_REFERENCE if "heldout" in review_csv.name else REFERENCE
    labels_path = review_csv.parent / review_csv.name.replace("review", "labels", 1).replace(
        ".csv", ".jsonl")
    rows = {(r["case_id"], r["question"]): r for r in map(
        json.loads, labels_path.read_text(encoding="utf-8").splitlines())}
    with open(review_csv, encoding="utf-8-sig", newline="") as fh:
        sheet = list(csv.DictReader(fh))
    missing = [r["case_id"] for r in sheet if r["final"].strip() not in {"engine", "model", "custom"}]
    if missing:
        raise SystemExit(f"Fill the 'final' column (engine, model, or custom) for: {missing}")
    reference = []
    for r in sheet:
        row = rows[(r["case_id"], r["question"])]
        choice = r["final"].strip()
        if choice == "custom":
            try:
                label = json.loads(r["final_custom"])
            except json.JSONDecodeError as error:
                raise SystemExit(f"{r['case_id']}: final_custom is not valid JSON ({error})")
        else:
            label = row["engine_label"] if choice == "engine" else {
                k: v for k, v in row["model_label"].items() if k not in {"reason", "source_refs"}}
        reference.append({
            "case_id": r["case_id"], "question": r["question"], "label": label,
            "decided_by": choice, "engine_and_model_agreed": row["agree"],
            "status": "agreed" if row["agree"] and choice == "engine" else "reviewed",
            "reviewer_note": r.get("reviewer_note", ""),
        })
    out_path.parent.mkdir(parents=True, exist_ok=True)
    replaced = {(x["case_id"], x["question"]) for x in reference}
    kept = []
    if out_path.exists():
        kept = [x for x in map(json.loads, out_path.read_text(encoding="utf-8").splitlines())
                if (x["case_id"], x["question"]) not in replaced]
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        for item in sorted(kept + reference, key=lambda x: (x["case_id"], x["question"])):
            fh.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + "\n")
    source_path = out_path.parent / "reference_labels.source.json"
    sources = json.loads(source_path.read_text(encoding="utf-8")) if source_path.exists() else {}
    sources = sources.get("reviews", {}) if "reviews" in sources else {}
    name = (str(review_csv.resolve().relative_to(ROOT)) if ROOT in review_csv.resolve().parents
            else str(review_csv))
    sources[name] = {"sha256": hashlib.sha256(review_csv.read_bytes()).hexdigest(),
                     "labels": len(reference)}
    source_path.write_text(json.dumps({"reviews": sources, "total_labels": len(kept) + len(reference)},
                                      indent=2, sort_keys=True) + "\n", encoding="utf-8")
    changed = sum(1 for x in reference if x["decided_by"] != "engine")
    print(json.dumps({"labels": len(reference), "not_engine": changed}))
    return reference


def main() -> None:
    load_dotenv()  # OPENAI_API_KEY etc. from a local .env, if present
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--model")
    parser.add_argument("--layers", default="cp2,conversation",
                        help="Comma-separated: cp2, conversation, cp1, heldout (default cp2,conversation)")
    parser.add_argument("--apply-review", type=Path, metavar="REVIEW_CSV")
    args = parser.parse_args()
    if args.apply_review:
        apply_review(args.apply_review)
    else:
        run(args.model or "", {x.strip() for x in args.layers.split(",") if x.strip()})


if __name__ == "__main__":
    main()
