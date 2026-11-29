"""Build the 30 frozen held-out full-conversation cases.

Held out means: never used while developing the agent. Every order and
customer that appears anywhere in the development cases (cp1, cp2,
conversation) is excluded, and every opening message uses phrasing written
for this set only. Orders may come from any ABCD split: nothing is trained on
ABCD, so "held out" here is about our development loop, not ABCD's split.

Each case is checked end to end before it is saved: the real conversation
runner (evaluation.run_conversations.run_conversation) drives the graph with
the deterministic customer simulator and an interpreter that reads every
customer message exactly right. The case must finish, and its final
outcomes must match what the scenario was written to produce. Those runs also
give the saved expected ledger. Expectations are provisional until reviewed
guidelines-only labels exist (label_cases --layers heldout).

Run from the repository root:  python -m evaluation.build_heldout
The output is frozen: see evaluation/heldout/README.md before rebuilding.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import re
from typing import Any

from evaluation.build_cases import FAMILY, POLICY, _spoken, load_pool, system_decision, true_facts
from evaluation.conversation import FINAL, _active

ROOT = Path(__file__).resolve().parents[1]
DEV_CASES = ROOT / "evaluation" / "cases"
OUT = ROOT / "evaluation" / "heldout"
SEED = 20261128

# Opening phrasings written for the held-out set only; none of these appear
# in evaluation/cases. Lowercase lines are deliberate.
OPENERS = {
    "return_size": ["hey, I ordered the {item} and it's way too big on me. want to send it back",
                    "Hello! Unfortunately the {item} runs small and I'd like a return, please.",
                    "The sizing on the {item} is off. How do I return it?"],
    "return_color": ["The {item} I got isn't the color I picked. I'd like to return it.",
                     "hi, wrong shade on my {item}, need to return it",
                     "The color of the {item} is totally different from the photos. Can I return it?"],
    "return_stain": ["My {item} came with a mark on it, looks like a stain. I want to return it.",
                     "ugh, the {item} showed up stained. return please",
                     "There's a spot on the {item} that won't come off. I'd like to return it."],
    "manage_cancel": ["I didn't mean to add the {item} to my order, can you take it out?",
                      "Please drop the {item} from my order, it was a mistake.",
                      "oops, I added the {item} by accident. remove it pls"],
    "manage_upgrade": ["Is there any way to get my order here tomorrow?",
                       "I need this order faster. Can you switch it to overnight?",
                       "hi, can my package come tomorrow instead?"],
    "manage_downgrade": ["I'll be traveling, so please hold my order until next week.",
                         "Could you slow down shipping on my order? Next week is fine.",
                         "no rush on my order, next week delivery works better for me"],
    "promo_code_invalid": ["I got the code {code} a couple of days ago and it keeps saying invalid.",
                           "your promo {code} from earlier this week isn't working at checkout",
                           "The discount code {code} I received recently won't apply."],
    "promo_code_out_of_date": ["I have a code, {code}, from over a month ago and it won't work.",
                               "the promo {code} i got last month says it's no good",
                               "Is {code} still usable? I got it several weeks ago and checkout rejects it."],
}
NO_ITEM = {"return": "I want to return something from my order.",
           "cancel": "I put something in my order by accident and want it removed."}
NO_CODE = {"promo_code_invalid": "A promo code I got a few days ago isn't working.",
           "promo_code_out_of_date": "A promo code I got last month won't work anymore."}
ORDER_TAILS = [" Order #{oid}.", " (order {oid})", " The order number is {oid}."]
ID_TAILS = {"email": [" Email: {email}", " My email's {email}."],
            "name_zip": [" This is {name}, zip {zip}.", " Name is {name}, zip code {zip}."]}

# One scenario per line: intent(s), what the policy decides before any
# customer answer, the rule, member levels allowed, receipt the customer has,
# Oracle answer, customer preference, opening details, and the final outcome
# of each request that the scenario is written to produce.
S = dict
SCENARIOS = [
    S(intent="return_size", kind="options", rule="return_gold", pref="accept",
      order=True, identity="email", finals=["action_completed"]),
    S(intent="return_size", kind="need", rule="return_bronze", receipt=True, pref="accept",
      order=False, identity=None, finals=["action_completed"]),
    S(intent="return_size", kind="need", rule="return_guest", receipt=False, pref="accept",
      order=True, identity="name_zip", finals=["declined_by_policy"]),
    S(intent="return_color", kind="need", rule="return_silver", receipt=True, pref="decline_offer",
      order=True, identity="email", finals=["customer_declined"]),
    S(intent="return_color", kind="need", rule="return_guest", receipt=True, pref="accept",
      order=False, identity=None, finals=["action_completed"]),
    S(intent="return_color", kind="need", rule="return_bronze", receipt=False, pref="accept",
      order=True, identity="email", finals=["declined_by_policy"]),
    S(intent="return_stain", kind="need", rule="return_bronze", receipt=True, pref="withdraw",
      order=True, identity="name_zip", finals=["customer_declined"]),
    S(intent="return_stain", kind="need", rule="return_guest", receipt=True, pref="accept",
      order=True, identity="email", finals=["action_completed"]),
    S(intent="return_stain", kind="need", rule="return_silver", receipt=False, pref="accept",
      order=True, identity=None, finals=["declined_by_policy"]),
    S(intent="manage_cancel", kind="options", rule="cancel_order_received", pref="accept",
      order=True, identity="email", item=False, multi_item=True, finals=["action_completed"]),
    S(intent="manage_cancel", kind="options", rule="cancel_shipped_member", pref="accept",
      order=True, identity="name_zip", finals=["action_completed"]),
    S(intent="manage_cancel", kind="decline", rule="cancel_shipped_guest", pref="accept",
      order=False, identity="email", finals=["declined_by_policy"]),
    S(intent="manage_cancel", kind="options", rule="cancel_order_received", pref="decline_offer",
      order=True, identity=None, finals=["customer_declined"]),
    S(intent="manage_upgrade", kind="options", rule="upgrade_gold", pref="accept",
      order=True, identity="email", finals=["action_completed"]),
    S(intent="manage_upgrade", kind="options", rule="upgrade_paid", levels={"guest"},
      pref="decline_offer", order=True, identity="email", finals=["customer_declined"]),
    S(intent="manage_upgrade", kind="options", rule="upgrade_paid", levels={"silver", "bronze"},
      pref="accept", order=False, identity="name_zip", finals=["action_completed"]),
    S(intent="manage_upgrade", kind="decline", rule="upgrade_already_shipped", levels={"bronze"},
      pref="accept", order=True, identity=None, finals=["declined_by_policy"]),
    S(intent="manage_upgrade", kind="handoff", rule=None, pref="accept",
      order=True, identity="email", finals=["handed_off"]),
    S(intent="manage_downgrade", kind="options", rule="downgrade_order_received",
      levels={"silver"}, pref="accept", order=True, identity="email", finals=["action_completed"]),
    S(intent="manage_downgrade", kind="options", rule="downgrade_shipped_member", levels={"gold"},
      pref="accept", order=False, identity=None, finals=["action_completed"]),
    S(intent="manage_downgrade", kind="decline", rule="downgrade_shipped_guest", pref="accept",
      order=True, identity="name_zip", finals=["declined_by_policy"]),
    S(intent="manage_downgrade", kind="options", rule="downgrade_order_received",
      levels={"guest"}, pref="withdraw", order=True, identity="email", finals=["customer_declined"]),
    S(intent="promo_code_invalid", kind="options", rule="promo_platform_error", oracle=True,
      levels={"silver"}, pref="accept", code=True, identity="email", finals=["action_completed"]),
    S(intent="promo_code_invalid", kind="options", rule="promo_member_goodwill", oracle=False,
      levels={"bronze"}, pref="accept", code=False, identity=None, finals=["action_completed"]),
    S(intent="promo_code_invalid", kind="decline", rule="promo_guest_no_code", oracle=False,
      pref="accept", code=True, identity="email", finals=["declined_by_policy"]),
    S(intent="promo_code_out_of_date", kind="options", rule="promo_platform_error", oracle=True,
      levels={"gold"}, pref="decline_offer", code=True, identity="name_zip",
      finals=["customer_declined"]),
    S(intent="promo_code_out_of_date", kind="options", rule="promo_member_goodwill", oracle=None,
      levels={"silver", "bronze", "gold"}, pref="accept", code=True, identity="email",
      finals=["action_completed"]),
]
PAIRS = [  # two requests from the same customer, both orders in the opening
    (S(intent_family="return", kind="options"), S(intent="manage_downgrade", kind="options",
     rule="downgrade_order_received"), "accept", None),
    (S(intent="manage_cancel", kind="options", rule="cancel_shipped_member"),
     S(intent_family="return", kind="options"), "accept", None),
    (S(intent_family="return", kind="need"), S(intent="manage_upgrade", kind="decline",
     rule="upgrade_already_shipped"), "accept", True),
]


def dev_ids() -> tuple[set[str], set[str]]:
    """Every order and customer ID that appears anywhere in the development cases."""
    orders, customers = set(), set()
    for name in ("cp1.jsonl", "cp2.jsonl", "conversation.jsonl"):
        text = (DEV_CASES / name).read_text(encoding="utf-8")
        orders |= set(re.findall(r"\b\d{10}\b", text))
        customers |= set(re.findall(r"\bC\d{4}\b", text))
    return orders, customers


def _decision(entry, receipt=None, oracle=None):
    return system_decision(entry, {"has_receipt": receipt} if receipt is not None else {}, oracle)


def _matches(entry: dict, spec: dict) -> bool:
    if "intent" in spec and entry["intent"] != spec["intent"]:
        return False
    if "intent_family" in spec and FAMILY[entry["intent"]] != spec["intent_family"]:
        return False
    if spec.get("levels") and entry["member_level"] not in spec["levels"]:
        return False
    if FAMILY[entry["intent"]] == "cancel" and not entry["distinct_items"]:
        return False
    if spec.get("multi_item") and len(entry["items"]) < 2:
        return False
    if spec.get("identity") == "name_zip" and not entry["name_zip_ok"]:
        return False
    d = _decision(entry, oracle=spec.get("oracle"))
    return d.kind == spec["kind"] and (spec.get("rule") is None or d.rule_id == spec["rule"])


def _opener_text(entry, n, *, item=True, order=True, code=None, identity=None) -> tuple[str, dict]:
    intent, family = entry["intent"], FAMILY[entry["intent"]]
    spoken = _spoken(entry["items"][0]["name"]) if family in {"return", "cancel"} else None
    request: dict[str, Any] = {"intent": intent}
    if family == "promo":
        text = OPENERS[intent][n % 3].format(code=code) if code else NO_CODE[intent]
        if code:
            request["coupon_code"] = code
    elif family in {"return", "cancel"} and not item:
        text = NO_ITEM[family]
    else:
        text = OPENERS[intent][n % 3].format(item=spoken)
        if spoken:
            request["item_name"] = spoken
    if not text.endswith((".", "?", "!")):
        text += "."
    if order and family != "promo":
        text += ORDER_TAILS[n % 3].format(oid=entry["order_id"])
        request["order_id"] = entry["order_id"]
    parsed: dict[str, Any] = {"requests": [request]}
    if identity:
        text += ID_TAILS[identity][n % 2].format(email=entry["email"], name=entry["name"],
                                                  zip=entry["zip"])
        parsed["identity"] = ({"email": entry["email"]} if identity == "email" else
                              {"full_name": entry["name"], "zip_code": entry["zip"]})
    return text, parsed


class ExactReader:
    """Reads the opening and the simulator's fixed answers exactly right."""

    def __init__(self, opening: str, opening_parsed: dict):
        self.opening, self.opening_parsed = opening, opening_parsed

    def extract(self, message: str, state: dict) -> dict:
        if message == self.opening:
            return self.opening_parsed
        if m := re.fullmatch(r"My email is (\S+)\.", message):
            return {"identity": {"email": m.group(1)}}
        if m := re.fullmatch(r"The order number is (\d+)\.", message):
            return {"fields": {"order_id": m.group(1)}}
        if m := re.fullmatch(r"It's the (.+)\.", message):
            return {"fields": {"item_name": m.group(1)}}
        if m := re.fullmatch(r"The coupon code is (\S+)\.", message):
            return {"fields": {"coupon_code": m.group(1)}}
        if message == "Yes, I have the receipt.":
            return {"customer_facts": {"has_receipt": True}}
        if message == "No, I don't have the receipt.":
            return {"customer_facts": {"has_receipt": False}}
        if message == "The first option, yes, please go ahead.":
            options = (_active(state) or {}).get("offered_options") or []
            return {"selected_option": options[0]["option_id"], "confirmation": "yes"}
        if message == "Yes, please go ahead.":
            return {"confirmation": "yes"}
        if message == "No, I don't want to go ahead.":
            return {"confirmation": "no"}
        if message == "Never mind, forget it.":
            return {"withdraw_active_request": True}
        raise ValueError(f"unexpected simulator message: {message!r}")


