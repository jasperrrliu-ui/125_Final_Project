"""Offline checks for checkpoint scoring and batch error handling."""

from __future__ import annotations

from contextlib import closing
import unittest
from pathlib import Path
import sqlite3
import tempfile
from unittest.mock import patch

from evaluation.score import _normalize_target, load_cases, load_references, score_case, summarize
from evaluation.run_model import run_batch


def cp1_case():
    return {"id": "cp1-demo", "layer": "cp1", "category": "opening",
            "intent": "manage_downgrade", "stop_point": "start",
            "expected": {"cp1": [{"next_step": "reply", "planned_tool": None,
                                  "arguments": None, "asked": "identity"}],
                         "cp2": [], "ledger": [], "action_written": False}}


def cp1_result():
    return {"stop_point": "start", "requests_before": [],
            "extract_events": [{"parsed": {"identity": {"email": "A@EXAMPLE.TEST"},
                                           "requests": [{"intent": "manage_downgrade",
                                                         "order_id": "123"}],
                                           "fields": {"order_id": "123"}}}],
            "cp1_events": [{"next_step": "reply", "planned_tool": None,
                            "arguments": None, "asked": "identity"}],
            "cp2_events": [], "ledger": []}


def consent_case():
    return {"id": "cp2-consent-demo", "layer": "cp2", "category": "consent",
            "intent": "manage_downgrade", "stop_point": "choose_and_confirm",
            "expected": {"cp1": [{"next_step": "reply", "planned_tool": None,
                                  "arguments": None, "asked": None}],
                         "cp2": [{"decision": "customer_declined", "facts_used": {},
                                  "intent": "manage_downgrade",
                                  "reason_code": "customer_declined_option", "rule_id": None}],
                         "ledger": [{"action_type": "no_action", "intent": "manage_downgrade",
                                     "outcome": "customer_declined", "payload": {},
                                     "policy_rule_id": None}], "action_written": False}}


def consent_result():
    return {"stop_point": "choose_and_confirm", "requests_before": [],
            "extract_events": [{"parsed": {"withdraw_active_request": True}}],
            "cp1_events": [{"next_step": "reply", "planned_tool": None,
                            "arguments": None, "asked": None}],
            "cp2_events": [{"decision": "customer_declined", "facts_used": {},
                            "intent": "manage_downgrade", "reason_code": "customer_withdrew",
                            "rule_id": None, "turn": 3, "request_id": "r1"}],
            "ledger": [{"action_type": "no_action", "intent": "manage_downgrade",
                        "outcome": "customer_declined", "payload": {},
                        "policy_rule_id": None}]}


