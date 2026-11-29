"""Policy-in-prompt decision ablation for the retail agent.

The model reads ABCD guidelines, not policy_v1 rules or engine decisions.
It shares the production graph's facts, state, and consent handling, while
the simulated ledger deliberately omits the policy gate's second check.
"""

from __future__ import annotations

from hashlib import sha256
import json
from time import perf_counter
from typing import Any, Callable, Protocol

from agent.action_log.action_ledger import (ACTION_TYPES, ORDERLESS_ACTIONS,
                                             ActionLedger, ActionProposal, Authorization)
from agent.policy.engine import Decision, Fact, FactRequest, Option, Policy, resolve_facts
from agent.policy.records import coupon_record, customer_record, order_record
from evaluation.sources import (INTENT_SUBFLOW, RELATED_SUBFLOWS, load_guidelines,
                                subflow_text)


class PolicyPromptSources:
    """The supported source subflows included in the full-policy prompt."""

    def __init__(self, guidelines: dict | None = None):
        guidelines = guidelines or load_guidelines()
        supported = set(INTENT_SUBFLOW.values())
        for related in RELATED_SUBFLOWS.values():
            supported.update(related)
        self.full_keys = [f"{flow}/{subflow}" for flow, node in guidelines.items()
                          for subflow in node.get("subflows", {})
                          if (flow, subflow) in supported]
        self.full_text = "\n\n".join(
            subflow_text(*key.split("/", 1), guidelines) for key in self.full_keys)


class DecisionClient(Protocol):
    def generate(self, prompt: str) -> dict[str, Any]: ...


class OpenAIPolicyClient:
    """Lazy OpenAI adapter so source tests need no LLM packages."""

    def __init__(self, model: str):
        from langchain_openai import ChatOpenAI
        from agent.retail_graph.llm_interpreter import request_limits
        from pydantic import BaseModel, ConfigDict, Field
        from typing import Literal

        class ProposedOption(BaseModel):
            model_config = ConfigDict(extra="forbid")
            option_id: str
            action: str
            payload: dict[str, Any]
            summary: str

        class ProposedDecision(BaseModel):
            model_config = ConfigDict(extra="forbid")
            kind: Literal["need", "options", "decline", "handoff"]
            need: list[str] = Field(default_factory=list)
            options: list[ProposedOption] = Field(default_factory=list)
            message: str | None = None
            reason_code: str | None = None

        self.extractor = ChatOpenAI(model=model, **request_limits()).with_structured_output(
            ProposedDecision, method="function_calling", strict=False)

    def generate(self, prompt: str) -> dict[str, Any]:
        answer = self.extractor.invoke([("system", _SYSTEM), ("user", prompt)])
        return answer.model_dump(exclude_none=True)


_SYSTEM = (
    "You decide one retail customer's request from the source guidelines supplied "
    "in the user prompt. System records have already been checked. Do not assume "
    "a missing fact or invent policy. Return 'need' only with exact customer fact "
    "names listed as askable if they can change the decision; "
    "return 'handoff' if the guidelines or records cannot settle it. "
    "Use 'options' only for actions the guidelines allow; write exact simulated "
    "action names and payloads. Never treat a prior model decision as policy."
)

_ACTION_SCHEMA = """Available simulated actions and payloads:
- initiate_return: {item_index: int, return_method: by_mail|in_store|drop_off_center, address_confirmed: true}
- refund_item: {item_index: int, amount_cents: int}
- cancel_item_and_refund: {item_index: int, amount_cents: int}
- reschedule_delivery: {delivery_window: tomorrow|next_week, optional charge_amount_cents: int}
- credit_shipping_fee: {amount_cents: int}
- issue_promo_code: {discount_percent: int}
Use cents for money. Only choose a known option_id and a short customer-facing summary.
"""


def _fact_view(facts: dict[str, Any]) -> dict[str, Any]:
    """Show values and customer-answerable questions, never system requests."""
    view = {}
    for name, value in facts.items():
        if isinstance(value, Fact):
            view[name] = {"status": "known", "value": value.value, "source": value.source}
        elif isinstance(value, FactRequest) and value.source == "customer":
            view[name] = {"status": "askable", "source": "customer",
                          "question": value.question}
    return view