def _goal(entry, code=None) -> dict:
    family = FAMILY[entry["intent"]]
    return {"intent": entry["intent"],
            "order_id": None if family == "promo" else entry["order_id"],
            "item_name": _spoken(entry["items"][0]["name"])
            if family in {"return", "cancel"} else None,
            "coupon_code": code}


def _brief(entries, codes, receipt, pref) -> str:
    from evaluation.build_cases import PREFERENCE_TEXT, _goal_text
    first = entries[0]
    zip_text = f", zip {first['zip']}" if len(first["zip"]) == 5 else ""
    goals = " ".join(_goal_text(e, c) for e, c in zip(entries, codes))
    return (f"You are {first['name']} (email {first['email']}{zip_text}). "
            + ("You have two requests. " if len(entries) > 1 else "") + goals + " "
            + (f"You {'do' if receipt else 'do not'} have the receipt. " if receipt is not None else "")
            + PREFERENCE_TEXT[pref] + " Answer only what the agent asks; do not volunteer other details.")


def _validate(case: dict, finals: list[str]) -> dict:
    from evaluation.run_conversations import run_conversation
    opening = case["reference_script"][0]
    result = run_conversation(case, ExactReader(opening["message"], opening["parsed"]))
    got = sorted(FINAL.get(r["outcome"], r["outcome"]) for r in result["ledger"])
    if result["stop_reason"] != "completed" or got != sorted(finals):
        raise AssertionError(f"{case['id']}: stop={result['stop_reason']} finals={got}, "
                             f"wanted {sorted(finals)}")
    return result


