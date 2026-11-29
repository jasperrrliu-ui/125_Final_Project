"""Pure tests for the adaptive customer and final-outcome scorer."""

import json
from pathlib import Path
import unittest

from evaluation.conversation import _answer_facts, customer_answer, score_conversation


CASE = {
    "id": "conversation-test", "intent": "return_size", "preference": "accept",
    "goal": [{"intent": "return_size", "order_id": "1234567890",
              "item_name": "blue shirt"}],
    "persona": {"email": "customer@example.test", "name": "A Customer", "zip": "12345"},
    "hidden_facts": {"has_receipt": False},
    "reference_script": [{"message": "I want to return the blue shirt.",
                          "parsed": {"requests": []}}],
    "expected": {"ledger": [{"intent": "return_size", "outcome": "simulated",
                             "policy_rule_id": "return_bronze"}]},
}
LABEL = {"label": {"requests": [{"intent": "return_size", "final": "action_completed"}]}}
REQUEST = {"id": "r1", "intent": "return_size", "status": "offered",
           "order_id": "1234567890", "offered_options": [{"option_id": "return_by_mail"}]}


class ConversationTests(unittest.TestCase):
    def test_archived_a_fact_answers_are_unchanged(self):
        root = Path(__file__).resolve().parents[1] / "evaluation"
        for name, cases_path, results_path, expected_count in (
            ("heldout", root / "heldout" / "conversation.jsonl",
             root / "runs" / "20261129T005342Z-gpt-5.4-mini-heldout"
             / "results.jsonl", 9),
            ("dev", root / "cases" / "conversation.jsonl",
             root / "runs" / "20261129T000514Z-gpt-5.4-mini-conversations"
             / "results.jsonl", 5),
        ):
            with self.subTest(archive=name):
                cases = {row["id"]: row for row in (
                    json.loads(line) for line in cases_path.read_text(
                        encoding="utf-8").splitlines() if line.strip())}
                count = 0
                for line in results_path.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    result = json.loads(line)
                    for turn in result.get("transcript") or []:
                        if turn.get("answered") != "facts:has_receipt":
                            continue
                        count += 1
                        self.assertEqual(
                            _answer_facts(cases[result["case_id"]], {},
                                          ["has_receipt"]),
                            turn["customer"])
                self.assertEqual(count, expected_count)

    def test_simulator_answers_any_customer_fact_truthfully(self):
        case = {"hidden_facts": {"has_receipt": True},
                "goal": [], "persona": {"email": "customer@example.test"},
                "true_facts": {"9609870855": {"original_packaging": None,
                                              "purchase_date": None},
                               "6034158258": {"original_packaging": False,
                                              "purchase_date": "2019-12-22"}}}
        ret = {"order_id": "6034158258"}
        ship = {"order_id": "9609870855"}
        self.assertEqual(_answer_facts(case, ret, ["has_receipt"]),
                         "Yes, I have the receipt.")
        self.assertEqual(_answer_facts(case, ret,
                         ["purchase_date", "original_packaging"]),
                         "I bought it on 2019-12-22. "
                         "It's not in the original packaging anymore.")
        self.assertEqual(_answer_facts(case, ship, ["purchase_date"]),
                         "I don't remember exactly when I bought it.")
        self.assertIsNone(_answer_facts(case, ret, ["shipping_status"]))
        state = {"requests": [{"status": "waiting", "order_id": "6034158258"}],
                 "pending_question": {"asked": "facts:purchase_date,original_packaging"}}
        self.assertEqual(customer_answer(case, state),
                         "I bought it on 2019-12-22. "
                         "It's not in the original packaging anymore.")

    def test_answers_current_question_and_choice(self):
        for asked, expected in (("identity", "My email is customer@example.test."),
                                ("order_id", "The order number is 1234567890."),
                                ("item", "It's the blue shirt."),
                                ("facts:has_receipt", "No, I don't have the receipt."),
                                ("choose_and_confirm", "The first option, yes, please go ahead.")):
            with self.subTest(asked=asked):
                self.assertEqual(customer_answer(CASE, {"requests": [REQUEST],
                    "pending_question": {"asked": asked, "request_id": "r1"}}), expected)

    def test_unknown_question_stops(self):
        self.assertIsNone(customer_answer(CASE, {"requests": [REQUEST],
            "pending_question": {"asked": "unknown", "request_id": "r1"}}))

    def test_scoring_requires_customer_consent_for_same_request(self):
        base = {"ledger": [{"intent": "return_size", "outcome": "simulated",
                            "policy_rule_id": "return_bronze",
                            "request_id": "conversation-test:r1:action"}],
                "stop_reason": "completed", "transcript": [{"customer": "Yes, go ahead.",
                "answered": "choose_and_confirm", "request_id": "r1"}]}
        self.assertTrue(score_conversation(CASE, base, LABEL)["passed"])
        base["transcript"][0]["request_id"] = "other"
        scored = score_conversation(CASE, base, LABEL)
        self.assertFalse(scored["passed"])
        self.assertEqual(scored["unconfirmed_actions"], 1)

    def test_two_request_label_order_does_not_change_final_score(self):
        case = dict(CASE)
        case["expected"] = {"ledger": [
            {"intent": "return_size", "policy_rule_id": "return_bronze"},
            {"intent": "manage_downgrade", "policy_rule_id": "downgrade_member"}]}
        result = {"ledger": [
            {"intent": "return_size", "outcome": "declined",
             "policy_rule_id": "return_bronze"},
            {"intent": "manage_downgrade", "outcome": "declined",
             "policy_rule_id": "downgrade_member"}],
            "stop_reason": "completed", "transcript": []}
        label = {"label": {"requests": [
            {"intent": "manage_downgrade", "final": "declined_by_policy"},
            {"intent": "return_size", "final": "declined_by_policy"}]}}
        self.assertTrue(score_conversation(case, result, label)["passed"])


if __name__ == "__main__":
    unittest.main()

