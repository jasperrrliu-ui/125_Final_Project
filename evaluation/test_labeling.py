"""Audit and labeling scripts, run offline with a stand-in model."""

import csv
import json
from pathlib import Path
import re
import tempfile
import unittest

from evaluation import audit_policy, label_cases
from evaluation.llm import check_model
from evaluation.sources import POLICY


def _no_calls(system, user, schema):
    raise AssertionError("expected every answer to come from the cache")


def _as_model_answer(task):
    """The answer a model would give if it agreed with the engine."""
    engine = task["engine"]
    if task["question"] == "policy":
        return {"actions": [], "customer_pays_fee": None, "ask_for": [], "source_refs": [],
                **engine, "reason": "agrees"}
    if task["question"] == "reading":
        return {"has_receipt": "not_stated", "chosen_option": None, "agreement": "none",
                "withdrew": False, "execute_now": False, **engine, "reason": "agrees"}
    if task["question"] == "conversation":
        return {"requests": [dict(r, reason="agrees") for r in engine["requests"]]}
    return engine


class AuditTests(unittest.TestCase):
    def test_audit_writes_report_review_and_reuses_cache(self):
        def fake(system, user, schema):
            issues = []
            checked = re.search(r'"rule": \{\s*"id": "(\w+)"', user)
            if checked and checked.group(1) == "downgrade_shipped_member":
                issues = [{"kind": "wrong_condition", "explanation": "example",
                           "source_refs": ["Shipping Cost 3"], "suggested_change": "example"}]
            verdict = {"RuleAudit": "has_issues" if issues else "matches_source",
                       "CoverageAudit": "complete", "GeneralAudit": "no_conflict"}[schema.__name__]
            return {"verdict": verdict, "issues": issues, "summary": "ok"}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            results = audit_policy.run("stand-in-auditor", fake, root)
            self.assertEqual(len(results), 27)
            out = root / "stand-in-auditor"
            for name in ("audit.jsonl", "report.md", "review.csv", "run.json", "cache.jsonl"):
                self.assertTrue((out / name).exists(), name)
            with open(out / "review.csv", encoding="utf-8-sig") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["rule_id"] for r in rows], ["downgrade_shipped_member"])
            audit_policy.run("stand-in-auditor", _no_calls, root)  # all cached

    def test_every_rule_and_general_rule_is_audited(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        units = audit_policy.build_units(policy, audit_policy.load_guidelines())
        ids = {u["rule_id"] for u in units if u["rule_id"]}
        expected = {r["id"] for f in policy["families"].values() for r in f["rules"]}
        expected |= {g["id"] for g in policy["general_rules"]}
        self.assertEqual(ids, expected)
        self.assertEqual({u["family"] for u in units if u["kind"] == "coverage"},
                         set(policy["families"]))


class LabelingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = label_cases.build_tasks({"cp1", "cp2", "conversation"})

    def test_prompts_do_not_show_the_project_policy(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        names = [r["id"] for f in policy["families"].values() for r in f["rules"]]
        names += [g["id"] for g in policy["general_rules"]] + ["policy_v1", "in_constant"]
        for task in self.tasks:
            for name in names:
                self.assertNotIn(name, task["user"], task["case"]["id"])
            if task["question"] in {"policy", "reading", "extraction"}:
                # The agent's reply to the labeled message is never shown.
                self.assertTrue(task["user"].count("Customer (message to label)") == 1)

    def test_engine_labels_use_the_shared_vocabulary(self):
        for task in self.tasks:
            if task["question"] == "policy":
                label_cases.PolicyLabel(**_as_model_answer(task))
            elif task["question"] == "reading":
                label_cases.ReadingLabel(**_as_model_answer(task))

    def test_label_compare_review_and_apply(self):
        answers = {t["user"]: _as_model_answer(t) for t in self.tasks}
        disagree_on = "cp2-policy_decision-01"

        def fake(system, user, schema):
            answer = json.loads(json.dumps(answers[user]))
            if disagree_on in {t["case"]["id"] for t in self.tasks if t["user"] == user} \
                    and schema is label_cases.PolicyLabel:
                answer.update(outcome="decline", actions=[])
            return answer

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = label_cases.run("stand-in-labeler", {"cp1", "cp2", "conversation"}, fake, root)
            self.assertEqual(len(rows), len(self.tasks))
            self.assertEqual([r["case_id"] for r in rows if not r["agree"]], [disagree_on])
            suffix = label_cases.output_suffix({"cp1", "cp2", "conversation"})
            review = root / "stand-in-labeler" / f"review{suffix}.csv"
            reference = root / "reference_labels.jsonl"
            with self.assertRaises(SystemExit):  # the disagreement has no decision yet
                label_cases.apply_review(review, reference)
            with open(review, encoding="utf-8-sig", newline="") as fh:
                sheet = list(csv.DictReader(fh))
            for row in sheet:
                if row["agree"] == "no":
                    row["final"] = "model"
            with open(review, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(sheet[0]))
                writer.writeheader()
                writer.writerows(sheet)
            label_cases.run("stand-in-labeler", {"cp1", "cp2", "conversation"}, _no_calls, root)
            with open(review, encoding="utf-8-sig", newline="") as fh:
                kept = [r["final"] for r in csv.DictReader(fh) if r["agree"] == "no"]
            self.assertEqual(kept, ["model"])  # a rerun keeps the reviewer's decision
            labels = label_cases.apply_review(review, reference)
            changed = [x for x in labels if x["decided_by"] == "model"]
            self.assertEqual([(x["case_id"], x["label"]["outcome"]) for x in changed],
                             [(disagree_on, "decline")])
            self.assertEqual(sum(x["status"] == "agreed" for x in labels), len(labels) - 1)
            label_cases.run("stand-in-labeler", {"cp1", "cp2", "conversation"}, _no_calls, root)

    def test_partial_runs_keep_separate_files_and_merge_references(self):
        answers = {t["user"]: _as_model_answer(t) for t in self.tasks}

        def fake(system, user, schema):
            return answers[user]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reference = root / "reference_labels.jsonl"
            label_cases.run("stand-in-labeler", {"cp2", "conversation"}, fake, root)
            label_cases.run("stand-in-labeler", {"cp1"}, fake, root)
            out = root / "stand-in-labeler"
            self.assertTrue((out / "review.csv").exists() and (out / "review-cp1.csv").exists())
            first = label_cases.apply_review(out / "review.csv", reference)
            second = label_cases.apply_review(out / "review-cp1.csv", reference)
            saved = reference.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(saved), len(first) + len(second))
            label_cases.apply_review(out / "review-cp1.csv", reference)  # idempotent
            self.assertEqual(len(reference.read_text(encoding="utf-8").splitlines()), len(saved))

    def test_labeling_model_must_differ_from_agent_model(self):
        with self.assertRaises(SystemExit):
            check_model("gpt-5.4-mini")


if __name__ == "__main__":
    unittest.main()