class PolicyDecisionProvider:
    def __init__(self, client: DecisionClient,
                 sources: PolicyPromptSources | None = None, *,
                 order_lookup: Callable[[str, str], dict] | None = None,
                 coupon_lookup: Callable[[str, str], dict] | None = None,
                 policy: Policy | None = None):
        self.client = client
        self.sources = sources or PolicyPromptSources()
        self.order_lookup = order_lookup
        self.coupon_lookup = coupon_lookup
        self.policy = policy or Policy.load()
        self.calls: list[dict[str, Any]] = []
        self._cache: dict[str, Decision] = {}

    def decide(self, *, intent: str, facts: dict[str, Any], context: dict[str, Any],
               request: dict, state: dict) -> Decision:
        # This is based only on present identifiers, never on policy conditions.
        # The graph may already have looked up the order for a required target.
        customer_id = state.get("customer_id")
        if request.get("order_id") and "order_result" not in request:
            if not customer_id or self.order_lookup is None:
                raise RuntimeError("order lookup needs a verified customer and tool")
            request["order_result"] = self.order_lookup(customer_id, request["order_id"])
        if request.get("coupon_code") and "coupon_result" not in request:
            if not customer_id or self.coupon_lookup is None:
                raise RuntimeError("coupon lookup needs a verified customer and tool")
            request["coupon_result"] = self.coupon_lookup(customer_id, request["coupon_code"])
        order_result = request.get("order_result") or {}
        records = {"customer": customer_record(state.get("member_level")),
                   "order": order_record(order_result.get("facts")
                                          if order_result.get("status") == "found" else None),
                   "coupon_check": coupon_record(request.get("coupon_result"))}
        facts = resolve_facts(self.policy, records, request.get("customer_facts") or {})
        opening = next((e.get("message", "") for e in state.get("extract_events") or []
                        if request.get("id") in (e.get("raised_request_ids") or [])), "")
        source_text = self.sources.full_text
        source_keys = self.sources.full_keys
        view = {"intent": intent, "opening_message": opening,
                "request": {k: request.get(k) for k in
                ("order_id", "item_name", "item_index", "coupon_code")},
                "facts": _fact_view(facts), "context": context}
        cache_key = sha256(json.dumps(view, ensure_ascii=False, default=str,
                                      sort_keys=True).encode("utf-8")).hexdigest()
        if cache_key in self._cache:
            return self._cache[cache_key]
        prompt = ("Evaluation date: 2020-04-01. All available system records have "
                  "already been checked. Decide this request using only the source "
                  "guidelines below. You may return kind=need only for a customer "
                  "fact marked askable, using its exact fact name. Never ask for a "
                  "system fact; hand off if a missing system fact prevents a decision. "
                  "If you offer a return, include "
                  "each allowed return method as its own option.\n\n"
                  + _ACTION_SCHEMA + "\nRequest and observed records:\n"
                  + json.dumps(view, ensure_ascii=False, default=str, sort_keys=True)
                  + "\n\nSource guidelines:\n" + source_text)
        started = perf_counter()
        raw = self.client.generate(prompt)
        elapsed_ms = round((perf_counter() - started) * 1000)
        decision = self._parse(raw, facts)
        self._cache[cache_key] = decision
        self.calls.append({"request_id": request.get("id"), "intent": intent,
                           "source_keys": source_keys,
                           "prompt_sha256": sha256(prompt.encode("utf-8")).hexdigest(),
                           "elapsed_ms": elapsed_ms, "raw_decision": raw,
                           "applied_kind": decision.kind})
        return decision

    @staticmethod
    def _parse(raw: dict[str, Any], facts: dict[str, Any]) -> Decision:
        kind = raw.get("kind") if isinstance(raw, dict) else None
        marker = "baseline_model"
        if kind == "need":
            names = raw.get("need") or []
            needed = tuple(facts.get(name) for name in names)
            if names and all(isinstance(item, FactRequest) and
                             item.source == "customer" for item in needed):
                return Decision(kind="need", need=needed)
            return Decision(kind="handoff", rule_id=marker,
                            reason_code="model_requested_unaskable_fact")
        elif kind == "options":
            options = raw.get("options") or []
            if options and all(isinstance(o, dict) and o.get("action") in ACTION_TYPES
                               and isinstance(o.get("payload"), dict)
                               and isinstance(o.get("option_id"), str)
                               and isinstance(o.get("summary"), str)
                               for o in options):
                return Decision(kind="options", rule_id=marker,
                                options=tuple(Option(option_id=o["option_id"],
                                    rule_id=marker, action=o["action"],
                                    payload=o["payload"], summary=o["summary"])
                                    for o in options))
        elif kind in {"decline", "handoff"}:
            return Decision(kind=kind, rule_id=marker,
                            reason_code=str(raw.get("reason_code") or "model_decision"),
                            message=str(raw.get("message") or ""))
        return Decision(kind="handoff", rule_id=marker,
                        reason_code="invalid_model_policy_decision")


class BaselineSimulationGate:
    """Write the model's chosen option to the isolated ledger, without policy review."""

    def __init__(self, ledger: ActionLedger, policy: Policy | None = None):
        self.ledger = ledger
        # Shared schema supports identity and fact routing; evaluate() is never called.
        self.policy = policy or Policy.load()
        self.version = "baseline-prompt"

    def authorize(self, req: Any) -> dict[str, Any]:
        action = req.option.get("action")
        order_id = None if action in ORDERLESS_ACTIONS else req.order_id
        proposal = ActionProposal(req.conversation_id, req.request_key, req.intent,
                                  action, req.customer_id, order_id,
                                  req.option.get("payload") or {})
        permitted = bool(req.confirmed and req.customer_id)
        authorization = Authorization(
            allowed_action=action if permitted else None,
            verified_customer_id=req.customer_id if permitted else None,
            verified_order_id=order_id if permitted else None,
            policy_rule_id="baseline_model" if permitted else None,
            policy_version=self.version,
            approved_payload=proposal.payload if permitted else None,
            denial_reason=None if permitted else "confirmation_or_identity_missing")
        return self.ledger.record_action(proposal, authorization)

    def record_outcome(self, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("policy_version", self.version)
        return self.ledger.record_outcome(**kwargs)
