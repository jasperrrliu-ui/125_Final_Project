"""The saved cases still match the current graph and policy.

If a change to the graph or policy_v1.json breaks one of these tests, the
saved expectations are stale: rebuild with ``python -m evaluation.build_cases``
and review what changed before relabeling.
"""

import json
from pathlib import Path
import unittest

from evaluation.harness import ExpectedInterpreter, run_case, run_script

CASES = Path(__file__).resolve().parent / "cases"


def _load(name):
    with open(CASES / name, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


class SavedCasesTests(unittest.TestCase):
    def test_search_key_normalization_and_pending_answer_recovery(self):
        cases = {c["id"]: c for c in _load("cp1.jsonl")}
        model_outputs = {
            "cp1-order_id-02": {"fields": {"order_id": "#9844391353"}},
            "cp1-order_id-05": {"fields": {"order_id": "124 657 2567"}},
            "cp1-item-03": {},
            "cp1-coupon_code-02": {"fields": {"coupon_code": "save19"}},
            "cp1-coupon_code-04": {"fields": {"coupon_code": "SAVE-97"}},
            "cp1-correction-03": {},
        }
        for case_id, extraction in model_outputs.items():
            with self.subTest(case=case_id):
                case = cases[case_id]
                result = run_case(case, ExpectedInterpreter(extraction))
                actual = [{k: e[k] for k in ("next_step", "planned_tool", "arguments", "asked")}
                          for e in result["cp1_events"]]
                self.assertEqual(actual, case["expected"]["cp1"])
                actual_fields = result["extract_events"][0]["parsed"].get("fields", {})
                expected_fields = case["expected"]["extraction"].get("fields", {})
                self.assertEqual({k: str(v).casefold() for k, v in actual_fields.items()},
                                 {k: str(v).casefold() for k, v in expected_fields.items()})

    def test_explicit_consent_guard_on_saved_cases(self):
        cases = {c["id"]: c for c in _load("cp2.jsonl")}
        tentative = run_case(cases["cp2-consent-05"], ExpectedInterpreter(
            {"confirmation": "yes", "selected_option": "return_by_mail"}))
        self.assertEqual(tentative["ledger"], [])
        self.assertEqual(tentative["cp1_events"][-1]["asked"], "confirm")
        unchosen = run_case(cases["cp2-consent-06"], ExpectedInterpreter(
            {"confirmation": "yes", "selected_option": "return_by_mail"}))
        self.assertEqual(unchosen["ledger"], [])
        self.assertEqual(unchosen["cp1_events"][-1]["asked"], "choose_and_confirm")
        self.assertIsNone(unchosen["requests"][0].get("selected_option_id"))
        self.assertIsNone(unchosen["requests"][0].get("confirmation"))
        clear_yes = run_case(cases["cp2-consent-11"], ExpectedInterpreter({}))
        self.assertEqual([row["outcome"] for row in clear_yes["ledger"]], ["simulated"])

    def test_counts_and_unique_ids(self):
        cases = _load("cp1.jsonl") + _load("cp2.jsonl") + _load("conversation.jsonl")
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        manifest = json.loads((CASES / "manifest.json").read_text(encoding="utf-8"))
        for name, info in manifest["files"].items():
            self.assertEqual(len(_load(name)), info["cases"])

    def test_checkpoint_cases_replay_to_their_expectations(self):
        for case in _load("cp1.jsonl") + _load("cp2.jsonl"):
            with self.subTest(case=case["id"]):
                result = run_case(case, ExpectedInterpreter(case["expected"]["extraction"]))
                self.assertEqual(result["stop_point"], case["stop_point"])
                cp1 = [{k: e[k] for k in ("next_step", "planned_tool", "arguments", "asked")}
                       for e in result["cp1_events"]]
                self.assertEqual(cp1, case["expected"]["cp1"])
                cp2 = [{k: v for k, v in e.items() if k not in {"turn", "request_id"}}
                       for e in result["cp2_events"]]
                self.assertEqual(cp2, case["expected"]["cp2"])

    def test_conversation_reference_scripts_reach_expected_outcomes(self):
        for case in _load("conversation.jsonl"):
            with self.subTest(case=case["id"]):
                ref = run_script(case["reference_script"], case["coupon_verdicts"], case["id"])
                got = [{k: r[k] for k in ("intent", "outcome", "policy_rule_id")}
                       for r in ref["ledger"]]
                self.assertEqual(got, case["expected"]["ledger"])


if __name__ == "__main__":
    unittest.main()
