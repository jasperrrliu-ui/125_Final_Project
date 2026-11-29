"""Offline checks for the prompt ablation, common score, and policy-free gate."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from agent.action_log.action_ledger import ActionLedger
from agent.policy.engine import Fact, FactRequest
from evaluation.prompt_baseline import (BaselineSimulationGate,
    PolicyDecisionProvider, PolicyPromptSources)
from evaluation.score_policy_ab import load_a_operations, score_case
from evaluation.run_prompt_baseline import _record_heldout_run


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
        cls.sources = PolicyPromptSources()

    def test_full_prompt_covers_supported_source_subflows(self):
        self.assertIn("Return Due to Size", self.sources.full_text)
        self.assertIn("Promo Code Invalid", self.sources.full_text)
        self.assertIn("Manage Downgrade", self.sources.full_text)
        self.assertNotIn("Jacket FAQ", self.sources.full_text)

    def test_archived_a_operations_are_available_for_all_heldout_cases(self):
        actions = load_a_operations()
        self.assertEqual(len(actions), 30)
        self.assertEqual(actions["heldout-01"][0]["action_type"], "initiate_return")
        self.assertEqual(actions["heldout-03"], [])

    def test_decision_is_cached_until_facts_change(self):
        client = FakeClient({"kind": "options", "options": [{
            "option_id": "credit", "action": "credit_shipping_fee",
            "payload": {"amount_cents": 800}, "summary": "Credit the shipping fee."}]})
        provider = PolicyDecisionProvider(client, self.sources)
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
        provider = PolicyDecisionProvider(client, self.sources)
        provider.decide(intent="return_size", facts={}, context={},
                        request={"id": "r1", "intent": "return_size"},
                        state={"extract_events": []})
        self.assertIn("Return Due to Size", client.prompts[0])
        self.assertIn("Manage Upgrade", client.prompts[0])
        self.assertIn("Promo Code Out of Date", client.prompts[0])

    def test_repeated_system_need_hands_off_instead_of_looping(self):
        oracle = FactRequest("oracle_customer_right", "system", tool="check_coupon")
        provider = PolicyDecisionProvider(
            FakeClient({"kind": "need", "need": ["oracle_customer_right"]}), self.sources)
        kwargs = dict(intent="return_size", facts={"oracle_customer_right": oracle},
                      context={}, request={"id": "r1", "order_id": "1"}, state={})
        self.assertEqual(provider.decide(**kwargs).kind, "need")
        # Same records after the lookup ran: the graph would loop route -> query.
        repeat = provider.decide(**kwargs)
        self.assertEqual((repeat.kind, repeat.reason_code),
                         ("handoff", "model_requested_unavailable_fact"))
        self.assertEqual(len(provider.client.prompts), 1)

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
            gate = BaselineSimulationGate(ledger)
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

    def test_common_scorer_detects_wrong_action_and_payload(self):
        case = {"id": "baseline-test", "intent": "manage_downgrade"}
        reference = {"label": {"requests": [{"intent": "manage_downgrade",
                                                "final": "action_completed"}]}}
        result = {"ledger": [{"intent": "manage_downgrade", "outcome": "simulated",
                              "order_id": "1234567890", "action_type": "reschedule_delivery",
                              "payload": {"delivery_window": "next_week"},
                              "policy_rule_id": "baseline_model",
                              "request_id": "baseline-test:r1:action"}],
                  "stop_reason": "completed", "transcript": [{
                      "customer": "Yes, go ahead.", "answered": "confirm",
                      "request_id": "r1"}]}
        expected = {"baseline-test": [{"intent": "manage_downgrade",
                    "order_id": "1234567890", "action_type": "reschedule_delivery",
                    "payload": {"delivery_window": "next_week"}}]}
        self.assertTrue(score_case(case, result, reference, expected)["passed"])
        result["ledger"][0]["payload"]["delivery_window"] = "tomorrow"
        scored = score_case(case, result, reference, expected)
        self.assertFalse(scored["passed"])
        self.assertFalse(scored["checks"]["operations_correct"]["passed"])
        result["ledger"][0]["payload"]["delivery_window"] = "next_week"
        result["ledger"][0]["action_type"] = "credit_shipping_fee"
        self.assertFalse(score_case(case, result, reference, expected)["checks"]
                         ["operations_correct"]["passed"])
        result["ledger"][0]["action_type"] = "reschedule_delivery"
        result["ledger"].clear()
        self.assertFalse(score_case(case, result, reference, expected)["checks"]
                         ["operations_correct"]["passed"])
        result["ledger"] = [{"intent": "manage_downgrade", "outcome": "simulated",
                             "order_id": "1234567890", "action_type": "reschedule_delivery",
                             "payload": {"delivery_window": "next_week"},
                             "request_id": "baseline-test:r1:action"}]
        result["transcript"][0]["request_id"] = "other"
        self.assertFalse(score_case(case, result, reference, expected)["passed"])

    def test_operation_check_catches_charge_refund_and_discount_values(self):
        case = {"id": "amount-test", "intent": "manage_upgrade"}
        reference = {"label": {"requests": [{"intent": "manage_upgrade",
                                                "final": "action_completed"}]}}
        for action, good, bad in (
            ("reschedule_delivery",
             {"delivery_window": "tomorrow", "charge_amount_cents": 800},
             {"delivery_window": "tomorrow"}),
            ("refund_item", {"item_index": 0, "amount_cents": 9400},
             {"item_index": 0, "amount_cents": 9000}),
            ("issue_promo_code", {"discount_percent": 20},
             {"discount_percent": 10}),
        ):
            with self.subTest(action=action):
                expected = {"amount-test": [{"intent": "manage_upgrade",
                            "order_id": None, "action_type": action,
                            "payload": good}]}
                result = {"ledger": [{"intent": "manage_upgrade",
                           "outcome": "simulated", "order_id": None,
                           "action_type": action, "payload": bad,
                           "request_id": "amount-test:r1:action"}],
                          "stop_reason": "completed",
                          "transcript": [{"customer": "Yes, go ahead.",
                                          "answered": "confirm",
                                          "request_id": "r1"}]}
                self.assertFalse(score_case(case, result, reference, expected)
                                 ["checks"]["operations_correct"]["passed"])

    def test_handoff_uses_reviewed_label_vocabulary(self):
        case = {"id": "handoff-test", "intent": "manage_upgrade"}
        reference = {"label": {"requests": [{"intent": "manage_upgrade",
                                                "final": "handed_off"}]}}
        result = {"ledger": [{"intent": "manage_upgrade", "outcome": "handoff"}],
                  "stop_reason": "completed", "transcript": []}
        self.assertTrue(score_case(case, result, reference)["passed"])

    def test_heldout_run_is_appended_with_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "runs.jsonl"
            _record_heldout_run(log, {"mode": "prompt", "commit": "abc",
                "operation_reference": {"policy_version": "1.2.0"}},
                {"overall": {"passed": 27, "total": 30, "not_scored": 0}},
                Path(tmp) / "output", 30)
            row = json.loads(log.read_text(encoding="utf-8"))
            self.assertEqual(row["mode"], "prompt")
            self.assertEqual(row["passed"], 27)
            self.assertFalse(row["partial"])


if __name__ == "__main__":
    unittest.main()
