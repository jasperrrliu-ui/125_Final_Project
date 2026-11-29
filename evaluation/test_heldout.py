"""The held-out conversation set is frozen, separate from development, and passable.

If test_file_is_frozen fails, evaluation/heldout/conversation.jsonl changed.
The held-out set must not be edited or rebuilt after it was frozen; restore it
from Git. Changing FROZEN_SHA256 is a deliberate re-freeze and must be stated
in the pull request.
"""

import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest import mock

from evaluation import run_conversations
from evaluation.build_heldout import ExactReader, dev_ids
from evaluation.conversation import score_conversation
from evaluation.label_cases import build_tasks, engine_conversation
from evaluation.run_model import _hash

HELDOUT = Path(__file__).resolve().parent / "heldout"
FROZEN_SHA256 = "90bb15f2b4b52ebfcf88de909601b7dd82c024b3fca9ac921e2b18f19bfa293a"


def _cases():
    with open(HELDOUT / "conversation.jsonl", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


class HeldoutTests(unittest.TestCase):
    def test_file_is_frozen(self):
        self.assertEqual(_hash(HELDOUT / "conversation.jsonl"), FROZEN_SHA256)
        manifest = json.loads((HELDOUT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["conversation.jsonl_sha256"], FROZEN_SHA256)

    def test_thirty_cases_disjoint_from_development(self):
        cases = _cases()
        self.assertEqual([c["id"] for c in cases], [f"heldout-{n:02d}" for n in range(1, 31)])
        self.assertEqual(len({c["customer_id"] for c in cases}), 30)
        text = (HELDOUT / "conversation.jsonl").read_text(encoding="utf-8")
        dev_orders, dev_customers = dev_ids()
        self.assertFalse(set(re.findall(r"\b\d{10}\b", text)) & dev_orders)
        self.assertFalse(set(re.findall(r"\bC\d{4}\b", text)) & dev_customers)

    def test_a_perfect_reader_completes_and_passes_every_case(self):
        for case in _cases():
            with self.subTest(case=case["id"]):
                opening = case["reference_script"][0]
                result = run_conversations.run_conversation(
                    case, ExactReader(opening["message"], opening["parsed"]))
                self.assertEqual(result["stop_reason"], "completed")
                got = [{k: r[k] for k in ("intent", "outcome", "policy_rule_id")}
                       for r in result["ledger"]]
                self.assertEqual(got, case["expected"]["ledger"])
                label = {"label": {"requests": engine_conversation(case)["requests"]}}
                self.assertTrue(score_conversation(case, result, label)["passed"])

    def test_every_case_has_a_reviewed_reference_label(self):
        from evaluation.score import load_references
        references = load_references(HELDOUT / "reference_labels.jsonl")
        self.assertEqual(set(references), {(c["id"], "conversation") for c in _cases()})

    def test_labeling_reads_the_heldout_file(self):
        tasks = build_tasks({"heldout"})
        self.assertEqual(len(tasks), 30)
        self.assertTrue(all(t["question"] == "conversation" for t in tasks))

    def test_runner_refuses_an_edited_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            shutil.copy(HELDOUT / "manifest.json", folder / "manifest.json")
            edited = (HELDOUT / "conversation.jsonl").read_text(encoding="utf-8").replace(
                "heldout-01", "heldout-1x", 1)
            (folder / "conversation.jsonl").write_text(edited, encoding="utf-8")
            with mock.patch.object(run_conversations, "HELDOUT", folder), \
                    mock.patch.object(run_conversations, "HELDOUT_CASES",
                                      folder / "conversation.jsonl"):
                with self.assertRaises(SystemExit):
                    run_conversations.check_heldout_frozen()
            self.assertEqual(run_conversations.check_heldout_frozen(), FROZEN_SHA256)


if __name__ == "__main__":
    unittest.main()