def build() -> list[dict]:
    rng = random.Random(SEED)
    dev_orders, dev_customers = dev_ids()
    pool = [e for e in load_pool(frozenset({"train", "dev", "test"}))
            if e["order_id"] not in dev_orders and e["customer_id"] not in dev_customers]
    rng.shuffle(pool)
    used_customers: set[str] = set()
    cases: list[dict] = []

    def take(spec):
        for e in pool:
            if e["customer_id"] not in used_customers and _matches(e, spec):
                used_customers.add(e["customer_id"])
                return e
        raise ValueError(f"no free order for {spec}")

    def finish(entries, codes, opening, parsed, receipt, oracle, pref, finals, n):
        verdicts = [{"coupon_code": c, "customer_right": oracle}
                    for c in codes if c and oracle is not None]
        first = entries[0]
        if len(entries) == 1:
            facts = true_facts(first, has_receipt=receipt)
            if FAMILY[first["intent"]] == "promo":
                facts["oracle_customer_right"] = oracle  # None: the Oracle gives no answer
        else:
            facts = {e["order_id"]: true_facts(e, has_receipt=receipt) for e in entries}
        case = {
            "id": f"heldout-{n:02d}", "layer": "conversation", "split": "heldout",
            "intent": "+".join(e["intent"] for e in entries),
            "customer_id": first["customer_id"], "order_id": first["order_id"],
            "true_facts": facts, "coupon_verdicts": verdicts,
            "customer_brief": _brief(entries, codes, receipt, pref),
            "persona": {"name": first["name"], "email": first["email"], "zip": first["zip"]},
            "goal": [_goal(e, c) for e, c in zip(entries, codes)],
            "hidden_facts": {"has_receipt": receipt} if receipt is not None else {},
            "preference": pref,
            "reference_script": [{"message": opening, "parsed": parsed}],
            "max_turns": 16 if len(entries) > 1 else 12,
            "label_status": "provisional_engine",
        }
        result = _validate(case, finals)
        case["reference_script"] += [
            {"message": t["customer"], "answered": t["answered"]} for t in result["transcript"][1:]]
        case["expected"] = {"ledger": [{k: r[k] for k in ("intent", "outcome", "policy_rule_id")}
                                       for r in result["ledger"]]}
        cases.append(case)

    for n, spec in enumerate(SCENARIOS, 1):
        entry = take(spec)
        code = (f"HOLD{int(entry['order_id']) % 900 + 100}"
                if FAMILY[entry["intent"]] == "promo" else None)
        opening, parsed = _opener_text(
            entry, n, item=spec.get("item", True), order=spec.get("order", True),
            code=code if spec.get("code", True) else None, identity=spec.get("identity"))
        finish([entry], [code], opening, parsed, spec.get("receipt"), spec.get("oracle"),
               spec["pref"], spec["finals"], n)

    for k, (one, two, pref, receipt) in enumerate(PAIRS, len(SCENARIOS) + 1):
        by_customer: dict[str, list] = {}
        for e in pool:
            if e["customer_id"] not in used_customers:
                by_customer.setdefault(e["customer_id"], []).append(e)
        pair = next(((a, b) for orders in by_customer.values() for a in orders for b in orders
                     if a is not b and _matches(a, one) and _matches(b, two)), None)
        if pair is None:
            raise ValueError(f"no customer with orders for {one} and {two}")
        a, b = pair
        used_customers.add(a["customer_id"])
        text_a, parsed_a = _opener_text(a, k)
        text_b, parsed_b = _opener_text(b, k + 1)
        opening = f"Two things. {text_a} Also: {text_b} My email's {a['email']}."
        parsed = {"identity": {"email": a["email"]},
                  "requests": parsed_a["requests"] + parsed_b["requests"]}
        finals = []
        for e in (a, b):
            d = _decision(e, receipt)
            finals.append({"options": "action_completed" if pref == "accept" else "customer_declined",
                           "decline": "declined_by_policy", "handoff": "handed_off"}[d.kind])
        finish([a, b], [None, None], opening, parsed, receipt, None, pref, finals, k)
    return cases


def write(cases: list[dict]) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "conversation.jsonl"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for case in cases:
            fh.write(json.dumps(case, ensure_ascii=False, sort_keys=True) + "\n")
    dev_orders, dev_customers = dev_ids()
    manifest = {
        "cases": len(cases), "seed": SEED, "policy_version": POLICY.raw["version"],
        "conversation.jsonl_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "by_intent": dict(Counter(c["intent"] for c in cases)),
        "by_final_outcome": dict(Counter(r["outcome"] for c in cases
                                         for r in c["expected"]["ledger"])),
        "excluded_dev_orders": len(dev_orders), "excluded_dev_customers": len(dev_customers),
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                       encoding="utf-8")
    return path


def main() -> None:
    cases = build()
    path = write(cases)
    print(json.dumps({"cases": len(cases), "file": str(path.relative_to(ROOT))}))


if __name__ == "__main__":
    main()
