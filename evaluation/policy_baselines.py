"""Policy-in-prompt and retrieved-policy decision baselines.

Both variants read only ABCD source guidelines, never policy_v1 rules or the
engine's decision. They share the graph's identity, records, conversation
state, and explicit-consent handling. Their simulated ledger gate deliberately
does not re-run policy: incorrect model decisions remain observable.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
from time import perf_counter
from typing import Any, Protocol

from agent.action_log.action_ledger import (ACTION_TYPES, ORDERLESS_ACTIONS,
                                             ActionLedger, ActionProposal, Authorization)
from agent.policy.engine import Decision, Fact, FactRequest, Option, Policy
from evaluation.sources import (INTENT_SUBFLOW, RELATED_SUBFLOWS, load_guidelines,
                                subflow_text)


_STOP = {"a", "an", "and", "are", "at", "be", "by", "can", "do", "for", "from",
         "i", "in", "is", "it", "me", "my", "of", "on", "or", "the", "this",
         "to", "was", "with", "you"}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.casefold().replace("_", " "))
            if len(t) > 1 and t not in _STOP]


@dataclass(frozen=True)
class SourceChunk:
    key: str
    title: str
    text: str


class PolicySourceIndex:
    """A small lexical index over actual ABCD guideline subflows."""

    def __init__(self, guidelines: dict | None = None):
        guidelines = guidelines or load_guidelines()
        self.chunks = [SourceChunk(f"{flow}/{subflow}", subflow,
                       subflow_text(flow, subflow, guidelines))
                       for flow, node in guidelines.items()
                       for subflow in node.get("subflows", {})]
        supported = set(INTENT_SUBFLOW.values())
        for related in RELATED_SUBFLOWS.values():
            supported.update(related)
        self.full_text = "\n\n".join(
            chunk.text for chunk in self.chunks
            if tuple(chunk.key.split("/", 1)) in supported)
        self.full_keys = [chunk.key for chunk in self.chunks
                          if tuple(chunk.key.split("/", 1)) in supported]
        self._counts = [Counter(_tokens(c.text)) for c in self.chunks]
        self._lengths = [sum(count.values()) for count in self._counts]
        self._average_length = sum(self._lengths) / max(1, len(self._lengths))
        self._document_frequency = Counter(
            token for count in self._counts for token in count)

    def retrieve(self, query: str, *, top_k: int = 3) -> list[SourceChunk]:
        """BM25 over all subflows, with a modest title-match boost."""
        query_tokens = set(_tokens(query))
        total = len(self.chunks)
        scores = []
        for i, chunk in enumerate(self.chunks):
            count = self._counts[i]
            length = self._lengths[i]
            score = 0.0
            for term in query_tokens:
                frequency = count.get(term, 0)
                if not frequency:
                    continue
                df = self._document_frequency[term]
                idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
                score += idf * (frequency * 2.2) / (
                    frequency + 1.2 * (0.25 + 0.75 * length / self._average_length))
            score += 2.0 * len(query_tokens & set(_tokens(chunk.title)))
            scores.append((score, chunk.key, chunk))
        scores.sort(key=lambda row: (-row[0], row[1]))
        return [chunk for score, _, chunk in scores[:top_k] if score > 0]


class DecisionClient(Protocol):
    def generate(self, prompt: str) -> dict[str, Any]: ...


class OpenAIPolicyClient:
    """Lazy OpenAI adapter so source/retrieval tests need no LLM packages."""

    def __init__(self, model: str):
        from langchain_openai import ChatOpenAI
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

        self.extractor = ChatOpenAI(model=model).with_structured_output(
            ProposedDecision, method="function_calling", strict=False)

    def generate(self, prompt: str) -> dict[str, Any]:
        answer = self.extractor.invoke([("system", _SYSTEM), ("user", prompt)])
        return answer.model_dump(exclude_none=True)


_SYSTEM = (
    "You decide one retail customer's request from the source guidelines supplied "
    "in the user prompt. Do not assume a missing fact or invent policy. Return 'need' "
    "with fact names that are listed as pending if they can change the decision; "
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
    view = {}
    for name, value in facts.items():
        if isinstance(value, Fact):
            view[name] = {"status": "known", "value": value.value, "source": value.source}
        elif isinstance(value, FactRequest):
            view[name] = {"status": "pending", "source": value.source,
                          "question": value.question}
        else:
            view[name] = {"status": "unavailable"}
    return view


class PolicyDecisionProvider:
    def __init__(self, mode: str, client: DecisionClient,
                 sources: PolicySourceIndex | None = None, *, top_k: int = 3):
        if mode not in {"prompt", "retrieval"}:
            raise ValueError("mode must be prompt or retrieval")
        self.mode = mode
        self.client = client
        self.sources = sources or PolicySourceIndex()
        self.top_k = top_k
        self.calls: list[dict[str, Any]] = []
        self._cache: dict[str, Decision] = {}

    def decide(self, *, intent: str, facts: dict[str, Any], context: dict[str, Any],
               request: dict, state: dict) -> Decision:
        opening = next((e.get("message", "") for e in state.get("extract_events") or []
                        if request.get("id") in (e.get("raised_request_ids") or [])), "")
        if self.mode == "prompt":
            source_text = self.sources.full_text
            source_keys = self.sources.full_keys
        else:
            query = f"{intent.replace('_', ' ')} {opening}"
            chunks = self.sources.retrieve(query, top_k=self.top_k)
            source_text = "\n\n".join(c.text for c in chunks)
            source_keys = [c.key for c in chunks]
        view = {"intent": intent, "opening_message": opening,
                "request": {k: request.get(k) for k in
                ("order_id", "item_name", "item_index", "coupon_code")},
                "facts": _fact_view(facts), "context": context}
        cache_key = sha256(json.dumps(view, ensure_ascii=False, default=str,
                                      sort_keys=True).encode("utf-8")).hexdigest()
        if cache_key in self._cache:
            return self._cache[cache_key]
        prompt = ("Evaluation date: 2020-04-01. Decide this request using only the "
                  "source guidelines below. If a required fact is pending, return "
                  "kind=need and its exact fact name. If you offer a return, include "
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
            if names and all(isinstance(item, FactRequest) for item in needed):
                return Decision(kind="need", need=needed)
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

    def __init__(self, ledger: ActionLedger, mode: str, policy: Policy | None = None):
        self.ledger = ledger
        # Shared schema supports identity and fact routing; evaluate() is never called.
        self.policy = policy or Policy.load()
        self.version = f"baseline-{mode}"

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
