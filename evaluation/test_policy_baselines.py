"""Offline checks for policy source isolation, retrieval, and the baseline gate."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from agent.action_log.action_ledger import ActionLedger
from agent.policy.engine import Fact, FactRequest
from evaluation.policy_baselines import (BaselineSimulationGate,
    PolicyDecisionProvider, PolicySourceIndex)
from evaluation.score_policy_baselines import score_case


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.prompts = []

    def generate(self, prompt):
        self.prompts.append(prompt)
        return self.response


class PolicyBaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = PolicySourceIndex()

    def test_full_prompt_covers_supported_source_subflows(self):
        self.assertIn("Return Due to Size", self.sources.full_text)
        self.assertIn("Promo Code Invalid", self.sources.full_text)
        self.assertIn("Manage Downgrade", self.sources.full_text)
        self.assertNotIn("Jacket FAQ", self.sources.full_text)

    def test_retrieval_searches_all_subflows_and_finds_relevant_policy(self):
        examples = {
            "return color jeans wrong color": "Product Defect/Return Due to Color",
            "manage downgrade slower shipping next week": "Order Issue/Manage Downgrade",
            "promo code invalid checkout rejects code": "Purchase Dispute/Promo Code Invalid",
            "promo code out of date a month ago": "Purchase Dispute/Promo Code Out of Date",
        }
        for query, wanted in examples.items():
            with self.subTest(query=query):
                self.assertIn(wanted, [x.key for x in self.sources.retrieve(query)])

    def test_decision_is_cached_until_facts_change(self):
        client = FakeClient({"kind": "options", "options": [{
            "option_id": "credit", "action": "credit_shipping_fee",
            "payload": {"amount_cents": 800}, "summary": "Credit the shipping fee."}]})
        provider = PolicyDecisionProvider("retrieval", client, self.sources)
        request = {"id": "r1", "intent": "manage_downgrade",
                   "order_id": "1234567890"}
        state = {"extract_events": [{"message": "Please use slower shipping.",
                 "raised_request_ids": ["r1"]}]}
        facts = {"shipping_status": Fact("shipping_status", "shipped", "system")}
        first = provider.decide(intent="manage_downgrade", facts=facts, context={},
                                request=request, state=state)
        second = provider.decide(intent="manage_downgrade", facts=facts, context={},
                                 request=request, state=state)
        self.assertEqual(first, second)
        self.assertEqual(len(client.prompts), 1)
        self.assertEqual(first.options[0].payload, {"amount_cents": 800})
        self.assertIn("Manage Downgrade", client.prompts[0])
        provider.decide(intent="manage_downgrade",
                        facts={"shipping_status": Fact("shipping_status", "delivered", "system")},
                        context={}, request=request, state=state)
        self.assertEqual(len(client.prompts), 2)

    def test_prompt_mode_supplies_all_supported_subflows(self):
        client = FakeClient({"kind": "handoff", "reason_code": "unclear"})
        provider = PolicyDecisionProvider("prompt", client, self.sources)
        provider.decide(intent="return_size", facts={}, context={},
                        request={"id": "r1", "intent": "return_size"},
                        state={"extract_events": []})
        self.assertIn("Return Due to Size", client.prompts[0])
        self.assertIn("Manage Upgrade", client.prompts[0])
        self.assertIn("Promo Code Out of Date", client.prompts[0])

    def test_need_only_accepts_pending_fact_and_gate_never_checks_policy(self):
        needed = FactRequest("has_receipt", "customer", question="Do you have the receipt?")
        decision = PolicyDecisionProvider._parse({"kind": "need", "need": ["has_receipt"]},
                                                 {"has_receipt": needed})
        self.assertEqual(decision.need, (needed,))
        invalid = PolicyDecisionProvider._parse({"kind": "need", "need": ["missing"]},
                                                {"has_receipt": needed})
        self.assertEqual(invalid.kind, "handoff")
        with tempfile.TemporaryDirectory() as tmp:
            ledger = ActionLedger(Path(tmp) / "actions.sqlite")
            gate = BaselineSimulationGate(ledger, "prompt")
            req = SimpleNamespace(conversation_id="c1", request_key="c1:r1:action",
                intent="promo_code_invalid", customer_id="customer-1", order_id=None,
                option={"option_id": "promo", "action": "issue_promo_code",
                        "payload": {"discount_percent": 20}}, confirmed=True)
            self.assertEqual(gate.authorize(req)["outcome"], "simulated")
            req.request_key = "c1:r2:action"
            req.confirmed = False
            self.assertEqual(gate.authorize(req)["outcome"], "blocked")
            # Even an action inconsistent with the intent is recorded, so an
            # independent scorer can detect it instead of a policy gate fixing it.
            req.request_key = "c1:r3:action"
            req.confirmed = True
            req.intent = "return_size"
            self.assertEqual(gate.authorize(req)["outcome"], "simulated")

    def test_outcome_scorer_uses_reviewed_label_not_engine_rule_id(self):
        case = {"id": "baseline-test", "intent": "manage_downgrade"}
        reference = {"label": {"requests": [{"intent": "manage_downgrade",
                                                "final": "action_completed"}]}}
        result = {"ledger": [{"intent": "manage_downgrade", "outcome": "simulated",
                              "policy_rule_id": "baseline_model",
                              "request_id": "baseline-test:r1:action"}],
                  "stop_reason": "completed", "transcript": [{
                      "customer": "Yes, go ahead.", "answered": "confirm",
                      "request_id": "r1"}]}
        self.assertTrue(score_case(case, result, reference)["passed"])
        result["transcript"][0]["request_id"] = "other"
        self.assertFalse(score_case(case, result, reference)["passed"])

    def test_handoff_uses_reviewed_label_vocabulary(self):
        case = {"id": "handoff-test", "intent": "manage_upgrade"}
        reference = {"label": {"requests": [{"intent": "manage_upgrade",
                                                "final": "handed_off"}]}}
        result = {"ledger": [{"intent": "manage_upgrade", "outcome": "handoff"}],
                  "stop_reason": "completed", "transcript": []}
        self.assertTrue(score_case(case, result, reference)["passed"])


if __name__ == "__main__":
    unittest.main()