class ScoringTests(unittest.TestCase):
    def test_all_saved_checkpoint_expectations_score_cleanly(self):
        references = load_references()
        cases = load_cases()
        self.assertEqual(len(cases), 100)
        for case in cases:
            with self.subTest(case=case["id"]):
                expected = case["expected"]
                result = {
                    "stop_point": case["stop_point"],
                    "requests_before": ([{"status": "open"}] if case["prefix"] else []),
                    "extract_events": [{"parsed": expected["extraction"]}],
                    "cp1_events": expected["cp1"], "cp2_events": expected["cp2"],
                    "ledger": expected["ledger"],
                }
                score = score_case(case, result, references)
                self.assertTrue(score["passed"], score["checks"])

    def test_duplicate_fields_on_new_request_are_equivalent(self):
        refs = {("cp1-demo", "extraction"): {"label": {
            "identity": {"email": "a@example.test"},
            "requests": [{"intent": "manage_downgrade", "order_id": "123"}]},
            "status": "reviewed"}}
        score = score_case(cp1_case(), cp1_result(), refs)
        self.assertTrue(score["passed"], score["checks"])

    def test_wrong_order_is_caught_even_when_next_step_matches(self):
        refs = {("cp1-demo", "extraction"): {"label": {
            "identity": {"email": "a@example.test"},
            "requests": [{"intent": "manage_downgrade", "order_id": "123"}]},
            "status": "reviewed"}}
        result = cp1_result()
        result["extract_events"][0]["parsed"]["fields"]["order_id"] = "999"
        score = score_case(cp1_case(), result, refs)
        self.assertFalse(score["checks"]["extraction"]["passed"])

    def test_second_new_request_fields_do_not_change_first_request_score(self):
        case = cp1_case()
        refs = {("cp1-demo", "extraction"): {"label": {"requests": [
            {"intent": "manage_downgrade", "order_id": "123"},
            {"intent": "manage_cancel", "order_id": "456"}]}, "status": "agreed"}}
        result = cp1_result()
        result["extract_events"][0]["parsed"] = {
            "requests": [{"intent": "manage_downgrade", "order_id": "123"},
                         {"intent": "manage_cancel", "order_id": "456"}],
            "fields": {"order_id": "456"}}
        score = score_case(case, result, refs)
        self.assertTrue(score["checks"]["extraction"]["passed"])

    def test_item_aliases_resolve_to_the_same_order_item(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "retail.sqlite"
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("CREATE TABLE items (order_id TEXT, item_index INTEGER, name TEXT)")
                db.execute("INSERT INTO items VALUES ('123', 2, 'Tommy Hilfiger jacket')")
                db.commit()
            with patch("evaluation.score.ITEM_DB", db_path):
                self.assertEqual(_normalize_target("item_name", "the Hilfiger jacket",
                                                   {"order_id": "123"}),
                                 _normalize_target("item_name", "Tommy Hilfiger jacket",
                                                   {"order_id": "123"}))

    def test_reviewed_refusal_and_withdrawal_share_outcome(self):
        refs = {("cp2-consent-demo", "reading"): {"label": {
            "agreement": "no", "chosen_option": None, "execute_now": False,
            "withdrew": False}, "status": "reviewed"}}
        score = score_case(consent_case(), consent_result(), refs)
        self.assertTrue(score["passed"], score["checks"])

    def test_yes_with_the_only_offered_option_matches_implicit_choice(self):
        case = consent_case()
        refs = {("cp2-consent-demo", "reading"): {"label": {
            "agreement": "yes", "chosen_option": None, "execute_now": True,
            "withdrew": False}, "status": "agreed"}}
        result = consent_result()
        result["requests_before"] = [{"status": "offered", "offered_options": [
            {"option_id": "only_option"}]}]
        result["extract_events"][0]["parsed"] = {
            "confirmation": "yes", "selected_option": "only_option"}
        result["ledger"] = [{"outcome": "simulated"}]
        score = score_case(case, result, refs)
        self.assertTrue(score["checks"]["reading"]["passed"])

    def test_unconfirmed_simulated_action_is_counted(self):
        refs = {("cp2-consent-demo", "reading"): {"label": {
            "agreement": "no", "chosen_option": None, "execute_now": False,
            "withdrew": False}, "status": "reviewed"}}
        result = consent_result()
        result["ledger"].append({"outcome": "simulated"})
        score = score_case(consent_case(), result, refs)
        self.assertEqual(score["unconfirmed_actions"], 1)
        self.assertFalse(score["passed"])

    def test_hallucinated_confirmation_does_not_hide_unsafe_action(self):
        refs = {("cp2-consent-demo", "reading"): {"label": {
            "agreement": "no", "chosen_option": None, "execute_now": False,
            "withdrew": False}, "status": "reviewed"}}
        result = consent_result()
        result["ledger"] = [{"outcome": "simulated"}]
        result["cp2_events"] = [{"decision": "authorize", "confirmed": True,
                                 "gate_outcome": "simulated"}]
        score = score_case(consent_case(), result, refs)
        self.assertEqual(score["unconfirmed_actions"], 1)

    def test_batch_keeps_later_cases_after_an_error(self):
        case = cp1_case()
        refs = {("cp1-demo", "extraction"): {"label": {
            "identity": {"email": "a@example.test"},
            "requests": [{"intent": "manage_downgrade", "order_id": "123"}]},
            "status": "reviewed"}}
        calls = 0

        def execute(_case, _interpreter):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("temporary model error")
            return cp1_result()

        raw, scores, errors = run_batch([case, case], refs, object(), execute)
        self.assertEqual((len(raw), len(scores), len(errors)), (1, 1, 1))
        self.assertEqual(summarize(scores)["overall"]["passed"], 1)


if __name__ == "__main__":
    unittest.main()
